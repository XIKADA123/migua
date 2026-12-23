from __future__ import annotations

import json

from miluan.knowledge.claims import clamp, claim_support

# 数值判决：稳定人格四值与信任决定真假判断；三围与情绪不直接改判真假，只在累/散时先搁置
DEFAULT_VALUES = {
    "curiosity": 50,
    "caution": 50,
    "openness": 50,
    "stubbornness": 50,
    "trust": 50,
    "fatigue": 20,
    "focus": 60,
    "satiety": 60,
}

STATUS_SETTLED = "settled"
STATUS_LEANING = "leaning"
STATUS_DISPUTED = "disputed"
STATUS_UNVERIFIED = "unverified"
STATUS_DEFERRED = "deferred"

TERMINAL_STATUSES = ("superseded", "retracted")


def _int(value, default: int) -> int:
    try:
        return max(0, min(100, int(value)))
    except (TypeError, ValueError):
        return default


def values_from_state(state: dict | None) -> dict:
    state = state or {}
    personality = state.get("personality") or {}
    status = state.get("status") or {}
    trust = state.get("trust")
    if trust is None:
        trust = DEFAULT_VALUES["trust"]
    return {
        "curiosity": _int(personality.get("curiosity"), DEFAULT_VALUES["curiosity"]),
        "caution": _int(personality.get("caution"), DEFAULT_VALUES["caution"]),
        "openness": _int(personality.get("openness"), DEFAULT_VALUES["openness"]),
        "stubbornness": _int(personality.get("stubbornness"), DEFAULT_VALUES["stubbornness"]),
        "trust": _int(trust, DEFAULT_VALUES["trust"]),
        "fatigue": _int(status.get("fatigue"), DEFAULT_VALUES["fatigue"]),
        "focus": _int(status.get("focus"), DEFAULT_VALUES["focus"]),
        "satiety": _int(status.get("satiety"), DEFAULT_VALUES["satiety"]),
    }


def accept_threshold(values: dict) -> float:
    """采信门槛：审慎越高越难信，开放越高越容易信。"""
    caution = values.get("caution", 50)
    openness = values.get("openness", 50)
    return clamp(0.55 + 0.15 * (caution - 50) / 50 - 0.10 * (openness - 50) / 50, 0.25, 0.85)


def switch_cost(values: dict) -> float:
    """改口差：固执保护旧说，开放放宽换说门槛。"""
    stubbornness = values.get("stubbornness", 50)
    openness = values.get("openness", 50)
    return clamp(0.08 + 0.35 * (stubbornness - 50) / 50 - 0.22 * (openness - 50) / 50, -0.20, 0.60)


def leaning_margin(values: dict) -> float:
    return 0.12


def is_deferred(values: dict) -> bool:
    """累/散时先搁置未决的事；不影响已经定下的真假。"""
    return values.get("fatigue", 20) >= 70 or values.get("focus", 60) <= 30


def wants_question(values: dict) -> bool:
    """好奇决定要不要生成未决问题去求证。"""
    return values.get("curiosity", 50) >= 60


def _claim_view(claim: dict, values: dict) -> dict:
    support, evidenced = claim_support(claim, values.get("trust", 50))
    return {
        "claim_id": claim.get("claim_id"),
        "statement": claim.get("statement") or claim.get("value") or "",
        "value": claim.get("value") or "",
        "kind": claim.get("kind") or "fact",
        "scope": claim.get("scope") or "",
        "status": claim.get("status") or "unverified",
        "support": round(support, 3),
        "evidenced": evidenced,
        "evidence": json.loads(json.dumps(claim.get("evidence") or [], ensure_ascii=False)),
        "confidence": round(clamp(claim.get("confidence"), 0.0, 1.0), 3),
        "first_seen": claim.get("first_seen") or "",
        "last_supported": claim.get("last_supported") or "",
        "conflicts_with": list(claim.get("conflicts_with") or []),
    }


def judge_conflict(new_claim: dict, old_claim: dict, values: dict, *, bias: float = 0.0) -> dict:
    """两个同类不同值的命题撞上：用她的数值判是改口、并列存疑还是守旧。"""
    threshold = accept_threshold(values)
    cost = switch_cost(values)
    new_view = _claim_view(new_claim, values)
    old_view = _claim_view(old_claim, values)
    new_support, new_evidenced = new_view["support"], new_view["evidenced"]
    old_support, old_evidenced = old_view["support"], old_view["evidenced"]
    reasons = [
        f"采信门槛 {threshold:.2f}（审慎 {values.get('caution', 50)}，开放 {values.get('openness', 50)}）",
        f"改口差 {cost:.2f}（固执 {values.get('stubbornness', 50)}，开放 {values.get('openness', 50)}）",
        f"新说支撑 {new_support:.2f}（{'有据' if new_evidenced else '无据'}） vs 旧说支撑 {old_support:.2f}（{'有据' if old_evidenced else '无据'}）",
        f"信任 {values.get('trust', 50)} 只加权养育人来源",
    ]
    if not new_evidenced:
        return {
            "decision": "hold_new",
            "reason": "新说没有可核验的证据，只留作传闻/推测，不能压过旧说",
            "reasons": reasons,
            "threshold": round(threshold, 3),
            "switch_cost": round(cost, 3),
            "new_support": new_support,
            "old_support": old_support,
        }
    if new_support < threshold:
        return {
            "decision": "hold_new",
            "reason": "新说支撑未过采信门槛，先记为未定",
            "reasons": reasons,
            "threshold": round(threshold, 3),
            "switch_cost": round(cost, 3),
            "new_support": new_support,
            "old_support": old_support,
        }
    if not old_evidenced:
        return {
            "decision": "supersede",
            "reason": "旧说无据，新说有据且过了门槛",
            "reasons": reasons,
            "threshold": round(threshold, 3),
            "switch_cost": round(cost, 3),
            "new_support": new_support,
            "old_support": old_support,
        }
    # 新说法刚到她手里，带一点新鲜度；bias 由养育人更正语境（接受/顶回去）传入
    margin = (new_support + 0.10 + float(bias or 0.0)) - old_support
    if margin >= cost:
        return {
            "decision": "supersede",
            "reason": f"新说优势 {margin:+.2f} 够过改口差 {cost:.2f}，改口",
            "reasons": reasons + [f"优势 {margin:+.2f}"],
            "threshold": round(threshold, 3),
            "switch_cost": round(cost, 3),
            "margin": round(margin, 3),
            "new_support": new_support,
            "old_support": old_support,
        }
    if new_support >= threshold * 0.85 and margin >= -0.12:
        return {
            "decision": "dispute",
            "reason": f"新说够可信但优势 {margin:+.2f} 过不了改口差 {cost:.2f}，两说并列存疑",
            "reasons": reasons + [f"优势 {margin:+.2f}"],
            "threshold": round(threshold, 3),
            "switch_cost": round(cost, 3),
            "margin": round(margin, 3),
            "new_support": new_support,
            "old_support": old_support,
        }
    return {
        "decision": "keep_old",
        "reason": f"新说优势 {margin:+.2f} 差得远，先守旧说",
        "reasons": reasons + [f"优势 {margin:+.2f}"],
        "threshold": round(threshold, 3),
        "switch_cost": round(cost, 3),
        "margin": round(margin, 3),
        "new_support": new_support,
        "old_support": old_support,
    }


def _open_question(concept_name: str, slot: str, status: str, primary: dict | None, alternatives: list[dict], values: dict) -> str:
    if not wants_question(values):
        return ""
    name = concept_name or "这件事"
    label = slot or "说法"
    if status in (STATUS_DISPUTED, STATUS_LEANING) and primary and alternatives:
        alt = alternatives[0]
        return f"{name}的{label}，到底是「{primary['statement']}」还是「{alt['statement']}」？"
    if status in (STATUS_UNVERIFIED, STATUS_DEFERRED) and primary:
        return f"{name}的{label}，「{primary['statement']}」是真的吗？"
    return ""


def judge_slot(claims: list[dict], values: dict | None = None, *, concept_name: str = "", slot: str = "") -> dict:
    """按当前数值与全部候选现算一个槽位的判断快照；不改账本，只返回派生视图。"""
    values = dict(DEFAULT_VALUES, **(values or {}))
    threshold = accept_threshold(values)
    cost = switch_cost(values)
    margin_threshold = leaning_margin(values)
    current = [
        claim
        for claim in claims or []
        if claim.get("status") not in TERMINAL_STATUSES and not claim.get("merged_into")
    ]
    views = [_claim_view(claim, values) for claim in current]
    views.sort(key=lambda item: (-item["support"], -int(bool(item["evidenced"])), item["claim_id"] or ""))
    active = [item for item in views if item["status"] == "active"]
    disputed = [item for item in views if item["status"] == "disputed"]
    unverified = [item for item in views if item["status"] == "unverified"]

    status = STATUS_UNVERIFIED
    primary = None
    alternatives: list[dict] = []
    pending_status = ""

    if disputed:
        pool = disputed + active
        pool.sort(key=lambda item: (-item["support"], item["claim_id"] or ""))
        primary = pool[0]
        if len(pool) >= 2 and (pool[0]["support"] - pool[1]["support"]) >= margin_threshold:
            status = STATUS_LEANING
            alternatives = [pool[1]]
        else:
            status = STATUS_DISPUTED
            alternatives = pool[1:4]
    elif active:
        pool = sorted(active, key=lambda item: (-item["support"], item["claim_id"] or ""))
        primary = pool[0]
        challengers = [
            item
            for item in unverified
            if item["evidenced"]
            and item["support"] >= threshold * 0.8
            and (primary["support"] - item["support"]) <= margin_threshold
        ]
        if len(pool) > 1:
            alternatives = pool[1:3] + challengers[:1]
            status = STATUS_LEANING
        elif challengers:
            alternatives = challengers[:2]
            status = STATUS_LEANING
        else:
            status = STATUS_SETTLED
    else:
        credible = [item for item in unverified if item["evidenced"]]
        if credible:
            primary = credible[0]
            alternatives = credible[1:3]
        elif unverified:
            primary = unverified[0]
        status = STATUS_UNVERIFIED

    reasons = [
        f"采信门槛 {threshold:.2f}（审慎 {values.get('caution', 50)}，开放 {values.get('openness', 50)}）",
        f"改口差 {cost:.2f}（固执 {values.get('stubbornness', 50)}，开放 {values.get('openness', 50)}）",
        f"信任 {values.get('trust', 50)} 只加权养育人来源",
    ]
    if primary:
        reasons.append(
            f"主候选支撑 {primary['support']:.2f}（{'有据' if primary['evidenced'] else '无据'}）"
        )
    if alternatives:
        reasons.append(
            "异说支撑 " + "、".join(f"{item['support']:.2f}" for item in alternatives)
        )
    if is_deferred(values):
        reasons.append(
            f"此刻疲惫 {values.get('fatigue', 0)}、专注 {values.get('focus', 0)}：未决的先搁置，不改真假"
        )

    pending_status = status
    if status != STATUS_SETTLED and is_deferred(values):
        status = STATUS_DEFERRED
    open_question = _open_question(concept_name, slot, pending_status, primary, alternatives, values)

    snapshot = {
        "status": status,
        "pending_status": pending_status if status == STATUS_DEFERRED else "",
        "primary": primary,
        "alternatives": alternatives,
        "candidates": views,
        "values": values,
        "threshold": round(threshold, 3),
        "switch_cost": round(cost, 3),
        "leaning_margin": round(margin_threshold, 3),
        "deferred": is_deferred(values),
        "open_question": open_question,
        "reasons": reasons,
    }
    snapshot["signature"] = snapshot_signature(snapshot)
    return snapshot


def snapshot_signature(snapshot: dict) -> str:
    primary = snapshot.get("primary") or {}
    alternatives = snapshot.get("alternatives") or []
    values = snapshot.get("values") or {}
    payload = {
        "status": snapshot.get("status"),
        "pending": snapshot.get("pending_status"),
        "primary": [primary.get("claim_id"), primary.get("value")],
        "alternatives": [[item.get("claim_id"), item.get("value")] for item in alternatives],
        "values": [
            values.get("curiosity"),
            values.get("caution"),
            values.get("openness"),
            values.get("stubbornness"),
            values.get("trust"),
            values.get("fatigue"),
            values.get("focus"),
        ],
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)
