from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
import threading
import uuid
from datetime import datetime
from pathlib import Path

from filelock import FileLock

from miluan.core import atomic
from miluan.core import paths
from miluan.knowledge import judge
from miluan.knowledge.claims import (
    clamp,
    claim_id_for,
    claim_support,
    concept_id_for,
    detect_lang,
    normalize_key,
    normalize_kind,
    normalize_quote,
    normalize_slot,
    normalize_text,
    normalize_value,
    verify_quote,
)

# 认知账本：events.jsonl 是唯一事实，概念卡与别名索引都是从事件重放出来的投影
STORE_VERSION = 1
LOCK_WAIT_SECONDS = 10
MAX_ALIASES = 12
MAX_NAMES_PER_LANG = 8
MAX_EVIDENCE_PER_CLAIM = 8

log = logging.getLogger("knowledge")
_THREAD_LOCK = threading.RLock()


def knowledge_dir_for(wiki_dir) -> Path:
    # 跟着知识页目录走：测试换 wiki 目录时不会写到真实运行目录
    return Path(wiki_dir).parent / "knowledge"


def base_dir_near(path) -> Path:
    return Path(path).parent / "knowledge"


def _base(base_dir=None) -> Path:
    return Path(base_dir) if base_dir else paths.KNOWLEDGE_DIR


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_{uuid.uuid4().hex[:6]}"


def keeper_source(answer_id: str) -> str:
    return f"keeper://answer/{str(answer_id or '').strip()}"


def _events_path(base: Path) -> Path:
    return base / "events.jsonl"


def _concepts_dir(base: Path) -> Path:
    return base / "concepts"


def _index_path(base: Path) -> Path:
    return base / "index.json"


def _lock(base: Path) -> FileLock:
    base.mkdir(parents=True, exist_ok=True)
    return FileLock(str(base / ".knowledge.lock"), timeout=LOCK_WAIT_SECONDS)


def _write_atomic(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def _read_events(base: Path) -> list[dict]:
    path = _events_path(base)
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            log.warning("知识事件日志有一行坏 JSON，跳过")
            continue
        if isinstance(row, dict) and row.get("type"):
            rows.append(row)
    return rows


def _empty_card(concept_id: str, ts: str) -> dict:
    return {
        "concept_id": concept_id,
        "names": {"zh": [], "en": []},
        "aliases": [],
        "slots": [],
        "related": [],
        "claims": {},
        "judgments": {},
        "merged_into": None,
        "created_ts": ts,
        "updated_ts": ts,
    }


def _card_from_json(data: dict) -> dict | None:
    if not isinstance(data, dict) or not data.get("concept_id"):
        return None
    card = _empty_card(str(data["concept_id"]), str(data.get("created_ts") or ""))
    names = data.get("names")
    if isinstance(names, dict):
        for lang, items in names.items():
            if isinstance(items, list):
                card["names"][str(lang)] = [str(item) for item in items if str(item).strip()]
    aliases = data.get("aliases")
    if isinstance(aliases, list):
        card["aliases"] = [str(item) for item in aliases if str(item).strip()]
    related = data.get("related")
    if isinstance(related, list):
        card["related"] = [str(item) for item in related if str(item).strip()]
    claims = data.get("claims")
    if isinstance(claims, list):
        for claim in claims:
            if isinstance(claim, dict) and claim.get("claim_id"):
                row = copy.deepcopy(claim)
                row.setdefault("conflicts_with", [])
                card["claims"][str(row["claim_id"])] = row
    elif isinstance(claims, dict):
        for claim_id, claim in claims.items():
            if isinstance(claim, dict):
                row = copy.deepcopy(claim)
                row.setdefault("claim_id", str(claim_id))
                row.setdefault("conflicts_with", [])
                card["claims"][str(row["claim_id"])] = row
    judgments = data.get("judgments")
    if isinstance(judgments, dict):
        card["judgments"] = copy.deepcopy(judgments)
    card["merged_into"] = data.get("merged_into")
    card["updated_ts"] = str(data.get("updated_ts") or card["created_ts"])
    card["slots"] = _slots_of(card)
    return card


def _card_to_json(card: dict) -> dict:
    out = copy.deepcopy(card)
    out["claims"] = [out["claims"][key] for key in sorted(out["claims"])]
    out["slots"] = _slots_of(card)
    return out


def _slots_of(card: dict) -> list[str]:
    return sorted(
        {
            str(claim.get("slot") or "general")
            for claim in (card.get("claims") or {}).values()
            if claim.get("status") not in judge.TERMINAL_STATUSES
        }
    )


def _append_name(card: dict, name: str, lang: str = "") -> None:
    clean = normalize_text(name)
    if not clean:
        return
    lang = lang if lang in ("zh", "en") else detect_lang(clean)
    bucket = card["names"].setdefault(lang, [])
    if clean not in bucket and len(bucket) < MAX_NAMES_PER_LANG:
        bucket.append(clean)


def _append_alias(card: dict, alias: str) -> None:
    clean = normalize_text(alias)
    if not clean:
        return
    known = {normalize_key(item) for item in _all_names(card)}
    if normalize_key(clean) in known:
        return
    if clean not in card["aliases"] and len(card["aliases"]) < MAX_ALIASES:
        card["aliases"].append(clean)


def _all_names(card: dict) -> list[str]:
    names = []
    for items in (card.get("names") or {}).values():
        names.extend(items or [])
    names.extend(card.get("aliases") or [])
    return names


def _ensure_card(cards: dict, concept_id: str, ts: str, name: str = "", lang: str = "") -> dict:
    if concept_id not in cards:
        cards[concept_id] = _empty_card(concept_id, ts)
    card = cards[concept_id]
    if name:
        _append_name(card, name, lang)
    if ts:
        card["updated_ts"] = ts
    return card


def _merge_evidence(old: list[dict], new: list[dict]) -> list[dict]:
    merged = list(old or [])
    seen = {
        (str(item.get("source") or ""), normalize_key(item.get("quote") or ""))
        for item in merged
        if isinstance(item, dict)
    }
    for item in new or []:
        if not isinstance(item, dict):
            continue
        key = (str(item.get("source") or ""), normalize_key(item.get("quote") or ""))
        if key in seen:
            continue
        seen.add(key)
        merged.append(copy.deepcopy(item))
    return merged[-MAX_EVIDENCE_PER_CLAIM:]


def _apply_event(cards: dict, event: dict) -> None:
    typ = event.get("type")
    ts = str(event.get("ts") or "")
    if typ == "introduce":
        concept_id = str(event.get("concept_id") or "")
        if not concept_id:
            return
        card = _ensure_card(cards, concept_id, ts, str(event.get("name") or ""), str(event.get("lang") or ""))
        names = event.get("names")
        if isinstance(names, dict):
            for lang, items in names.items():
                for item in items or []:
                    _append_name(card, str(item), str(lang))
        for alias in event.get("aliases") or []:
            _append_alias(card, str(alias))
        for target in event.get("related") or []:
            if target and target != concept_id and target not in card["related"]:
                card["related"].append(str(target))
        card["updated_ts"] = ts or card["updated_ts"]
        return

    if typ == "link":
        source_id = str(event.get("concept_id") or "")
        target_id = str(event.get("target_id") or "")
        if not source_id or not target_id or source_id == target_id:
            return
        source = _ensure_card(cards, source_id, ts)
        target = _ensure_card(cards, target_id, ts)
        if target_id not in source["related"]:
            source["related"].append(target_id)
        if source_id not in target["related"]:
            target["related"].append(source_id)
        source["updated_ts"] = ts or source["updated_ts"]
        target["updated_ts"] = ts or target["updated_ts"]
        return

    if typ == "merge":
        source_id = str(event.get("source_id") or "")
        target_id = str(event.get("target_id") or "")
        if not source_id or not target_id or source_id == target_id:
            return
        source = _ensure_card(cards, source_id, ts)
        target = _ensure_card(cards, target_id, ts)
        for claim_id, claim in list(source["claims"].items()):
            row = copy.deepcopy(claim)
            row["concept_id"] = target_id
            target["claims"][claim_id] = row
        source["claims"] = {}
        for lang, items in source["names"].items():
            for item in items:
                _append_name(target, item, lang)
        for alias in source["aliases"]:
            _append_alias(target, alias)
        for related in source["related"]:
            target_card_id = str(cards.get(related, {}).get("merged_into") or related)
            if target_card_id not in (target_id, source_id) and target_card_id not in target["related"]:
                target["related"].append(target_card_id)
        source["merged_into"] = target_id
        source["updated_ts"] = ts or source["updated_ts"]
        target["updated_ts"] = ts or target["updated_ts"]
        return

    if typ == "split":
        source_id = str(event.get("source_id") or "")
        target_id = str(event.get("target_id") or "")
        if not source_id or not target_id or source_id == target_id:
            return
        source = _ensure_card(cards, source_id, ts)
        target = _ensure_card(cards, target_id, ts, str(event.get("name") or ""), str(event.get("lang") or ""))
        for alias in event.get("aliases") or []:
            _append_alias(target, str(alias))
        for claim_id in event.get("claim_ids") or []:
            claim = source["claims"].pop(str(claim_id), None)
            if claim:
                row = copy.deepcopy(claim)
                row["concept_id"] = target_id
                target["claims"][str(claim_id)] = row
        source["updated_ts"] = ts or source["updated_ts"]
        target["updated_ts"] = ts or target["updated_ts"]
        return

    concept_id = str(event.get("concept_id") or "")
    if not concept_id:
        return
    card = _ensure_card(cards, concept_id, ts)

    if typ == "assert":
        claim = event.get("claim") or {}
        claim_id = str(claim.get("claim_id") or "")
        if not claim_id:
            return
        row = copy.deepcopy(claim)
        row.setdefault("conflicts_with", [])
        row.setdefault("supersedes", None)
        row.setdefault("superseded_by", None)
        row.setdefault("reinforce_count", 0)
        row.setdefault("merged_into", None)
        card["claims"][claim_id] = row
        card["updated_ts"] = ts or card["updated_ts"]
        return

    if typ == "reinforce":
        claim_id = str(event.get("claim_id") or "")
        claim = card["claims"].get(claim_id)
        if not claim:
            return
        claim["evidence"] = _merge_evidence(claim.get("evidence") or [], event.get("evidence") or [])
        if event.get("confidence") is not None:
            claim["confidence"] = clamp(max(float(claim.get("confidence") or 0), float(event.get("confidence") or 0)))
        claim["reinforce_count"] = int(event.get("reinforce_count", int(claim.get("reinforce_count") or 0) + 1))
        claim["last_supported"] = ts or claim.get("last_supported")
        if event.get("status"):
            claim["status"] = str(event["status"])
        card["updated_ts"] = ts or card["updated_ts"]
        return

    if typ == "revise":
        old_id = str(event.get("old_claim_id") or "")
        new_claim = event.get("new_claim") or {}
        new_id = str(new_claim.get("claim_id") or "")
        if not new_id:
            return
        old = card["claims"].get(old_id)
        if old:
            old["status"] = "superseded"
            old["superseded_by"] = new_id
        row = copy.deepcopy(new_claim)
        row.setdefault("supersedes", old_id or None)
        row.setdefault("superseded_by", None)
        row.setdefault("conflicts_with", [])
        row.setdefault("reinforce_count", 0)
        row["status"] = row.get("status") or "active"
        card["claims"][new_id] = row
        card["updated_ts"] = ts or card["updated_ts"]
        return

    if typ == "dispute":
        ids = [str(item) for item in (event.get("claim_ids") or []) if item]
        old_id = str(event.get("old_claim_id") or "")
        new_claim = event.get("new_claim") or {}
        new_id = str(new_claim.get("claim_id") or "")
        if old_id:
            ids.append(old_id)
        if new_id:
            row = copy.deepcopy(new_claim)
            row.setdefault("supersedes", None)
            row.setdefault("superseded_by", None)
            row.setdefault("conflicts_with", [])
            row.setdefault("reinforce_count", 0)
            row["status"] = "disputed"
            card["claims"][new_id] = row
            ids.append(new_id)
        unique_ids = list(dict.fromkeys(item for item in ids if item in card["claims"]))
        for claim_id in unique_ids:
            claim = card["claims"][claim_id]
            claim["status"] = "disputed"
            conflicts = list(claim.get("conflicts_with") or [])
            for other in unique_ids:
                if other != claim_id and other not in conflicts:
                    conflicts.append(other)
            claim["conflicts_with"] = conflicts
        card["updated_ts"] = ts or card["updated_ts"]
        return

    if typ == "retract":
        claim_id = str(event.get("claim_id") or "")
        claim = card["claims"].get(claim_id)
        if claim:
            claim["status"] = "retracted"
            claim["note"] = str(event.get("reason") or "")
            card["updated_ts"] = ts or card["updated_ts"]
        return

    if typ == "resolve":
        winner_id = str(event.get("winner_claim_id") or "")
        winner = card["claims"].get(winner_id)
        for claim_id in event.get("loser_claim_ids") or []:
            loser = card["claims"].get(str(claim_id))
            if loser:
                loser["status"] = "superseded"
                if winner_id:
                    loser["superseded_by"] = winner_id
                loser["note"] = str(event.get("reason") or "")
        if winner:
            winner["status"] = "active"
            winner["conflicts_with"] = []
            winner["superseded_by"] = None
        card["updated_ts"] = ts or card["updated_ts"]
        return

    if typ == "judged":
        slot = str(event.get("slot") or "general")
        snapshot = event.get("snapshot")
        if isinstance(snapshot, dict):
            card["judgments"][slot] = copy.deepcopy(snapshot)
            card["updated_ts"] = ts or card["updated_ts"]
        return


def _project(events: list[dict]) -> dict:
    cards: dict = {}
    for event in events:
        try:
            _apply_event(cards, event)
        except Exception:
            log.warning("知识事件重放跳过一条：%s", event.get("type"), exc_info=True)
    return cards


def _rebuild_locked(base: Path) -> dict:
    events = _read_events(base)
    cards = _project(events)
    concepts_dir = _concepts_dir(base)
    concepts_dir.mkdir(parents=True, exist_ok=True)
    expected = set()
    for concept_id, card in cards.items():
        path = concepts_dir / f"{concept_id}.json"
        expected.add(path.name)
        _write_atomic(path, json.dumps(_card_to_json(card), ensure_ascii=False, indent=2))
    for path in concepts_dir.glob("*.json"):
        if path.name not in expected:
            try:
                path.unlink()
            except OSError:
                pass
    index = {
        "version": STORE_VERSION,
        "events_count": len(events),
        "last_event_id": events[-1].get("event_id") if events else None,
        "concepts": sorted(cards),
        "updated_ts": _now(),
    }
    _write_atomic(_index_path(base), json.dumps(index, ensure_ascii=False, indent=2))
    return cards


def rebuild(base_dir=None) -> dict:
    base = _base(base_dir)
    with _THREAD_LOCK:
        with _lock(base):
            cards = _rebuild_locked(base)
    return {cid: _card_to_json(card) for cid, card in cards.items()}


def _load_cards_checked(base: Path) -> dict | None:
    events = _read_events(base)
    index = None
    index_path = _index_path(base)
    if index_path.exists():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            index = None
    if not isinstance(index, dict) or index.get("version") != STORE_VERSION:
        return None
    if int(index.get("events_count") or 0) != len(events):
        return None
    if (index.get("last_event_id") or None) != (events[-1].get("event_id") if events else None):
        return None
    cards = {}
    concepts_dir = _concepts_dir(base)
    if not events:
        return cards if not concepts_dir.exists() or not list(concepts_dir.glob("*.json")) else None
    for concept_id in index.get("concepts") or []:
        path = concepts_dir / f"{concept_id}.json"
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        card = _card_from_json(data)
        if card is None:
            return None
        cards[str(concept_id)] = card
    return cards


def _ensure_cards(base: Path) -> dict:
    cards = _load_cards_checked(base)
    if cards is not None:
        return cards
    base.mkdir(parents=True, exist_ok=True)
    with _lock(base):
        cards = _load_cards_checked(base)
        if cards is not None:
            return cards
        return _rebuild_locked(base)


def load_cards(base_dir=None) -> dict:
    base = _base(base_dir)
    with _THREAD_LOCK:
        return _ensure_cards(base)


def append_events(events: list[dict], base_dir=None, *, round_no: int = 0, actor: str = "system") -> list[dict]:
    if not events:
        return []
    base = _base(base_dir)
    rows = []
    ts = _now()
    for event in events:
        row = dict(event)
        row.setdefault("event_id", _new_id("ke"))
        row.setdefault("ts", ts)
        row.setdefault("round", int(round_no or 0))
        row.setdefault("actor", actor)
        rows.append(row)
    with _THREAD_LOCK:
        with _lock(base):
            path = _events_path(base)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                for row in rows:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            _rebuild_locked(base)
    return rows


def _values(state: dict | None) -> dict:
    if state is not None:
        return judge.values_from_state(state)
    try:
        from miluan.core import stats_rules

        return judge.values_from_state(stats_rules.load_state())
    except Exception:
        return judge.values_from_state({})


def _resolve_card(cards: dict, text: str) -> dict | None:
    """按概念名/别名定位概念卡；已被合并的顺着 merged_into 找到当前卡。"""
    target = normalize_key(text)
    if not target:
        return None
    best = None
    best_score = 0.0
    for card in cards.values():
        for alias in _all_names(card):
            key = normalize_key(alias)
            if not key:
                continue
            if key == target:
                return _follow_merged(cards, card)
            if len(key) >= 2 and (key in target or target in key):
                score = len(min(key, target, key=len)) / max(len(key), len(target), 1)
                if score > best_score:
                    best_score = score
                    best = card
    if best is not None:
        return _follow_merged(cards, best)
    return None


def _follow_merged(cards: dict, card: dict) -> dict:
    seen = set()
    current = card
    while current and current.get("merged_into") and current["concept_id"] not in seen:
        seen.add(current["concept_id"])
        nxt = cards.get(str(current["merged_into"]))
        if not nxt:
            break
        current = nxt
    return current


def introduce(name: str, *, aliases: list[str] | None = None, lang: str = "", base_dir=None, round_no: int = 0, actor: str = "compile") -> str:
    base = _base(base_dir)
    clean = normalize_text(name)
    if not clean:
        clean = "未命名概念"
    cards = _ensure_cards(base)
    existing = _resolve_card(cards, clean)
    if existing:
        concept_id = existing["concept_id"]
        known = {normalize_key(item) for item in _all_names(existing)}
        fresh = [alias for alias in (aliases or []) if normalize_key(alias) and normalize_key(alias) not in known]
        if fresh:
            append_events(
                [{
                    "type": "introduce",
                    "concept_id": concept_id,
                    "name": clean,
                    "lang": lang or detect_lang(clean),
                    "aliases": fresh,
                }],
                base_dir=base,
                round_no=round_no,
                actor=actor,
            )
        return concept_id
    concept_id = concept_id_for(clean)
    append_events(
        [{
            "type": "introduce",
            "concept_id": concept_id,
            "name": clean,
            "lang": lang or detect_lang(clean),
            "aliases": [alias for alias in (aliases or []) if normalize_text(alias)],
        }],
        base_dir=base,
        round_no=round_no,
        actor=actor,
    )
    return concept_id


def _new_claim(concept_id: str, slot: str, value: str, statement: str, kind: str, scope, evidence: list[dict], confidence: float, ts: str, status: str = "unverified") -> dict:
    return {
        "claim_id": _new_id("cl"),
        "concept_id": concept_id,
        "slot": slot,
        "value": value,
        "statement": statement,
        "kind": kind,
        "scope": scope if isinstance(scope, (str, dict, list, type(None))) else str(scope),
        "evidence": copy.deepcopy(evidence or []),
        "confidence": round(clamp(confidence), 3),
        "first_seen": ts,
        "last_supported": ts,
        "status": status,
        "supersedes": None,
        "superseded_by": None,
        "conflicts_with": [],
        "reinforce_count": 0,
    }


def propose_claim(
    concept_id: str,
    slot: str,
    value: str,
    statement: str,
    kind: str = "fact",
    scope="",
    evidence: list[dict] | None = None,
    confidence: float = 0.0,
    *,
    op: str = "add",
    base_dir=None,
    round_no: int = 0,
    actor: str = "compile",
    state: dict | None = None,
    values: dict | None = None,
    bias: float = 0.0,
) -> dict:
    """后端校验并落账一条命题提议：同值加固、异值按数值判决改口/存疑/守旧。"""
    base = _base(base_dir)
    values = values or _values(state)
    threshold = judge.accept_threshold(values)
    trust = values.get("trust", 50)
    cards = _ensure_cards(base)
    card = cards.get(concept_id)
    if card is None:
        card = _ensure_card(cards, concept_id, _now())
        append_events(
            [{"type": "introduce", "concept_id": concept_id, "name": statement[:40], "lang": "zh"}],
            base_dir=base,
            round_no=round_no,
            actor=actor,
        )
        cards = _ensure_cards(base)
        card = cards[concept_id]
    evidence = list(evidence or [])
    slot = normalize_slot(slot)
    kind = normalize_kind(kind)
    statement = normalize_text(statement) or normalize_text(value)
    value = normalize_text(value) or statement
    ts = _now()
    existing = [
        claim
        for claim in card["claims"].values()
        if claim.get("slot") == slot
        and claim.get("kind") == kind
        and claim.get("status") not in judge.TERMINAL_STATUSES
    ]

    same = [claim for claim in existing if normalize_value(claim.get("value")) == normalize_value(value)]
    if same:
        target = sorted(same, key=lambda claim: (0 if claim.get("status") == "active" else 1, claim.get("claim_id") or ""))[0]
        merged_evidence = _merge_evidence(target.get("evidence") or [], evidence)
        candidate = {**target, "evidence": merged_evidence}
        support, evidenced = claim_support(candidate, trust)
        activate = evidenced and support >= threshold and target.get("status") == "unverified"
        event = {
            "type": "reinforce",
            "concept_id": concept_id,
            "claim_id": target["claim_id"],
            "slot": slot,
            "evidence": evidence,
            "confidence": max(float(target.get("confidence") or 0), float(confidence or 0)),
            "reinforce_count": int(target.get("reinforce_count") or 0) + 1,
            "status": "active" if activate else target.get("status"),
            "reason": "同值加固",
        }
        append_events([event], base_dir=base, round_no=round_no, actor=actor)
        return {
            "action": "reinforce",
            "claim_id": target["claim_id"],
            "status": event["status"],
            "support": round(support, 3),
            "threshold": round(threshold, 3),
        }

    new_claim = _new_claim(concept_id, slot, value, statement, kind, scope, evidence, confidence, ts, "unverified")
    new_support, new_evidenced = claim_support(new_claim, trust)

    if not existing:
        status = "active" if (new_evidenced and new_support >= threshold) else "unverified"
        new_claim["status"] = status
        append_events(
            [{
                "type": "assert",
                "concept_id": concept_id,
                "claim": new_claim,
                "reason": "首条命题入账",
                "threshold": round(threshold, 3),
                "support": round(new_support, 3),
            }],
            base_dir=base,
            round_no=round_no,
            actor=actor,
        )
        return {
            "action": "assert",
            "claim_id": new_claim["claim_id"],
            "status": status,
            "support": round(new_support, 3),
            "threshold": round(threshold, 3),
        }

    def _priority(claim: dict):
        status_rank = {"active": 0, "disputed": 1, "unverified": 2}.get(claim.get("status"), 3)
        return (status_rank, -claim_support(claim, trust)[0], claim.get("claim_id") or "")

    old = sorted(existing, key=_priority)[0]

    if op in ("retract", "撤回") and normalize_value(value) in (normalize_value(old.get("value")), normalize_value(old.get("statement"))):
        append_events(
            [{"type": "retract", "concept_id": concept_id, "claim_id": old["claim_id"], "reason": "撤回提议"}],
            base_dir=base,
            round_no=round_no,
            actor=actor,
        )
        return {"action": "retract", "claim_id": old["claim_id"]}

    decision = judge.judge_conflict(new_claim, old, values, bias=bias)
    if op in ("dispute", "存疑") and new_evidenced and new_support >= threshold * 0.7:
        decision = {**decision, "decision": "dispute", "reason": "提出争议且有据，按两说存疑落账"}

    outcome = decision.get("decision")
    if outcome == "supersede":
        new_claim["status"] = "active"
        new_claim["supersedes"] = old["claim_id"]
        append_events(
            [{
                "type": "revise",
                "concept_id": concept_id,
                "slot": slot,
                "old_claim_id": old["claim_id"],
                "new_claim": new_claim,
                "reason": decision.get("reason") or "",
                "decision": decision,
            }],
            base_dir=base,
            round_no=round_no,
            actor=actor,
        )
        return {
            "action": "supersede",
            "claim_id": new_claim["claim_id"],
            "old_claim_id": old["claim_id"],
            "status": "active",
            "decision": decision,
        }

    if outcome == "dispute":
        new_claim["status"] = "disputed"
        new_claim["conflicts_with"] = [old["claim_id"]]
        append_events(
            [{
                "type": "dispute",
                "concept_id": concept_id,
                "slot": slot,
                "old_claim_id": old["claim_id"],
                "new_claim": new_claim,
                "reason": decision.get("reason") or "",
                "decision": decision,
            }],
            base_dir=base,
            round_no=round_no,
            actor=actor,
        )
        return {
            "action": "dispute",
            "claim_id": new_claim["claim_id"],
            "old_claim_id": old["claim_id"],
            "status": "disputed",
            "decision": decision,
        }

    # 守旧或无据：新说法只挂成未定候选，不能压过旧说
    new_claim["status"] = "unverified"
    new_claim["conflicts_with"] = [old["claim_id"]]
    append_events(
        [{
            "type": "assert",
            "concept_id": concept_id,
            "claim": new_claim,
            "reason": decision.get("reason") or "",
            "decision": decision,
        }],
        base_dir=base,
        round_no=round_no,
        actor=actor,
    )
    return {
        "action": outcome or "hold_new",
        "claim_id": new_claim["claim_id"],
        "old_claim_id": old["claim_id"],
        "status": "unverified",
        "decision": decision,
    }


def ingest_payload(
    payload: dict,
    entry: dict,
    source_text: str,
    *,
    source_type: str = "article",
    base_dir=None,
    round_no: int = 0,
    actor: str = "compile",
    state: dict | None = None,
) -> dict:
    """编译器只产出命题提议与原文摘录；证据核不到的丢弃，落账由后端判决。"""
    base = _base(base_dir)
    items = payload.get("concepts") if isinstance(payload, dict) else None
    summary = {"concepts": 0, "claims": 0, "drew": 0, "dropped_evidence": 0, "links": 0}
    if not isinstance(items, list) or not items:
        return summary
    values = _values(state)
    source = str(entry.get("link") or entry.get("source") or "")
    for item in items:
        if not isinstance(item, dict):
            continue
        name = normalize_text(item.get("name") or item.get("concept") or "")
        if not name:
            continue
        aliases = [normalize_text(alias) for alias in (item.get("aliases") or []) if normalize_text(alias)]
        concept_id = introduce(name, aliases=aliases, lang=str(item.get("lang") or ""), base_dir=base, round_no=round_no, actor=actor)
        summary["concepts"] += 1
        slot = normalize_slot(item.get("slot") or name)
        statement = normalize_text(item.get("statement") or item.get("value") or name)
        value = normalize_text(item.get("value") or statement)
        kind = normalize_kind(item.get("kind"))
        scope = item.get("scope") or ""
        item_confidence = clamp(item.get("confidence"), 0.0, 1.0)
        raw_evidence = item.get("evidence")
        if isinstance(raw_evidence, (str, dict)):
            raw_evidence = [raw_evidence]
        if not isinstance(raw_evidence, list):
            raw_evidence = []
        evidence = []
        for raw in raw_evidence:
            if isinstance(raw, str):
                raw = {"quote": raw}
            if not isinstance(raw, dict):
                continue
            quote = normalize_quote(raw.get("quote") or raw.get("text") or "")
            if not verify_quote(quote, source_text):
                summary["dropped_evidence"] += 1
                continue
            conf = raw.get("confidence", item_confidence or 0.7)
            evidence.append(
                {
                    "source": str(raw.get("source") or source),
                    "quote": quote,
                    "source_type": str(raw.get("source_type") or source_type),
                    "confidence": round(clamp(conf), 3),
                    "verified": True,
                }
            )
        if not evidence and item_confidence <= 0:
            item_confidence = 0.0
        confidence = item_confidence or (max((ev["confidence"] for ev in evidence), default=0.0))
        outcome = propose_claim(
            concept_id,
            slot,
            value,
            statement,
            kind,
            scope,
            evidence,
            confidence,
            op=str(item.get("op") or "add"),
            base_dir=base,
            round_no=round_no,
            actor=actor,
            values=values,
        )
        summary["claims"] += 1
        if outcome.get("action") in ("supersede", "dispute"):
            summary["drew"] += 1
    for link in payload.get("links") or []:
        if not isinstance(link, dict):
            continue
        cards = _ensure_cards(base)
        left = _resolve_card(cards, str(link.get("from") or link.get("source") or ""))
        right = _resolve_card(cards, str(link.get("to") or link.get("target") or ""))
        if not left or not right or left["concept_id"] == right["concept_id"]:
            continue
        append_events(
            [{
                "type": "link",
                "concept_id": left["concept_id"],
                "target_id": right["concept_id"],
                "relation": normalize_text(link.get("relation") or ""),
            }],
            base_dir=base,
            round_no=round_no,
            actor=actor,
        )
        summary["links"] += 1
    return summary


def record_keeper_answer(
    record: dict,
    state: dict | None = None,
    *,
    base_dir=None,
    round_no: int = 0,
    verdict: str = "",
    attitude: str = "",
    old_answer_id: str = "",
) -> dict:
    """养育人回答/更正落进同一本认知账本：来源按信任加权，改口仍看她的数值。"""
    base = _base(base_dir)
    topic = normalize_text(record.get("topic") or record.get("query") or "养育人说的事")
    query = normalize_text(record.get("query") or topic)
    answer = normalize_text(record.get("answer") or "")
    if not answer:
        return {"action": "skip"}
    concept_id = introduce(topic, aliases=[query] if query != topic else [], base_dir=base, round_no=round_no, actor="keeper")
    slot = normalize_slot(query or topic)
    confidence_map = {"strong": 0.9, "weak": 0.55, "absurd": 0.25}
    if attitude == "accept":
        confidence = 0.85
    elif attitude in ("resist", "unsure"):
        confidence = 0.7
    else:
        confidence = confidence_map.get(str(verdict or "").lower(), 0.75)
    evidence = [
        {
            "source": keeper_source(record.get("id") or ""),
            "quote": answer,
            "source_type": "keeper",
            "confidence": confidence,
            "verified": True,
        }
    ]
    bias = 0.05
    if attitude == "accept":
        bias = 0.15
    elif attitude == "resist":
        bias = -0.25
    elif attitude == "unsure":
        bias = -0.10
    return propose_claim(
        concept_id,
        slot,
        answer,
        answer,
        "fact",
        "养育人说的",
        evidence,
        confidence,
        op="add",
        base_dir=base,
        round_no=round_no,
        actor="keeper",
        state=state,
        bias=bias,
    )


def retract_claim(claim_id: str, reason: str = "", *, base_dir=None, round_no: int = 0, actor: str = "system") -> bool:
    base = _base(base_dir)
    cards = _ensure_cards(base)
    for concept_id, card in cards.items():
        if claim_id in card["claims"]:
            append_events(
                [{"type": "retract", "concept_id": concept_id, "claim_id": claim_id, "reason": reason}],
                base_dir=base,
                round_no=round_no,
                actor=actor,
            )
            return True
    return False


def dispute_claim(concept_id: str, claim_ids: list[str], reason: str = "", *, base_dir=None, round_no: int = 0, actor: str = "system") -> bool:
    base = _base(base_dir)
    cards = _ensure_cards(base)
    card = cards.get(concept_id)
    ids = [cid for cid in claim_ids if card and cid in card["claims"]]
    if not ids:
        return False
    append_events(
        [{"type": "dispute", "concept_id": concept_id, "claim_ids": ids, "reason": reason}],
        base_dir=base,
        round_no=round_no,
        actor=actor,
    )
    return True


def resolve_claim(concept_id: str, winner_claim_id: str, loser_claim_ids: list[str] | None = None, reason: str = "", *, base_dir=None, round_no: int = 0, actor: str = "system") -> bool:
    base = _base(base_dir)
    cards = _ensure_cards(base)
    card = cards.get(concept_id)
    if not card or winner_claim_id not in card["claims"]:
        return False
    losers = [cid for cid in (loser_claim_ids or []) if cid in card["claims"] and cid != winner_claim_id]
    append_events(
        [{
            "type": "resolve",
            "concept_id": concept_id,
            "winner_claim_id": winner_claim_id,
            "loser_claim_ids": losers,
            "reason": reason,
        }],
        base_dir=base,
        round_no=round_no,
        actor=actor,
    )
    return True


def link_concepts(left: str, right: str, *, relation: str = "", base_dir=None, round_no: int = 0, actor: str = "system") -> bool:
    base = _base(base_dir)
    cards = _ensure_cards(base)
    left_card = _resolve_card(cards, left)
    right_card = _resolve_card(cards, right)
    if not left_card or not right_card or left_card["concept_id"] == right_card["concept_id"]:
        return False
    append_events(
        [{
            "type": "link",
            "concept_id": left_card["concept_id"],
            "target_id": right_card["concept_id"],
            "relation": relation,
        }],
        base_dir=base,
        round_no=round_no,
        actor=actor,
    )
    return True


def merge_concepts(source: str, target: str, *, base_dir=None, round_no: int = 0, actor: str = "system") -> bool:
    base = _base(base_dir)
    cards = _ensure_cards(base)
    source_card = _resolve_card(cards, source)
    target_card = _resolve_card(cards, target)
    if not source_card or not target_card or source_card["concept_id"] == target_card["concept_id"]:
        return False
    append_events(
        [{
            "type": "merge",
            "source_id": source_card["concept_id"],
            "target_id": target_card["concept_id"],
            "reason": "别名合并",
        }],
        base_dir=base,
        round_no=round_no,
        actor=actor,
    )
    return True


def split_concept(source: str, new_name: str, claim_ids: list[str], *, aliases: list[str] | None = None, base_dir=None, round_no: int = 0, actor: str = "system") -> str:
    base = _base(base_dir)
    cards = _ensure_cards(base)
    source_card = _resolve_card(cards, source)
    if not source_card:
        return ""
    target_id = concept_id_for(new_name)
    if target_id == source_card["concept_id"]:
        return ""
    append_events(
        [{
            "type": "split",
            "source_id": source_card["concept_id"],
            "target_id": target_id,
            "name": normalize_text(new_name),
            "lang": detect_lang(new_name),
            "aliases": [alias for alias in (aliases or []) if normalize_text(alias)],
            "claim_ids": list(claim_ids or []),
        }],
        base_dir=base,
        round_no=round_no,
        actor=actor,
    )
    return target_id


def _tokens(text: str) -> list[str]:
    import jieba

    words = []
    for word in jieba.cut(str(text or "").lower()):
        word = word.strip()
        if len(word) >= 2 and word not in words:
            words.append(word)
    return words


def _card_match_score(card: dict, qkey: str, q_tokens: set[str]) -> float:
    score = 0.0
    for alias in _all_names(card):
        key = normalize_key(alias)
        if not key:
            continue
        if key in qkey:
            score += 3.0 + min(len(key), 20) / 100.0
            continue
        alias_tokens = set(_tokens(alias))
        overlap = alias_tokens & q_tokens
        if overlap:
            score += 0.8 * len(overlap)
            continue
        if len(key) >= 2 and any(len(token) >= 2 and token in key for token in q_tokens):
            score += 0.5
    return score


def query(
    question: str,
    *,
    base_dir=None,
    state: dict | None = None,
    record: bool = True,
    round_no: int = 0,
) -> list[dict]:
    """按概念/别名/轻声关键词定位概念卡，取相关槽位并现算判决；记录 judged 快照供回查。"""
    base = _base(base_dir)
    qkey = normalize_key(question)
    q_tokens = set(_tokens(question))
    if not qkey and not q_tokens:
        return []
    cards = _ensure_cards(base)
    values = _values(state)

    direct: list[tuple[float, dict]] = []
    for card in cards.values():
        if card.get("merged_into"):
            continue
        score = _card_match_score(card, qkey, q_tokens)
        if score > 0:
            direct.append((score, card))
    direct.sort(key=lambda item: (-item[0], item[1]["concept_id"]))
    selected: list[tuple[dict, int, float]] = [(card, 0, score) for score, card in direct[:2]]

    if not selected:
        # 没点到概念名，就按关键词落在命题正文上的重合度找；至少重合两个词才认
        scored = []
        for card in cards.values():
            if card.get("merged_into"):
                continue
            best = 0
            for claim in card["claims"].values():
                if claim.get("status") in judge.TERMINAL_STATUSES:
                    continue
                text = f"{claim.get('statement') or ''} {claim.get('slot') or ''}"
                best = max(best, len(set(_tokens(text)) & q_tokens))
            if best >= 2:
                scored.append((best, card))
        scored.sort(key=lambda item: (-item[0], item[1]["concept_id"]))
        selected = [(card, 0, float(score)) for score, card in scored[:2]]

    seen_ids = {card["concept_id"] for card, _, _ in selected}
    hop_cards: list[tuple[dict, int, float]] = []
    for card, hop, score in list(selected):
        for related_id in card.get("related") or []:
            related = cards.get(str(related_id))
            if not related:
                continue
            related = _follow_merged(cards, related)
            if related["concept_id"] in seen_ids or related.get("merged_into"):
                continue
            seen_ids.add(related["concept_id"])
            hop_cards.append((related, 1, score * 0.5))
    selected.extend(hop_cards[:2])

    results: list[dict] = []
    judged_events: list[dict] = []
    for card, hop, score in selected:
        slots_map: dict[str, list[dict]] = {}
        for claim in card["claims"].values():
            if claim.get("status") in judge.TERMINAL_STATUSES:
                continue
            slots_map.setdefault(str(claim.get("slot") or "general"), []).append(claim)
        if not slots_map:
            continue
        relevant = []
        for slot, claims in slots_map.items():
            slot_key = normalize_key(slot)
            slot_tokens = set(_tokens(slot))
            claim_tokens = set()
            for claim in claims:
                claim_tokens |= set(_tokens(f"{claim.get('statement') or ''} {claim.get('value') or ''}"))
            overlap = len((slot_tokens | claim_tokens) & q_tokens)
            if (slot_key and slot_key in qkey) or overlap:
                relevant.append((overlap + (2 if slot_key and slot_key in qkey else 0), slot))
        if not relevant:
            # 关系一跳或轻声只带最靠前的一两个槽位，不把整张卡倒出来
            ordered = sorted(
                slots_map,
                key=lambda slot: max((c.get("last_supported") or "") for c in slots_map[slot]),
                reverse=True,
            )
            ordered.sort(key=lambda slot: 0 if any(c.get("status") == "disputed" for c in slots_map[slot]) else 1)
            chosen = ordered[: (1 if hop else 3)]
        else:
            relevant.sort(key=lambda item: (-item[0], item[1]))
            chosen = [slot for _, slot in relevant[: (1 if hop else 3)]]
        for slot in chosen:
            snapshot = judge.judge_slot(slots_map[slot], values, concept_name=_primary_name(card), slot=slot)
            if record:
                previous = (card.get("judgments") or {}).get(slot) or {}
                if previous.get("signature") != snapshot.get("signature"):
                    judged_events.append(
                        {
                            "type": "judged",
                            "concept_id": card["concept_id"],
                            "slot": slot,
                            "snapshot": snapshot,
                            "reason": "按当前人格、信任与全部候选重算",
                        }
                    )
            results.append(
                {
                    "concept_id": card["concept_id"],
                    "concept": _primary_name(card),
                    "slot": slot,
                    "hop": hop,
                    "score": round(score, 3),
                    "status": snapshot["status"],
                    "primary": snapshot.get("primary"),
                    "alternatives": snapshot.get("alternatives") or [],
                    "evidence": (snapshot.get("primary") or {}).get("evidence") or [],
                    "open_question": snapshot.get("open_question") or "",
                    "reasons": snapshot.get("reasons") or [],
                    "snapshot": snapshot,
                }
            )
    if judged_events:
        append_events(judged_events, base_dir=base, round_no=round_no, actor="judge")
    return results


def _primary_name(card: dict) -> str:
    for lang in ("zh", "en"):
        items = (card.get("names") or {}).get(lang) or []
        if items:
            return str(items[0])
    aliases = card.get("aliases") or []
    if aliases:
        return str(aliases[0])
    return str(card.get("concept_id") or "")


def list_concepts(base_dir=None) -> list[dict]:
    base = _base(base_dir)
    cards = _ensure_cards(base)
    out = []
    for card in cards.values():
        if card.get("merged_into"):
            continue
        out.append(
            {
                "concept_id": card["concept_id"],
                "name": _primary_name(card),
                "names": copy.deepcopy(card.get("names") or {}),
                "aliases": list(card.get("aliases") or []),
                "slots": _slots_of(card),
                "related": list(card.get("related") or []),
                "claims": [copy.deepcopy(claim) for _, claim in sorted(card["claims"].items())],
                "judgments": copy.deepcopy(card.get("judgments") or {}),
                "updated_ts": card.get("updated_ts") or "",
            }
        )
    out.sort(key=lambda item: item["name"])
    return out


def read_events(base_dir=None) -> list[dict]:
    base = _base(base_dir)
    return _read_events(base)
