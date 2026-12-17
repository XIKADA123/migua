from __future__ import annotations

import html
import logging
import re
import tempfile
import urllib.request
from pathlib import Path

from miluan.core import atomic
from miluan.core import paths

USER_AGENT = "MiluanBot/0.1 (+graduation project)"
MAX_HTML_BYTES = 2 * 1024 * 1024
MIN_BODY_CHARS = 200
# 正文按块落 runtime/corpus/<task_id>/，账本只记读到第几块；单篇最多切这么多块，防巨型页面永远读不完
MAX_CHUNKS = 80

log = logging.getLogger("page")

_DROP_RE = re.compile(r"(?is)<(script|style|noscript|iframe|svg|head|nav|footer|aside|form|button|select)[^>]*>.*?</\1>")
_BLOCK_RE = re.compile(r"(?i)</?(p|div|br|li|h[1-6]|tr|section|article|header|footer|blockquote|pre|code)[^>]*>")
_COMMENT_RE = re.compile(r"(?s)<!--.*?-->")
_TAG_RE = re.compile(r"(?s)<[^>]+>")
_SPACE_RE = re.compile(r"[ \t\u3000]+")
_ARTICLE_RE = re.compile(r"(?is)<article[^>]*>(.*?)</article>")
_MAIN_RE = re.compile(r"(?is)<main[^>]*>(.*?)</main>")
_BODY_RE = re.compile(r"(?is)<body[^>]*>(.*?)</body>")
_META_CHARSET_RE = re.compile(rb'<meta[^>]+charset=["\']?([\w-]+)', re.I)
_NAV_LINES = {
    "首页", "登录", "注册", "关注", "收藏", "分享", "举报", "评论", "广告",
    "推荐", "相关推荐", "返回顶部", "上一页", "下一页", "查看更多", "阅读更多",
    "主作者", "联合作者", "新手上路", "作者", "编辑", "责编", "来源", "版权",
    "转载", "Matrix精选", "微信扫码分享", "以图片分享", "分享到微博",
    "点击下方按钮可复制链接", "阅读详情", "扫码关注", "微信扫一扫",
}
_MINUTE_RE = re.compile(r"^\d+\s*分钟(阅读)?$")
_DATE_RE = re.compile(r"^\d{4}年\d{1,2}月\d{1,2}日$")
_AUTHOR_LABELS = {"主作者", "联合作者", "作者", "编辑", "责编"}
_PROMO_RE = re.compile(r"(Matrix 首页推荐|Matrix 是少数派的写作社区|文章代表作者个人观点|AI 创作声明)")


def fetch_html(url: str, timeout: int) -> str:
    # 不要压缩：少一次解压分支，也避免半截 gzip 被当正文
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        content_type = response.headers.get_content_type() or ""
        raw = response.read(MAX_HTML_BYTES)
        charset = response.headers.get_content_charset() or ""
    if content_type and not (content_type.startswith("text/") or "html" in content_type or "xml" in content_type):
        raise ValueError(f"不是网页：{content_type}")
    if not charset:
        match = _META_CHARSET_RE.search(raw[:4096])
        if match:
            charset = match.group(1).decode("ascii", "ignore")
    for encoding in (charset, "utf-8", "gbk", "latin-1"):
        if not encoding:
            continue
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", "replace")


def _pick_main(raw: str) -> str:
    for pattern in (_ARTICLE_RE, _MAIN_RE):
        best = ""
        for match in pattern.finditer(raw):
            block = match.group(1)
            if len(_TAG_RE.sub(" ", block)) > len(_TAG_RE.sub(" ", best)):
                best = block
        if len(_TAG_RE.sub(" ", best)) >= 600:
            return best
    body = _BODY_RE.search(raw)
    return body.group(1) if body else raw


def _keep_line(line: str) -> bool:
    if len(line) < 2:
        return False
    if len(line) <= 12 and line in _NAV_LINES:
        return False
    if _MINUTE_RE.match(line) or _DATE_RE.match(line):
        return False
    if len(line) < 80 and sum(line.count(char) for char in "|/›»") >= 3:
        return False
    return True


def extract_text(raw_html: str) -> str:
    text = _pick_main(raw_html or "")
    text = _COMMENT_RE.sub(" ", text)
    text = _DROP_RE.sub(" ", text)
    text = _BLOCK_RE.sub("\n", text)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = []
    # 作者标签后面跟着的短行是署名/头衔，不是正文（窗口 5 行、≤20 字）
    author_window = 0
    for line in text.splitlines():
        line = _SPACE_RE.sub(" ", line).strip()
        if line in _AUTHOR_LABELS:
            author_window = 5
            continue
        if author_window:
            author_window -= 1
            if len(line) <= 20:
                continue
        if not _keep_line(line) or _PROMO_RE.search(line):
            continue
        if lines and lines[-1] == line:
            continue
        lines.append(line)
    return "\n".join(lines)


def chunk_text(text: str, size: int) -> list[str]:
    size = max(200, int(size))
    chunks: list[str] = []
    current: list[str] = []
    length = 0

    def flush() -> None:
        nonlocal current, length
        if current:
            chunks.append("\n".join(current))
            current = []
            length = 0

    for paragraph in (text or "").splitlines():
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        while len(paragraph) > size:
            flush()
            chunks.append(paragraph[:size])
            paragraph = paragraph[size:]
        if length + len(paragraph) + 1 > size:
            flush()
        current.append(paragraph)
        length += len(paragraph) + 1
        if len(chunks) >= MAX_CHUNKS:
            break
    flush()
    return chunks[:MAX_CHUNKS]


def _write_chunk(path: Path, text: str) -> None:
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=".chunk-", suffix=".tmp")
    try:
        with open(fd, "w", encoding="utf-8") as f:
            f.write(text)
        atomic.replace(tmp_path, path)
    finally:
        if Path(tmp_path).exists():
            Path(tmp_path).unlink()


def prepare(task: dict, timeout: int, chunk_chars: int, dry_run: bool = False) -> dict:
    task_id = str(task.get("id") or "").strip()
    link = str(task.get("link") or "").strip()
    if not task_id or not link:
        return {"ok": False, "error": "任务缺 id 或链接"}
    if dry_run:
        return {"ok": False, "dry_run": True, "error": "dry-run 不取正文"}

    try:
        raw_html = fetch_html(link, timeout)
    except Exception as exc:
        log.warning("取正文失败 %s：%s", link, exc)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    text = extract_text(raw_html)
    if len(text) < MIN_BODY_CHARS:
        return {"ok": False, "error": f"正文太短（{len(text)} 字）"}

    chunks = chunk_text(text, chunk_chars)
    if not chunks:
        return {"ok": False, "error": "切块为空"}

    corpus_dir = paths.CORPUS_DIR / task_id
    corpus_dir.mkdir(parents=True, exist_ok=True)
    for index, chunk in enumerate(chunks, start=1):
        _write_chunk(corpus_dir / f"{index:04d}.txt", chunk)
    log.info("任务 %s 正文切块：%d 块，共 %d 字", task_id, len(chunks), len(text))
    return {"ok": True, "corpus_dir": str(corpus_dir), "chunk_total": len(chunks)}


def read_chunk(task: dict, index: int) -> str:
    corpus_dir = str(task.get("corpus_dir") or "")
    if not corpus_dir:
        return ""
    path = Path(corpus_dir) / f"{int(index):04d}.txt"
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def read_all(task: dict, limit: int = 6000) -> str:
    total = int(task.get("chunk_total") or 0)
    parts = []
    length = 0
    for index in range(1, total + 1):
        text = read_chunk(task, index)
        if not text:
            continue
        parts.append(text)
        length += len(text)
        if length >= limit:
            break
    return "\n".join(parts)[:limit]
