from __future__ import annotations

from miluan.core import stats_rules

# 满状态、无人格倾斜时一轮的基准量；实际值由三围和人格一起缩放
BASE_READ_CHUNKS = 2
BASE_EXTRACT_ITEMS = 6
BASE_COMPILE_PAGES = 3
BASE_FORAGE_ITEMS = 20

STATUS_KEYS = ("satiety", "fatigue", "focus")
PERSONALITY_KEYS = ("curiosity", "caution", "openness", "stubbornness")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _ratio(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return _clamp(number, 0.0, 100.0) / 100.0


def _round(value: float) -> int:
    return int(value + 0.5) if value >= 0 else -int(-value + 0.5)


def _critical_reasons(status: dict) -> list[str]:
    reasons = []
    if _ratio(status.get("satiety")) <= 0:
        reasons.append("饿透")
    if _ratio(status.get("fatigue")) >= 1:
        reasons.append("力竭")
    if _ratio(status.get("focus")) <= 0:
        reasons.append("涣散")
    return reasons


def evaluate(state: dict, chunk_chars: int = 1500) -> dict:
    status = state.get("status") or {}
    personality = state.get("personality") or {}

    sat = _ratio(status.get("satiety"))
    fat = _ratio(status.get("fatigue"))
    foc = _ratio(status.get("focus"))
    energy = 1.0 - fat

    cur = _ratio(personality.get("curiosity"))
    cau = _ratio(personality.get("caution"))
    opn = _ratio(personality.get("openness"))
    stub = _ratio(personality.get("stubbornness"))

    # 疲惫门控：70 起只剩吃和睡，85 起只睡；饿了又没存粮时，累也算例外，不然只能干等饿死
    gate = stats_rules.fatigue_gate(state)
    pantry = stats_rules.pantry_of(state)
    hungry = int(status.get("satiety") or 0) < stats_rules.PANTRY_EAT_THRESHOLD and pantry <= 0

    reasons = _critical_reasons(status)
    if gate == "deep":
        reasons.append("困到睁不开眼")
    elif gate == "rest":
        reasons.append("累得只剩吃的力气")
    critical = bool(reasons)

    # 可行集主公式：body = 0.45·focus + 0.35·(1-fatigue) + 0.20·satiety，临界（饿透/力竭/涣散）直接归零
    body = 0.0 if critical else 0.45 * foc + 0.35 * energy + 0.20 * sat

    # 人格只倾斜幅度不动临界：appetite=0.75+0.5·curiosity、persistence=0.9+0.2·stubbornness、trip=1.15-0.3·caution、page_tilt=0.8+0.4·openness
    appetite = 0.75 + 0.5 * cur
    persistence = 0.9 + 0.2 * stub
    trip = 1.15 - 0.3 * cau
    page_tilt = 0.8 + 0.4 * opn

    # 读正文先算块数再折字数，否则会出现“能读 600 字却一块都读不了”
    chunk = max(1, int(chunk_chars))
    read_chunks = max(0, _round(BASE_READ_CHUNKS * body * appetite * persistence))
    read_chars = read_chunks * chunk
    extract_items = _round(BASE_EXTRACT_ITEMS * (0.5 * foc + 0.5 * energy) * appetite)
    compile_pages = _round(BASE_COMPILE_PAGES * (0.6 * foc + 0.4 * energy) * page_tilt)
    forage_items = _round(BASE_FORAGE_ITEMS * energy * trip)

    if critical:
        read_chars = 0
        read_chunks = 0
        extract_items = 0
        compile_pages = 0
    if ("力竭" in reasons or gate != "ok") and not hungry:
        forage_items = 0
    if hungry:
        # 饿了、粮仓又空：准她出门抓三条，抓到先吃，吃完再睡
        forage_items = max(forage_items, 3)

    limits = {
        "read_chars": max(0, read_chars),
        "read_chunks": max(0, read_chunks),
        "extract_items": max(0, extract_items),
        "compile_pages": max(0, compile_pages),
        "forage_items": max(0, forage_items),
        "can_read": read_chunks > 0,
        "can_compile": compile_pages > 0,
        "can_forage": forage_items > 0,
        "can_rest": True,
    }

    costs = {
        "read_chunk": stats_rules.unit_deltas("read"),
        "compile_page": stats_rules.unit_deltas("compile"),
        "forage_item": stats_rules.unit_deltas("forage"),
    }

    if critical:
        options = ["歇着"]
        if limits["forage_items"] > 0:
            options.insert(0, "找吃的")
        summary = (
            f"她现在{'、'.join(reasons)}，这一轮只做得了{'和'.join(options)}："
            f"读不动，也编不了。粮仓 {pantry}/{stats_rules.PANTRY_CAP}。"
        )
    else:
        summary = (
            f"饱腹{_round(sat * 100)}/疲惫{_round(fat * 100)}/专注{_round(foc * 100)}，"
            f"粮仓 {pantry}/{stats_rules.PANTRY_CAP}："
            f"读得动约{limits['read_chars']}字（{limits['read_chunks']}块），"
            f"能提炼{limits['extract_items']}条，能成{limits['compile_pages']}页，"
            f"出门最多翻{limits['forage_items']}条。"
        )

    return {
        "status": {key: _round(_ratio(status.get(key)) * 100) for key in STATUS_KEYS},
        "personality": {key: _round(_ratio(personality.get(key)) * 100) for key in PERSONALITY_KEYS},
        "pantry": pantry,
        "gate": gate,
        "critical": {"active": critical, "reasons": reasons},
        "limits": limits,
        "costs": costs,
        "summary": summary,
    }
