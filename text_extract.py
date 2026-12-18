"""Plain-text extraction and query-focused excerpting for ima documents.

All extractors are dependency-light and lazy-imported inside the function so
that a missing optional library only affects its own file type instead of
breaking plugin loading.
"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from typing import Iterable

logger = logging.getLogger("langbot_plugin.ima_knowledge")

_MAX_TEXT_CHARS = 1_500_000
_MAX_PDF_PAGES = 800

_MEDIA_TYPE_LABELS: dict[int, str] = {
    1: "pdf",
    2: "webpage",
    3: "word",
    4: "ppt",
    5: "excel",
    6: "wechat_article",
    7: "markdown",
    9: "image",
    11: "note",
    12: "ai_chat",
    13: "txt",
    14: "xmind",
    15: "audio",
    16: "video",
    20: "html",
    21: "epub",
    99: "folder",
}

_EXT_TO_MEDIA_TYPE: dict[str, int] = {
    "pdf": 1,
    "docx": 3,
    "doc": 3,
    "pptx": 4,
    "ppt": 4,
    "xlsx": 5,
    "xls": 5,
    "csv": 5,
    "md": 7,
    "markdown": 7,
    "txt": 13,
    "text": 13,
    "html": 20,
    "htm": 20,
    "epub": 21,
}


def media_type_label(media_type: int) -> str:
    return _MEDIA_TYPE_LABELS.get(int(media_type), "")


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
def extract_text(media_type: int, data: bytes, filename: str = "") -> str:
    """Extract plain text from a downloaded document.

    ``media_type`` uses ima's MediaType enum (1 PDF, 3 Word, 4 PPT, 5 Excel,
    7 Markdown, 11 note, 13 TXT, 20 HTML, 21 EPUB, ...). When it is unknown or
    unhelpful the extension of ``filename`` is used as a fallback.
    """
    if not data:
        return ""
    effective = int(media_type or 0)
    if effective not in _MEDIA_TYPE_LABELS:
        ext = filename.rsplit(".", 1)[-1].strip().lower() if "." in filename else ""
        effective = _EXT_TO_MEDIA_TYPE.get(ext, effective)

    try:
        if effective == 1:
            text = _extract_pdf(data)
        elif effective == 3:
            text = _extract_docx(data)
        elif effective == 4:
            text = _extract_pptx(data)
        elif effective == 5:
            text = _extract_xlsx(data)
        elif effective in (2, 6, 20):
            text = _extract_html(data)
        elif effective == 7:
            text = _decode_text(data)
        elif effective == 13:
            text = _decode_text(data)
        elif effective == 21:
            text = _extract_epub(data)
        else:
            text = ""
    except Exception as exc:  # noqa: BLE001 - a bad file must not crash the tool
        logger.warning("ima document extraction failed (type=%s, %s): %s", effective, filename, exc)
        return ""

    return _tidy(text)[: _MAX_TEXT_CHARS]


# ---------------------------------------------------------------------------
# Extractors
# ---------------------------------------------------------------------------
# PDF tables of contents use dot leaders: "4.1.1 Level 2 LAN .......... 28".
# They waste a lot of characters and fool keyword scoring, so they are
# compacted to "(p.28)" (and the "(p.N)" marker is later used to recognise
# TOC lines).  Lines whose dots have no page number simply lose the dots.
_TOC_DOTS_PAGE_RE = re.compile(r"[ \t]*\.{4,}[ \t]*(\d+)[ \t]*$", re.MULTILINE)
_TOC_DOTS_ONLY_RE = re.compile(r"[ \t]*\.{6,}[ \t]*$", re.MULTILINE)


def _compact_toc_leaders(text: str) -> str:
    text = _TOC_DOTS_PAGE_RE.sub(r" (p.\1)", text)
    return _TOC_DOTS_ONLY_RE.sub("", text)


def _tidy(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = _compact_toc_leaders(text)
    return text.strip()


def _decode_text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for encoding in ("utf-8-sig", "gb18030", "big5", "latin-1"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def _extract_pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    try:
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass

    parts: list[str] = []
    total = 0
    for page_no, page in enumerate(reader.pages, 1):
        if page_no > _MAX_PDF_PAGES or total > _MAX_TEXT_CHARS:
            break
        try:
            page_text = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - single broken page must not kill the parse
            continue
        page_text = page_text.strip()
        if page_text:
            parts.append(page_text)
            total += len(page_text)
    return "\n\n".join(parts)


def _extract_docx(data: bytes) -> str:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(io.BytesIO(data))
    body = document.element.body
    out: list[str] = []
    total = 0
    for child in body.iterchildren():
        tag = child.tag
        if tag.endswith("}p"):
            text = Paragraph(child, document).text.strip()
            if text:
                out.append(text)
                total += len(text)
        elif tag.endswith("}tbl"):
            table = Table(child, document)
            for row in table.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                if any(cells):
                    line = "\t".join(cells)
                    out.append(line)
                    total += len(line)
        if total > _MAX_TEXT_CHARS:
            break
    return "\n".join(out)


def _extract_pptx(data: bytes) -> str:
    import xml.etree.ElementTree as ET

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        slides = [n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)]
        slides.sort(key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))  # type: ignore[union-attr]
        parts: list[str] = []
        total = 0
        for index, name in enumerate(slides, 1):
            try:
                root = ET.fromstring(archive.read(name))
            except Exception:  # noqa: BLE001
                continue
            texts = [
                (el.text or "").strip()
                for el in root.iter()
                if el.tag.endswith("}t") and (el.text or "").strip()
            ]
            if texts:
                chunk = f"[Slide {index}]\n" + " ".join(texts)
                parts.append(chunk)
                total += len(chunk)
            if total > _MAX_TEXT_CHARS:
                break
    return "\n\n".join(parts)


def _extract_xlsx(data: bytes) -> str:
    import xml.etree.ElementTree as ET

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set(archive.namelist())

        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            try:
                root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
                for si in root.iter():
                    if si.tag.endswith("}si"):
                        shared_strings.append(
                            "".join((t.text or "") for t in si.iter() if t.tag.endswith("}t"))
                        )
            except Exception:  # noqa: BLE001
                shared_strings = []

        sheets: list[tuple[str, str]] = []
        try:
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
            rid_to_target: dict[str, str] = {}
            for rel in rels:
                if rel.tag.endswith("}Relationship"):
                    rid_to_target[rel.get("Id", "")] = rel.get("Target", "")
            for sheet in workbook.iter():
                if not sheet.tag.endswith("}sheet"):
                    continue
                rid = ""
                for key, value in sheet.attrib.items():
                    if key.endswith("}id") or key == "r:id":
                        rid = value
                        break
                target = rid_to_target.get(rid, "")
                if not target:
                    continue
                target = target.strip("/")
                if not target.startswith("xl/"):
                    target = "xl/" + target
                sheets.append((sheet.get("name") or target.rsplit("/", 1)[-1], target))
        except Exception:  # noqa: BLE001
            sheets = []

        if not sheets:
            names_sorted = sorted(n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
            sheets = [(n.rsplit("/", 1)[-1], n) for n in names_sorted]

        parts: list[str] = []
        total = 0
        for sheet_name, target in sheets:
            if target not in names:
                continue
            try:
                root = ET.fromstring(archive.read(target))
            except Exception:  # noqa: BLE001
                continue
            rows_out: list[str] = []
            for row in root.iter():
                if not row.tag.endswith("}row"):
                    continue
                cells: list[str] = []
                for cell in row:
                    if not cell.tag.endswith("}c"):
                        continue
                    cell_type = cell.get("t")
                    raw = ""
                    for child in cell:
                        if child.tag.endswith("}v"):
                            raw = child.text or ""
                            break
                    if cell_type == "s":
                        try:
                            value = shared_strings[int(raw)]
                        except (ValueError, IndexError):
                            value = raw
                    elif cell_type == "inlineStr":
                        value = "".join((el.text or "") for el in cell.iter() if el.tag.endswith("}t"))
                    elif cell_type == "b":
                        value = "TRUE" if raw == "1" else "FALSE"
                    else:
                        value = raw
                    cells.append(str(value).replace("\n", " ").strip())
                if any(cells):
                    rows_out.append("\t".join(cells))
            if rows_out:
                chunk = f"[Sheet: {sheet_name}]\n" + "\n".join(rows_out)
                parts.append(chunk)
                total += len(chunk)
            if total > _MAX_TEXT_CHARS:
                break
    return "\n\n".join(parts)


def _extract_html(data: bytes) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(data, "html.parser")
    for tag in soup(["script", "style", "noscript", "template", "svg", "canvas", "iframe"]):
        tag.decompose()
    text = soup.get_text("\n")
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _extract_epub(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = sorted(
            n for n in archive.namelist() if n.lower().endswith((".xhtml", ".html", ".htm"))
        )
        parts: list[str] = []
        total = 0
        for name in names:
            try:
                text = _extract_html(archive.read(name))
            except Exception:  # noqa: BLE001
                continue
            if text:
                parts.append(text)
                total += len(text)
            if total > _MAX_TEXT_CHARS:
                break
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Query-focused excerpting
# ---------------------------------------------------------------------------
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")

_STOP_TERMS = frozenset(
    {
        "怎么", "如何", "什么", "为什么", "哪些", "哪个", "可以", "是否", "以及", "这个", "那个",
        "进行", "需要", "使用", "我们", "你们", "他们", "请问", "帮我", "一下", "告诉", "知道",
        "或者", "还是", "关于", "的", "了", "和", "与", "及", "或", "在", "是", "有",
        "the", "and", "for", "with", "how", "what", "is", "are", "was", "were", "to", "of",
        "in", "on", "or", "an", "a", "it", "its", "be", "been", "being", "can", "could",
        "do", "does", "did", "done", "this", "that", "these", "those", "you", "your", "we",
        "our", "me", "my", "from", "by", "at", "as", "not", "no", "if", "then", "than",
        "into", "about", "which", "who", "when", "where", "why", "all", "any", "each",
        "some", "more", "most", "other", "such", "so", "will", "would", "should", "may",
        "might", "must", "have", "has", "had", "there", "their", "them", "they", "also",
    }
)

_WINDOW_BEFORE = 240
_WINDOW_AFTER = 320
_SEGMENT_MAX = 900
_SEGMENT_OVERLAP = 120
_MAX_HITS_PER_TERM = 400
_MAX_HITS_TOTAL = 8000

# Lines turned into "(p.N)" by _compact_toc_leaders are table-of-contents entries.
_TOC_LINE_RE = re.compile(r"\(p\.\d+\)\s*$")
_TOC_CHAR_RATIO = 0.35  # a segment that is >=35% TOC lines is just a TOC dump
_TOC_PENALTY = 0.2  # ... and must not crowd out real content
_PHRASE_BOOST = 0.3  # multiplier bonus per matched query bigram, capped below
_PHRASE_BOOST_MAX = 1.8
_MERGE_GAP = 60  # merge selected ranges separated by at most this many chars


def _query_terms(query: str) -> list[str]:
    """Split a query into weighted search terms (words + CJK n-grams)."""
    terms: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        if term and term not in seen:
            seen.add(term)
            terms.append(term)

    for match in _TOKEN_RE.finditer(query.lower()):
        token = match.group(0)
        if _CJK_RE.match(token):
            if len(token) < 2 or token in _STOP_TERMS:
                continue
            add(token)
            if len(token) > 4:
                for i in range(len(token) - 1):
                    gram = token[i : i + 2]
                    if gram not in _STOP_TERMS:
                        add(gram)
        else:
            if len(token) >= 2 and token not in _STOP_TERMS:
                add(token)
    return terms


def _query_phrases(query: str) -> list[str]:
    """Adjacent word pairs of the query, used for proximity/phrase boosting."""
    tokens = [
        match.group(0)
        for match in _TOKEN_RE.finditer(query.lower())
        if len(match.group(0)) >= 2 and not _CJK_RE.match(match.group(0)) and match.group(0) not in _STOP_TERMS
    ]
    phrases: list[str] = []
    for first, second in zip(tokens, tokens[1:]):
        phrase = f"{first} {second}"
        if phrase not in phrases:
            phrases.append(phrase)
    return phrases


def toc_line_count(text: str) -> int:
    """Number of table-of-contents lines (compacted ``(p.N)`` entries) in ``text``."""
    return sum(1 for line in (text or "").split("\n") if _TOC_LINE_RE.search(line))


def _toc_share(piece: str) -> float:
    """Fraction of characters in ``piece`` that belong to TOC lines."""
    lines = [line for line in piece.split("\n") if line.strip()]
    if not lines:
        return 0.0
    total = sum(len(line) for line in lines)
    toc = sum(len(line) for line in lines if _TOC_LINE_RE.search(line))
    return toc / total if total else 0.0


def excerpt_text(
    text: str, query: str, max_chars: int
) -> tuple[str, int, list[str], list[tuple[int, int]]] | None:
    """Select the most query-relevant excerpts of ``text`` within ``max_chars``.

    Returns ``(content, excerpt_count, matched_terms, ranges)`` or ``None``
    when no query term occurs in the text. ``ranges`` are the ``(start, end)``
    character offsets of the returned excerpts inside ``text``.

    Segments are scored by weighted term frequency (longer terms and repeated
    hits count more), with bonuses for query phrases and a strong penalty for
    table-of-contents dumps so the budget goes to real body text.
    """
    if not text or not query:
        return None
    terms = _query_terms(query)
    if not terms:
        return None

    haystack = text.lower()
    positions: list[tuple[int, str]] = []
    for term in terms:
        start = 0
        hits = 0
        while hits < _MAX_HITS_PER_TERM:
            index = haystack.find(term, start)
            if index < 0:
                break
            positions.append((index, term))
            start = index + max(1, len(term))
            hits += 1
        if len(positions) >= _MAX_HITS_TOTAL:
            break
    if not positions:
        return None

    positions.sort(key=lambda item: item[0])
    length = len(text)

    # 1) cluster nearby matches into windows
    windows: list[list] = []  # [start, end, set(terms)]
    for pos, term in positions:
        win_start = max(0, pos - _WINDOW_BEFORE)
        win_end = min(length, pos + len(term) + _WINDOW_AFTER)
        if windows and win_start <= windows[-1][1]:
            current = windows[-1]
            if win_end > current[1]:
                current[1] = win_end
            current[2].add(term)
        else:
            windows.append([win_start, win_end, {term}])

    # 2) split overly long windows into bounded segments
    segment_max = max(_SEGMENT_MAX, min(1600, int(max_chars) // 3))
    segments: list[tuple[int, int]] = []
    for win_start, win_end, _win_terms in windows:
        if win_end - win_start <= segment_max:
            segments.append((win_start, win_end))
            continue
        step = segment_max - _SEGMENT_OVERLAP
        cursor = win_start
        while cursor < win_end:
            piece_end = min(win_end, cursor + segment_max)
            segments.append((cursor, piece_end))
            if piece_end >= win_end:
                break
            cursor += step

    # 3) score every segment: weighted term frequency + coverage, phrase boost,
    #    and a strong penalty for table-of-contents segments
    import bisect

    pos_values = [item[0] for item in positions]
    phrases = _query_phrases(query)
    scored: list[tuple[float, int, int, set[str], bool]] = []  # score, start, end, terms, is_toc
    for seg_start, seg_end in segments:
        lo = bisect.bisect_left(pos_values, seg_start)
        hi = bisect.bisect_left(pos_values, seg_end)
        if lo >= hi:
            continue
        counts: dict[str, int] = {}
        for index in range(lo, hi):
            term = positions[index][1]
            counts[term] = counts.get(term, 0) + 1
        score = 0.0
        for term, hits in counts.items():
            score += len(term) * min(hits, 3)  # weighted, frequency-capped
        score += 0.5 * len(counts)  # coverage bonus

        piece_lower = text[seg_start:seg_end].lower()
        if phrases:
            matched_phrases = sum(1 for phrase in phrases if phrase in piece_lower)
            if matched_phrases:
                score *= min(_PHRASE_BOOST_MAX, 1.0 + _PHRASE_BOOST * matched_phrases)
        is_toc = _toc_share(text[seg_start:seg_end]) >= _TOC_CHAR_RATIO
        if is_toc:
            score *= _TOC_PENALTY
        scored.append((score, seg_start, seg_end, set(counts), is_toc))

    if not scored:
        return None
    scored.sort(key=lambda item: (-item[0], item[1]))

    # 4) greedily pick the best non-redundant segments within the budget.
    #    TOC dumps are only used when no body-text segment matched at all.
    pool = [item for item in scored if not item[4]] or scored
    budget = int(max_chars)
    chosen: list[tuple[int, int, set[str]]] = []
    for score, seg_start, seg_end, seg_terms, _is_toc in pool:
        seg_len = seg_end - seg_start
        if seg_len > budget:
            continue
        redundant = False
        for c_start, c_end, _c_terms in chosen:
            overlap = min(c_end, seg_end) - max(c_start, seg_start)
            if overlap > 0 and overlap * 2 >= min(c_end - c_start, seg_len):
                redundant = True
                break
        if redundant:
            continue
        chosen.append((seg_start, seg_end, seg_terms))
        budget -= seg_len
        if budget <= 200:
            break
    if not chosen:
        _score, seg_start, seg_end, seg_terms, _is_toc = pool[0]
        chosen = [(seg_start, min(seg_end, seg_start + int(max_chars)), seg_terms)]

    # 5) merge overlapping / adjacent ranges and render in document order
    chosen.sort(key=lambda item: item[0])
    merged: list[list[int]] = []
    for seg_start, seg_end, _terms in chosen:
        if merged and seg_start <= merged[-1][1] + _MERGE_GAP:
            if seg_end > merged[-1][1]:
                merged[-1][1] = seg_end
        else:
            merged.append([seg_start, seg_end])

    parts: list[str] = []
    ranges: list[tuple[int, int]] = []
    for seg_start, seg_end in merged:
        piece = text[seg_start:seg_end].strip()
        if not piece:
            continue
        prefix = "…" if seg_start > 0 else ""
        suffix = "…" if seg_end < length else ""
        parts.append(f"{prefix}{piece}{suffix}")
        ranges.append((seg_start, seg_end))
    if not parts:
        return None

    hit_terms = sorted(
        {term for _s, _e, terms_hit in chosen for term in terms_hit},
        key=lambda t: (-len(t), t),
    )
    return "\n\n".join(parts), len(merged), hit_terms, ranges
