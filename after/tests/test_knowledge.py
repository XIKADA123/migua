from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

AFTER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AFTER))

from miluan.core import stats_rules
from miluan.knowledge import judge
from miluan.knowledge import knowledge_store as store
from miluan.knowledge import legacy
from miluan.knowledge import qa
from miluan.knowledge import voice
from miluan.knowledge import wiki_compile


def neutral_state(**overrides) -> dict:
    state = {
        "status": {"satiety": 60, "fatigue": 20, "focus": 60},
        "personality": {"curiosity": 50, "caution": 50, "openness": 50, "stubbornness": 50},
        "trust": 50,
    }
    personality = overrides.pop("personality", None)
    status = overrides.pop("status", None)
    state.update(overrides)
    if personality:
        state["personality"].update(personality)
    if status:
        state["status"].update(status)
    return state


def claim_payload(name, slot, statement, quote, *, value="", confidence=0.9, alias=None, kind="fact", evidence=True):
    row = {
        "name": name,
        "aliases": [alias] if alias else [],
        "slot": slot,
        "value": value or statement,
        "statement": statement,
        "kind": kind,
        "scope": "",
        "evidence": [{"quote": quote, "confidence": confidence}] if evidence else [],
        "confidence": confidence,
    }
    return {"concepts": [row]}


class KnowledgeStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.base = self.tmp / "knowledge"
        self.wiki = self.tmp / "wiki"
        self.wiki.mkdir()
        self.state = neutral_state()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _ingest(self, payload, source, link="https://example.com/a", source_type="article", state=None):
        return store.ingest_payload(
            payload,
            {"title": "测试", "link": link, "source": link},
            source,
            source_type=source_type,
            base_dir=self.base,
            state=state or self.state,
        )

    def _cards(self):
        return store.load_cards(self.base)

    def _claims(self):
        cards = self._cards()
        rows = []
        for card in cards.values():
            rows.extend(card["claims"].values())
        return rows

    def test_evidence_must_be_verbatim_and_no_evidence_cannot_override(self):
        source = "椭圆曲线加密依赖离散对数难题。"
        old = claim_payload("椭圆曲线加密", "安全性", "椭圆曲线加密依赖离散对数难题", "椭圆曲线加密依赖离散对数难题")
        summary = self._ingest(old, source)
        self.assertEqual(summary["claims"], 1)
        self.assertEqual(self._claims()[0]["status"], "active")

        # 编造的摘录核不到，只留成未定，不能压过有据旧说
        fake = claim_payload("椭圆曲线加密", "安全性", "椭圆曲线加密已经被完全破解", "它已经被完全破解了", value="完全破解")
        summary = self._ingest(fake, source, link="https://example.com/b")
        self.assertEqual(summary["dropped_evidence"], 1)
        statuses = sorted(claim["status"] for claim in self._claims())
        self.assertEqual(statuses.count("active"), 1)
        self.assertEqual(statuses.count("unverified"), 1)
        hits = store.query("椭圆曲线加密", base_dir=self.base, state=self.state)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["status"], "settled")
        self.assertEqual(hits[0]["primary"]["value"], "椭圆曲线加密依赖离散对数难题")

    def test_same_value_reinforces_instead_of_duplicating(self):
        source = "椭圆曲线加密依赖离散对数难题。"
        payload = claim_payload("椭圆曲线加密", "安全性", "椭圆曲线加密依赖离散对数难题", "椭圆曲线加密依赖离散对数难题")
        self._ingest(payload, source)
        outcome = self._ingest(payload, source, link="https://example.com/b")
        self.assertEqual(outcome["claims"], 1)
        claims = self._claims()
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]["reinforce_count"], 1)
        self.assertEqual(len(claims[0]["evidence"]), 2)
        self.assertEqual(sum(1 for e in store.read_events(self.base) if e["type"] == "assert"), 1)
        self.assertEqual(sum(1 for e in store.read_events(self.base) if e["type"] == "reinforce"), 1)

    def test_conflict_supersedes_when_new_evidence_clearly_stronger(self):
        self._ingest(
            claim_payload("某算法", "安全性", "某算法目前安全", "某算法目前安全", value="安全", confidence=0.6),
            "某算法目前安全，但没人保证以后。",
        )
        payload = claim_payload("某算法", "安全性", "某算法已被攻破", "某算法已被攻破", value="已攻破", confidence=0.95)
        summary = self._ingest(payload, "最新消息：某算法已被攻破。", link="https://example.com/b")
        self.assertEqual(summary["drew"], 1)
        claims = {claim["value"]: claim for claim in self._claims()}
        self.assertEqual(claims["安全"]["status"], "superseded")
        self.assertEqual(claims["已攻破"]["status"], "active")
        self.assertEqual(claims["已攻破"]["supersedes"], claims["安全"]["claim_id"])
        hits = store.query("某算法", base_dir=self.base, state=self.state)
        self.assertEqual(hits[0]["status"], "settled")
        self.assertEqual(hits[0]["primary"]["value"], "已攻破")

    def test_stubborn_prevents_change_and_marks_disputed(self):
        stubborn = neutral_state(personality={"stubbornness": 90, "curiosity": 80})
        self._ingest(
            claim_payload("某算法", "安全性", "某算法目前安全", "某算法目前安全", value="安全", confidence=0.85),
            "某算法目前安全。",
        )
        payload = claim_payload("某算法", "安全性", "某算法已被攻破", "某算法已被攻破", value="已攻破", confidence=0.9)
        outcome = self._ingest(payload, "最新消息：某算法已被攻破。", link="https://example.com/b", state=stubborn)
        self.assertEqual(outcome["drew"], 1)
        statuses = {claim["value"]: claim["status"] for claim in self._claims()}
        self.assertEqual(statuses, {"安全": "disputed", "已攻破": "disputed"})
        hits = store.query("某算法", base_dir=self.base, state=stubborn)
        self.assertEqual(hits[0]["status"], "disputed")
        self.assertEqual(len(hits[0]["alternatives"]), 1)
        self.assertIn("到底是", hits[0]["open_question"])
        # 开放高、固执低时改口差变小，数值变化后的判断快照会重算
        open_state = neutral_state(personality={"openness": 95, "stubbornness": 10})
        open_hits = store.query("某算法", base_dir=self.base, state=open_state)
        self.assertIn(open_hits[0]["status"], ("leaning", "disputed"))
        judged = [event for event in store.read_events(self.base) if event["type"] == "judged"]
        self.assertGreaterEqual(len(judged), 2)
        self.assertEqual(judged[-1]["snapshot"]["values"]["openness"], 95)
        self.assertTrue(judged[-1]["snapshot"]["reasons"])

    def test_temporary_state_defers_unresolved_but_not_settled(self):
        stubborn = neutral_state(personality={"stubbornness": 90})
        self._ingest(
            claim_payload("某算法", "安全性", "某算法目前安全", "某算法目前安全", value="安全", confidence=0.85),
            "某算法目前安全。",
        )
        self._ingest(
            claim_payload("某算法", "安全性", "某算法已被攻破", "某算法已被攻破", value="已攻破", confidence=0.9),
            "最新消息：某算法已被攻破。",
            link="https://example.com/b",
            state=stubborn,
        )
        tired = neutral_state(
            personality={"stubbornness": 90},
            status={"fatigue": 80, "focus": 20},
        )
        hits = store.query("某算法", base_dir=self.base, state=tired)
        self.assertEqual(hits[0]["status"], "deferred")
        self.assertEqual(hits[0]["snapshot"]["pending_status"], "disputed")
        judged = [event for event in store.read_events(self.base) if event["type"] == "judged"]
        self.assertTrue(any("搁置" in reason for reason in judged[-1]["snapshot"]["reasons"]))

        # 已经信定的不受累/散影响
        store2 = self.tmp / "knowledge2"
        store.ingest_payload(
            claim_payload("定论", "结论", "水会往下流", "水会往下流"),
            {"title": "t", "link": "https://example.com/c"},
            "水会往下流。",
            base_dir=store2,
            state=self.state,
        )
        settled = store.query("定论", base_dir=store2, state=neutral_state(status={"fatigue": 90, "focus": 10}))
        self.assertEqual(settled[0]["status"], "settled")

    def test_concept_alias_link_merge_split_and_rebuild(self):
        self._ingest(
            claim_payload("iPhone 隐私保护", "做法", "关闭广告追踪", "关闭广告追踪", alias="iPhone隐私"),
            "设置里关闭广告追踪。",
            link="https://example.com/iphone",
        )
        self._ingest(
            claim_payload("后量子密码", "定义", "后量子密码抵抗量子计算攻击", "后量子密码抵抗量子计算攻击", alias="PQC"),
            "后量子密码抵抗量子计算攻击。",
            link="https://example.com/pqc",
        )
        # 用别名定位到同一张概念卡
        hits = store.query("iPhone隐私怎么弄", base_dir=self.base, state=self.state)
        self.assertEqual(hits[0]["concept"], "iPhone 隐私保护")
        # 关系一跳：问密码学相关概念时把相连概念也带出来
        self.assertTrue(store.link_concepts("iPhone 隐私保护", "后量子密码", base_dir=self.base))
        hits = store.query("iPhone 隐私保护", base_dir=self.base, state=self.state)
        self.assertTrue(any(item["hop"] == 1 and item["concept"] == "后量子密码" for item in hits))

        # 合并别名：旧概念卡的命题并入目标卡，旧名仍可定位
        store.introduce("隐私技巧", aliases=["隐私保护技巧"], base_dir=self.base)
        source_id = store.introduce("隐私技巧", base_dir=self.base)
        # 给旧概念塞一条命题再合并
        old_cards = store.load_cards(self.base)
        old_card = next(card for card in old_cards.values() if "隐私技巧" in (card["names"].get("zh") or []))
        store.propose_claim(
            old_card["concept_id"],
            "做法",
            "关掉定位",
            "关掉定位",
            "fact",
            "",
            [{"source": "https://example.com/loc", "quote": "关掉定位", "source_type": "article", "confidence": 0.8, "verified": True}],
            0.8,
            base_dir=self.base,
            state=self.state,
        )
        self.assertTrue(store.merge_concepts("隐私技巧", "iPhone 隐私保护", base_dir=self.base))
        merged = store.query("隐私保护技巧", base_dir=self.base, state=self.state)
        self.assertEqual(merged[0]["concept"], "iPhone 隐私保护")
        self.assertGreaterEqual(len(merged[0]["primary"]["statement"]), 1)

        # 拆分：把一条命题挪到新概念
        target_card = merged[0]
        card = store.load_cards(self.base)[target_card["concept_id"]]
        claim_id = sorted(card["claims"])[0]
        new_id = store.split_concept("iPhone 隐私保护", "定位设置", [claim_id], base_dir=self.base)
        self.assertTrue(new_id)
        split_hit = store.query("定位设置", base_dir=self.base, state=self.state)
        self.assertEqual(split_hit[0]["concept"], "定位设置")

        # 损坏/丢失投影后从事件日志重建，命题与事件数不变
        events_before = store.read_events(self.base)
        claims_before = len(self._claims())
        concepts_dir = self.base / "concepts"
        files = sorted(concepts_dir.glob("*.json"))
        files[0].write_text("{坏掉的投影", encoding="utf-8")
        (self.base / "index.json").unlink(missing_ok=True)
        rebuilt = store.load_cards(self.base)
        self.assertTrue(rebuilt)
        self.assertEqual(len(store.read_events(self.base)), len(events_before))
        self.assertEqual(len(self._claims()), claims_before)

    def test_retract_and_resolve(self):
        self._ingest(
            claim_payload("某算法", "安全性", "某算法目前安全", "某算法目前安全", value="安全", confidence=0.7),
            "某算法目前安全。",
        )
        self._ingest(
            claim_payload("某算法", "安全性", "某算法已被攻破", "某算法已被攻破", value="已攻破", confidence=0.95),
            "最新消息：某算法已被攻破。",
            link="https://example.com/b",
            state=neutral_state(personality={"stubbornness": 90}),
        )
        card = self._cards()
        concept_id, card = next(iter(card.items()))
        claims = {claim["value"]: claim for claim in card["claims"].values()}
        self.assertTrue(store.resolve_claim(concept_id, claims["已攻破"]["claim_id"], [claims["安全"]["claim_id"]], base_dir=self.base))
        hits = store.query("某算法", base_dir=self.base, state=self.state)
        self.assertEqual(hits[0]["status"], "settled")
        self.assertEqual(hits[0]["primary"]["value"], "已攻破")
        self.assertTrue(store.retract_claim(claims["已攻破"]["claim_id"], "撤回", base_dir=self.base))
        self.assertEqual(store.query("某算法", base_dir=self.base, state=self.state), [])

    def test_keeper_trust_weighted_and_revision_goes_through_same_ledger(self):
        old_record = {"id": "a_old", "topic": "作息", "query": "你几点睡", "answer": "我睡得晚"}
        store.record_keeper_answer(old_record, neutral_state(trust=80), base_dir=self.base)
        claims = self._claims()
        self.assertEqual(claims[0]["status"], "active")
        old_claim_id = claims[0]["claim_id"]

        # 同一句在低信任下分量不够，只记未定
        low_base = self.tmp / "low_knowledge"
        store.record_keeper_answer(old_record, neutral_state(trust=5), base_dir=low_base)
        low_claims = []
        for card in store.load_cards(low_base).values():
            low_claims.extend(card["claims"].values())
        self.assertEqual(low_claims[0]["status"], "unverified")

        revised = {"id": "a_new", "topic": "作息", "query": "你几点睡", "answer": "我其实睡得早"}
        outcome = store.record_keeper_answer(
            revised,
            neutral_state(trust=50),
            base_dir=self.base,
            attitude="accept",
            old_answer_id="a_old",
        )
        self.assertEqual(outcome["action"], "supersede")
        cards = self._cards()
        old_claim = next(claim for claim in next(iter(cards.values()))["claims"].values() if claim["claim_id"] == old_claim_id)
        self.assertEqual(old_claim["status"], "superseded")
        hits = store.query("你几点睡", base_dir=self.base, state=neutral_state(trust=50))
        self.assertEqual(hits[0]["status"], "settled")
        self.assertEqual(hits[0]["primary"]["statement"], "我其实睡得早")
        # 信任变化后同一份证据的支撑度会重算
        base_future = self.tmp / "trust_knowledge"
        store.record_keeper_answer(old_record, neutral_state(trust=50), base_dir=base_future)
        low = store.query("你几点睡", base_dir=base_future, state=neutral_state(trust=10))
        high = store.query("你几点睡", base_dir=base_future, state=neutral_state(trust=95))
        self.assertGreater(high[0]["snapshot"]["candidates"][0]["support"], low[0]["snapshot"]["candidates"][0]["support"])


class KnowledgeVoiceAndCompileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.base = self.tmp / "knowledge"
        self.wiki = self.tmp / "wiki"
        self.wiki.mkdir()
        self.state = neutral_state()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_voice_prompt_follows_judgment_status(self):
        only = {
            "concept": "椭圆曲线加密",
            "slot": "安全性",
            "status": "settled",
            "primary": {"statement": "依赖离散对数难题"},
            "alternatives": [],
            "evidence": [{"source": "https://example.com/a"}],
        }
        note = voice.judgment_note([only])
        self.assertIn("已信定", note)
        self.assertIn("依赖离散对数难题", note)

        leaning = dict(only, status="leaning", alternatives=[{"statement": "已有实用破解"}])
        note = voice.judgment_note([leaning])
        self.assertIn("倾向", note)
        self.assertIn("另有说法", note)

        disputed = dict(leaning, status="disputed")
        note = voice.judgment_note([disputed])
        self.assertIn("两说存疑", note)
        self.assertIn("不硬选", note)

        deferred = dict(only, status="deferred", primary={"statement": "还没核实"})
        self.assertIn("先搁置", voice.judgment_note([deferred]))

        messages = voice.build("椭圆曲线加密安全吗", [], judgments=[only])
        system = messages[0]["content"]
        self.assertIn("【你判过的】", system)
        self.assertIn("已信定", system)
        self.assertIn("已信定的给结论并带来源", messages[-1]["content"])

    def test_qa_pick_judgments_reads_ledger_near_wiki(self):
        payload = claim_payload("椭圆曲线加密", "安全性", "依赖离散对数难题", "依赖离散对数难题")
        store.ingest_payload(
            payload,
            {"title": "t", "link": "https://example.com/a"},
            "椭圆曲线加密依赖离散对数难题。",
            base_dir=self.base,
            state=self.state,
        )
        with mock.patch.object(qa, "WIKI_DIR", self.wiki):
            hits = qa.pick_judgments("椭圆曲线加密", state=self.state)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["status"], "settled")

    def test_legacy_runtime_samples_migrate_to_ledger(self):
        corpus_dir = self.tmp / "corpus" / "t1"
        corpus_dir.mkdir(parents=True)
        (corpus_dir / "0001.txt").write_text(
            "本期周刊讲密码学发生了什么事。本次事件，仅仅是发现椭圆曲线加密的一个漏洞，不涉及 RSA 加密。",
            encoding="utf-8",
        )
        tasks_path = self.tmp / "tasks.json"
        tasks_path.write_text(
            json.dumps(
                {
                    "tasks": [
                        {
                            "id": "t1",
                            "title": "科技爱好者周刊（第 423 期）：密码学发生了什么事",
                            "link": "https://example.com/423",
                            "corpus_dir": str(corpus_dir),
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.wiki / "423-crypto.md").write_text(
            "---\n"
            "source_links:\n- https://example.com/423\n"
            "confidence: 0.95\n"
            "search_keywords:\n- 椭圆曲线加密\n- 密码学\n"
            "---\n\n"
            "# 科技爱好者周刊（第 423 期）：密码学发生了什么事\n\n"
            "### 实体\n- 椭圆曲线加密\n\n"
            "### 断言\n- 椭圆曲线加密的一个漏洞导致安全性降低。\n",
            encoding="utf-8",
        )
        # 旧样本里主题与语料对不上的词条页只留在可读层，不迁进账本
        (self.wiki / "423-iphone.md").write_text(
            "---\nsource_links:\n- https://example.com/iphone\nconfidence: 0.95\n"
            "search_keywords:\n- iPhone隐私保护\n---\n\n"
            "# 你的隐私你做主：iPhone 隐私保护技巧\n\n"
            "### 断言\n- 椭圆曲线加密的一个漏洞导致安全性降低。\n",
            encoding="utf-8",
        )
        memory_path = self.tmp / "miluan_memory.json"
        memory_path.write_text(
            json.dumps(
                {
                    "facts": [
                        {
                            "text": "因为我需要被爱，而在这之前我得先学会去爱",
                            "topic": "背景",
                            "query": "你为什么养我",
                            "confidence": "存疑",
                            "answer_id": "a1",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        summary = legacy.migrate_runtime(
            wiki_dir=self.wiki,
            memory_path=memory_path,
            tasks_path=tasks_path,
            base_dir=self.base,
            state=self.state,
        )
        self.assertEqual(summary["facts"]["facts"], 1)
        self.assertEqual(summary["wiki"]["pages"], 1)
        self.assertEqual(summary["wiki"]["pages_skipped"], 1)
        cards = store.load_cards(self.base)
        claims = [claim for card in cards.values() for claim in card["claims"].values()]
        self.assertEqual(len(claims), 2)
        fact_claim = next(claim for claim in claims if "被爱" in claim["statement"])
        self.assertEqual(fact_claim["status"], "unverified")
        wiki_claim = next(claim for claim in claims if "椭圆曲线" in claim["statement"])
        self.assertEqual(wiki_claim["status"], "active")
        self.assertIn("发现椭圆曲线加密的一个漏洞", wiki_claim["evidence"][0]["quote"])
        # 再跑一次不重复入账
        legacy.migrate_runtime(
            wiki_dir=self.wiki,
            memory_path=memory_path,
            tasks_path=tasks_path,
            base_dir=self.base,
            state=self.state,
        )
        again = [claim for card in store.load_cards(self.base).values() for claim in card["claims"].values()]
        self.assertEqual(len(again), 2)

    def test_compile_extracts_claims_with_verified_evidence(self):
        source = "科技爱好者周刊：椭圆曲线加密依赖离散对数难题，目前还没有被彻底攻破。"
        model_payload = json.dumps(
            {
                "slug": "ecc",
                "entities": ["椭圆曲线加密"],
                "relations": [["椭圆曲线加密", "依赖", "离散对数"]],
                "assertions": [],
                "search_keywords": ["椭圆曲线", "加密"],
                "confidence": 0.9,
                "related": [],
                "concepts": [
                    {
                        "name": "椭圆曲线加密",
                        "aliases": ["ECC"],
                        "slot": "安全性",
                        "value": "依赖离散对数难题",
                        "statement": "椭圆曲线加密依赖离散对数难题",
                        "kind": "fact",
                        "scope": "",
                        "evidence": [{"quote": "椭圆曲线加密依赖离散对数难题", "confidence": 0.9}],
                        "confidence": 0.9,
                    },
                    {
                        "name": "椭圆曲线加密",
                        "slot": "现状",
                        "value": "未被彻底攻破",
                        "statement": "目前还没有被彻底攻破",
                        "kind": "fact",
                        "scope": "",
                        "evidence": [{"quote": "目前还没有被彻底攻破", "confidence": 0.85}],
                        "confidence": 0.85,
                    },
                ],
                "links": [],
            },
            ensure_ascii=False,
        )
        entry = {
            "title": "密码学",
            "source": "测试来源",
            "summary": source,
            "link": "https://example.com/ecc",
        }
        with mock.patch.object(wiki_compile, "WIKI_DIR", self.wiki), \
                mock.patch.object(wiki_compile.llm_pool, "chat", return_value=model_payload), \
                mock.patch.object(stats_rules, "load_state", return_value=self.state):
            payload = wiki_compile._compile_entry(entry)
        self.assertIsNotNone(payload)
        self.assertIn("椭圆曲线加密依赖离散对数难题", (self.wiki / "ecc.md").read_text(encoding="utf-8"))
        cards = store.load_cards(self.base)
        self.assertEqual(len(cards), 1)
        claims = list(next(iter(cards.values()))["claims"].values())
        self.assertEqual(len(claims), 2)
        self.assertTrue(all(claim["status"] == "active" for claim in claims))
        self.assertTrue(all(claim["evidence"][0]["verified"] for claim in claims))


if __name__ == "__main__":
    unittest.main()
