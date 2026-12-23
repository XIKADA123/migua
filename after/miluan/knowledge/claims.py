from __future__ import annotations

import hashlib
import re
import unicodedata

# 概念键、命题取值与证据的规范化：不切片、不向量，只把同一件事的不同说法归到同一个键上
KINDS = ("fact", "opinion", "preference", "plan", "speculation")
KIND_ALIASES = {
    "事实": "fact",
    "陈述": "fact",
    "观点": "opinion",
    "看法": "opinion",
    "偏好": "preference",
    "喜好": "preference",
    "计划": "plan",
    "安排": "plan",
    "推测": "speculation",
    "传闻": "speculation",
    "rumor": "speculation",
    "speculation": "speculation",
}
SOURCE_TYPES = ("article", "keeper", "speculation", "rumor", "system")

_SPACE_RE = re.compile(r"\s+")
_KEY_DROP_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")
_SLOT_DROP_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff_]+")


def normalize_text(value) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    return _SPACE_RE.sub(" ", text).strip()


def normalize_quote(value) -> str:
    # 证据核验：只抹平空白和全半角差异，不替模型改写原文
    return normalize_text(value)


def normalize_key(value) -> str:
    # 概念与别名归一：大小写、空白、标点都不算区别
    return _KEY_DROP_RE.sub("", normalize_text(value).lower())


def normalize_slot(value) -> str:
    text = normalize_text(value).lower()
    text = _SLOT_DROP_RE.sub("_", text).strip("_")
    return text[:60] or "general"


def normalize_kind(value) -> str:
    text = normalize_text(value).lower()
    if text in KINDS:
        return text
    return KIND_ALIASES.get(text, "fact")


def normalize_value(value) -> str:
    return normalize_key(value)


def concept_id_for(name: str) -> str:
    key = normalize_key(name) or "untitled"
    return "c_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


def claim_id_for(concept_id: str, slot: str, value: str, kind: str, salt: str = "") -> str:
    raw = "|".join([concept_id, slot, kind, normalize_value(value), salt])
    return "cl_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def detect_lang(name: str) -> str:
    return "zh" if re.search(r"[\u4e00-\u9fff]", str(name or "")) else "en"


def verify_quote(quote: str, source_text: str) -> bool:
    """证据摘录必须能在来源原文里逐字核到；太短的摘录不算证据。"""
    needle = normalize_quote(quote)
    if len(needle) < 4:
        return False
    haystack = normalize_quote(source_text)
    if not haystack:
        return False
    return needle in haystack


def source_weight(source_type: str, trust: int) -> float:
    """来源权重：养育人来源按信任加权；无据传闻与推测没有分量，不能压过有据命题。"""
    try:
        trust_value = max(0, min(100, int(trust)))
    except (TypeError, ValueError):
        trust_value = 50
    kind = str(source_type or "article").strip().lower()
    if kind == "keeper":
        return 0.5 + 0.5 * trust_value / 100.0
    if kind in ("speculation", "rumor"):
        return 0.0
    if kind == "system":
        return 0.5
    return 1.0


def clamp(value, low: float = 0.0, high: float = 1.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return low
    return max(low, min(high, number))


def evidence_quality(evidence: list[dict], trust: int = 50) -> tuple[float, bool]:
    """返回（证据支撑度, 是否有有效证据）。只有核验过的摘录才算数。"""
    scores = []
    for item in evidence or []:
        if not isinstance(item, dict) or not item.get("verified", True):
            continue
        quote = normalize_quote(item.get("quote"))
        if len(quote) < 4:
            continue
        weight = source_weight(item.get("source_type") or "article", trust)
        if weight <= 0:
            continue
        scores.append(clamp(item.get("confidence"), 0.0, 1.0) * weight)
    if not scores:
        return 0.0, False
    return max(scores), True


def claim_support(claim: dict, trust: int = 50) -> tuple[float, bool]:
    """命题支撑度：多条证据取最高与均值，加固与多证据给少量加成；无证据为 0。"""
    evidence = list(claim.get("evidence") or [])
    best, evidenced = evidence_quality(evidence, trust)
    if not evidenced:
        return 0.0, False
    valid_scores = []
    for item in evidence:
        if not isinstance(item, dict) or not item.get("verified", True):
            continue
        weight = source_weight(item.get("source_type") or "article", trust)
        if weight <= 0:
            continue
        valid_scores.append(clamp(item.get("confidence"), 0.0, 1.0) * weight)
    average = sum(valid_scores) / max(1, len(valid_scores))
    reinforce = int(claim.get("reinforce_count") or 0)
    support = 0.6 * best + 0.4 * average
    support += 0.04 * min(2, reinforce)
    support += 0.03 * min(3, max(0, len(valid_scores) - 1))
    return clamp(support), True
