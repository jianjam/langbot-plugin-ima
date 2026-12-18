"""Core client for the official Tencent ima OpenAPI (knowledge base / notes).

Used by the LangBot ``ima-knowledge`` plugin's tools.

Design notes
------------
* A single pooled ``httpx.AsyncClient`` is kept per credential pair, so every
  tool call reuses keep-alive connections instead of doing a fresh TLS
  handshake for each request.
* Knowledge base listings and extracted document text are cached with a TTL
  (document text is additionally LRU-bounded by count and total characters).
  A per-document lock guarantees that concurrent calls never download or parse
  the same file twice.
* Only read-only endpoints are called. Nothing in this module writes to ima.
* Transient transport failures / retryable business codes are retried a
  couple of times with a short linear backoff; business errors are surfaced
  with ima's own ``msg`` (as the official skill requires: show it to the user).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx

try:  # package import (tests) or flat import (plugin runtime)
    from .text_extract import excerpt_text, extract_text, media_type_label, toc_line_count
except ImportError:  # pragma: no cover - exercised in the plugin runtime
    from text_extract import excerpt_text, extract_text, media_type_label, toc_line_count

logger = logging.getLogger("langbot_plugin.ima_knowledge")

IMA_BASE_URL = "https://ima.qq.com"
_WIKI = "/openapi/wiki/v1"
_NOTE = "/openapi/note/v1"

# ---------------------------------------------------------------------------
# Tunables (deliberately constants: the plugin exposes no knobs users must set)
# ---------------------------------------------------------------------------
_KB_CACHE_TTL_S = 300.0
_DOC_CACHE_TTL_S = 1800.0
_DOC_CACHE_MAX_ENTRIES = 24
_DOC_CACHE_MAX_CHARS = 2_000_000
_MAX_DOWNLOAD_BYTES = 80 * 1024 * 1024
_MAX_ATTEMPTS = 3
_RETRY_BASE_DELAY_S = 0.3
_RETRYABLE_BIZ_CODES = frozenset({110010, 110021, 20002, 210003})
_HTTP_TIMEOUT = httpx.Timeout(connect=5.0, read=30.0, write=15.0, pool=5.0)
_DOWNLOAD_TIMEOUT = httpx.Timeout(connect=8.0, read=90.0, write=30.0, pool=5.0)

# Per-query read ledger: stops an agent from re-reading the same document over
# and over with reworded queries inside one user request.  Keyed by LangBot's
# query_uuid (one per incoming user query), it remembers which character ranges
# of each document were already returned; repeated reads only get *new* ranges
# and are cut off after a few calls / characters.
_READ_LEDGER_TTL_S = 1800.0
_READ_LEDGER_MAX_SCOPES = 64
_MAX_EXCERPT_CALLS_PER_DOC = 4
_MAX_SERVED_CHARS_PER_DOC = 30000
_MIN_FRESH_CHARS = 500

# Fanning out one HTTP request per knowledge base hits the LangBot workspace
# blocking-executor limit (default: 4 in-flight blocking jobs per workspace,
# DNS lookups / file extraction included), which silently dropped searches.
# Keep a small concurrency window and retry the few that still hit the limit.
_SEARCH_CONCURRENCY = 3
_SEARCH_CAPACITY_RETRY_DELAYS = (0.5, 1.2)


# ---------------------------------------------------------------------------
# Errors (all messages are user/model friendly, Chinese as the primary language)
# ---------------------------------------------------------------------------
class ImaError(Exception):
    """Base class for errors that should be reported back to the model."""


class ImaConfigError(ImaError):
    """The plugin credentials are missing or invalid."""


class ImaNetworkError(ImaError):
    """Transport-level failure talking to ima."""


class ImaApiError(ImaError):
    """Business-level failure (``code != 0``) returned by ima."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message or f"ima 接口返回错误（code={code}）")
        self.code = code
        self.message = message


class KbNotFoundError(ImaError):
    def __init__(self, reference: str, known: list["KbInfo"]) -> None:
        names = "、".join(kb.name for kb in known[:20]) or "（无）"
        super().__init__(f"找不到名称包含「{reference}」的知识库。当前可用的知识库有：{names}")
        self.reference = reference
        self.known = known


class AmbiguousKbError(ImaError):
    def __init__(self, reference: str, candidates: list["KbInfo"]) -> None:
        names = "、".join(kb.name for kb in candidates[:20])
        super().__init__(f"「{reference}」匹配到多个知识库：{names}。请使用更完整的知识库名称。")
        self.reference = reference
        self.candidates = candidates


class DocumentUnavailableError(ImaError):
    """The original document cannot be fetched or contains no readable text."""


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class KbInfo:
    kb_id: str
    name: str
    documents: int
    description: str


@dataclass(frozen=True, slots=True)
class DocumentText:
    media_id: str
    title: str
    media_type: int
    text: str
    source: str


@dataclass(slots=True)
class _DocReadState:
    """What a single user query has already read from one document."""

    ranges: list[tuple[int, int]]
    excerpt_calls: int = 0
    served_chars: int = 0


def _overlap_len(start: int, end: int, ranges: list[tuple[int, int]]) -> int:
    total = 0
    for r_start, r_end in ranges:
        lo = max(start, r_start)
        hi = min(end, r_end)
        if hi > lo:
            total += hi - lo
    return total


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _to_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _title_from_url(url: str) -> str:
    """The signed download URL carries the original document title."""
    try:
        query = parse_qs(urlparse(url).query)
        values = query.get("media_title")
        if values:
            return unquote(values[0]).strip()
    except Exception:  # pragma: no cover - defensive
        pass
    return ""


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------
class ImaClient:
    """Async client for one ima OpenAPI credential pair."""

    def __init__(self, client_id: str, api_key: str) -> None:
        self._auth_headers = {
            "ima-openapi-clientid": client_id,
            "ima-openapi-apikey": api_key,
            "Content-Type": "application/json",
        }
        self._http = httpx.AsyncClient(
            base_url=IMA_BASE_URL,
            timeout=_HTTP_TIMEOUT,
            limits=httpx.Limits(
                max_connections=24,
                max_keepalive_connections=12,
                keepalive_expiry=45.0,
            ),
            follow_redirects=True,
        )
        self._kb_lock = asyncio.Lock()
        self._kb_cache: tuple[float, tuple[KbInfo, ...]] | None = None
        self._search_sem = asyncio.Semaphore(_SEARCH_CONCURRENCY)
        self._doc_cache: OrderedDict[str, tuple[float, DocumentText]] = OrderedDict()
        self._doc_locks: dict[str, asyncio.Lock] = {}
        # scope_key -> (expires_at, media_id -> read state)
        self._read_ledger: OrderedDict[str, tuple[float, dict[str, _DocReadState]]] = OrderedDict()
        self._read_ledger_lock = asyncio.Lock()

    # -- transport ---------------------------------------------------------
    async def close(self) -> None:
        try:
            await self._http.aclose()
        except Exception:  # pragma: no cover - best effort
            pass

    async def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                response = await self._http.post(path, json=payload, headers=self._auth_headers)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
                if attempt < _MAX_ATTEMPTS:
                    await asyncio.sleep(_RETRY_BASE_DELAY_S * attempt)
                    continue
                raise ImaNetworkError(f"访问 ima 接口网络异常（{type(exc).__name__}），请稍后重试") from exc

            if response.status_code == 429 or response.status_code >= 500:
                last_error = ImaNetworkError(f"ima 接口暂时不可用（HTTP {response.status_code}）")
                if attempt < _MAX_ATTEMPTS:
                    await asyncio.sleep(_RETRY_BASE_DELAY_S * attempt)
                    continue
                raise last_error

            if response.status_code != 200:
                raise ImaApiError(response.status_code, f"ima 接口返回 HTTP {response.status_code}")

            try:
                body = response.json()
            except ValueError as exc:
                raise ImaApiError(-1, "ima 接口返回了无法解析的响应") from exc
            if not isinstance(body, dict):
                raise ImaApiError(-1, "ima 接口返回了意外的响应格式")

            code = body.get("code")
            if code == 0:
                data = body.get("data")
                return data if isinstance(data, dict) else {}

            message = str(body.get("msg") or "")
            if code in _RETRYABLE_BIZ_CODES and attempt < _MAX_ATTEMPTS:
                await asyncio.sleep(_RETRY_BASE_DELAY_S * attempt)
                continue
            raise ImaApiError(_to_int(code, -1), message or f"ima 接口错误（code={code}）")

        raise ImaNetworkError("访问 ima 接口失败，请稍后重试") from last_error

    async def _download(self, url: str, headers: dict[str, str]) -> bytes:
        last_error: Exception | None = None
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                async with self._http.stream("GET", url, headers=headers, timeout=_DOWNLOAD_TIMEOUT) as response:
                    if response.status_code != 200:
                        raise DocumentUnavailableError(f"下载原文失败（HTTP {response.status_code}），请使用 ima 客户端查看原文")
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes(65536):
                        total += len(chunk)
                        if total > _MAX_DOWNLOAD_BYTES:
                            raise DocumentUnavailableError("文档体积过大（超过 80 MB），已停止下载")
                        chunks.append(chunk)
                    return b"".join(chunks)
            except DocumentUnavailableError:
                raise
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
                if attempt < _MAX_ATTEMPTS:
                    await asyncio.sleep(_RETRY_BASE_DELAY_S * attempt)
                    continue
                raise ImaNetworkError(f"下载原文网络异常（{type(exc).__name__}），请稍后重试") from exc
        raise ImaNetworkError("下载原文失败，请稍后重试") from last_error

    # -- knowledge bases ---------------------------------------------------
    async def list_knowledge_bases(self, *, refresh: bool = False) -> list[KbInfo]:
        """Return every knowledge base the credential can see (cached for 5 min)."""
        now = time.monotonic()
        if not refresh and self._kb_cache is not None and self._kb_cache[0] > now:
            return list(self._kb_cache[1])

        async with self._kb_lock:
            now = time.monotonic()
            if not refresh and self._kb_cache is not None and self._kb_cache[0] > now:
                return list(self._kb_cache[1])

            kbs: list[KbInfo] = []
            cursor = ""
            for _ in range(25):  # at most 500 items, plenty for personal accounts
                data = await self._post(
                    f"{_WIKI}/search_knowledge_base",
                    {"query": "", "cursor": cursor, "limit": 20},
                )
                for item in data.get("info_list") or []:
                    if not isinstance(item, dict):
                        continue
                    kb_id = str(item.get("kb_id") or item.get("id") or "").strip()
                    name = str(item.get("kb_name") or item.get("name") or "").strip()
                    if not kb_id or not name:
                        continue
                    kbs.append(
                        KbInfo(
                            kb_id=kb_id,
                            name=name,
                            documents=_to_int(item.get("content_count") or item.get("doc_count")),
                            description=str(item.get("description") or "").strip(),
                        )
                    )
                next_cursor = str(data.get("next_cursor") or "")
                if data.get("is_end") or not next_cursor or next_cursor == cursor:
                    break
                cursor = next_cursor

            self._kb_cache = (time.monotonic() + _KB_CACHE_TTL_S, tuple(kbs))
            return list(kbs)

    async def resolve_kb(self, reference: str) -> KbInfo:
        """Resolve a knowledge base by exact ID, exact name, or unambiguous substring."""
        ref = (reference or "").strip()
        if not ref:
            raise KbNotFoundError(ref, await self.list_knowledge_bases())
        kbs = await self.list_knowledge_bases()
        for kb in kbs:
            if kb.kb_id == ref:
                return kb
        folded = ref.casefold()
        exact = [kb for kb in kbs if kb.name.casefold() == folded]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            raise AmbiguousKbError(ref, exact)
        partial = [kb for kb in kbs if folded in kb.name.casefold() or kb.name.casefold() in folded]
        if len(partial) == 1:
            return partial[0]
        if len(partial) > 1:
            raise AmbiguousKbError(ref, partial)
        raise KbNotFoundError(ref, kbs)

    async def search_knowledge(self, kb_id: str, query: str) -> list[dict[str, Any]]:
        data = await self._post(
            f"{_WIKI}/search_knowledge",
            {"query": query, "cursor": "", "knowledge_base_id": kb_id},
        )
        return [item for item in (data.get("info_list") or []) if isinstance(item, dict)]

    async def search_documents(
        self, query: str, kbs: list[KbInfo], *, limit: int = 10
    ) -> tuple[list[dict[str, Any]], int]:
        """Search document titles inside ``kbs`` with bounded concurrency.

        Returns ``(results, failed_kb_count)``. Results are taken round-robin
        across knowledge bases so one large base cannot crowd out the rest.
        """
        if not kbs:
            return [], 0

        async def _search_one(kb: KbInfo) -> list[dict[str, Any]]:
            delays = (None, *_SEARCH_CAPACITY_RETRY_DELAYS)
            last_error: Exception | None = None
            for delay in delays:
                if delay is not None:
                    await asyncio.sleep(delay)
                try:
                    async with self._search_sem:
                        return await self.search_knowledge(kb.kb_id, query)
                except Exception as exc:  # noqa: BLE001 - classify below
                    last_error = exc
                    # Only the workspace executor capacity error is transient here.
                    if "capacity reached" not in str(exc).lower():
                        break
            assert last_error is not None
            raise last_error

        outcomes = await asyncio.gather(
            *(_search_one(kb) for kb in kbs),
            return_exceptions=True,
        )
        if len(kbs) == 1 and isinstance(outcomes[0], Exception):
            raise outcomes[0]

        per_kb: list[tuple[KbInfo, list[dict[str, Any]]]] = []
        failed = 0
        for kb, outcome in zip(kbs, outcomes):
            if isinstance(outcome, Exception):
                failed += 1
                logger.warning("ima search failed for kb %s: %s", kb.name, outcome)
                continue
            normalized: list[dict[str, Any]] = []
            seen: set[str] = set()
            for item in outcome:
                media_id = str(item.get("media_id") or "").strip()
                if not media_id or media_id in seen:
                    continue
                seen.add(media_id)
                normalized.append(item)
            per_kb.append((kb, normalized))

        merged: list[dict[str, Any]] = []
        index = 0
        while len(merged) < limit:
            progressed = False
            for kb, items in per_kb:
                if index >= len(items):
                    continue
                item = items[index]
                media_type = _to_int(item.get("media_type"), -1)
                record: dict[str, Any] = {
                    "knowledge_base": kb.name,
                    "title": str(item.get("title") or item.get("name") or "").strip(),
                    "media_id": str(item.get("media_id") or "").strip(),
                }
                if media_type >= 0:
                    record["media_type"] = media_type
                    label = media_type_label(media_type)
                    if label:
                        record["type"] = label
                highlight = str(item.get("highlight_content") or "").strip()
                if highlight:
                    record["highlight"] = highlight[:200]
                merged.append(record)
                progressed = True
                if len(merged) >= limit:
                    break
            if not progressed:
                break
            index += 1
        return merged, failed

    async def list_documents(
        self,
        kb_id: str,
        *,
        folder_id: str | None = None,
        cursor: str = "",
        limit: int = 20,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "cursor": cursor or "",
            "limit": max(1, min(int(limit), 50)),
            "knowledge_base_id": kb_id,
        }
        if folder_id:
            payload["folder_id"] = folder_id
        return await self._post(f"{_WIKI}/get_knowledge_list", payload)

    # -- knowledge base details --------------------------------------------
    async def get_knowledge_bases(self, kb_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Detailed info for 1-20 knowledge bases (official ``get_knowledge_base``)."""
        ids: list[str] = []
        for kb_id in kb_ids or []:
            value = str(kb_id or "").strip()
            if value and value not in ids:
                ids.append(value)
        if not ids:
            return {}
        data = await self._post(f"{_WIKI}/get_knowledge_base", {"ids": ids[:20]})
        infos = data.get("infos")
        if not isinstance(infos, dict):
            return {}
        return {str(key): value for key, value in infos.items() if isinstance(value, dict)}

    async def list_addable_knowledge_bases(
        self, *, cursor: str = "", limit: int = 20
    ) -> dict[str, Any]:
        """Knowledge bases the credential may add content to (official ``get_addable_knowledge_base_list``)."""
        payload = {
            "cursor": (cursor or "").strip(),
            "limit": max(1, min(_to_int(limit, 20), 50)),
        }
        return await self._post(f"{_WIKI}/get_addable_knowledge_base_list", payload)

    # -- documents ---------------------------------------------------------
    async def get_media_info(self, media_id: str) -> dict[str, Any]:
        return await self._post(f"{_WIKI}/get_media_info", {"media_id": media_id})

    async def read_note_text(self, note_id: str) -> str:
        """Plain-text content of one ima note (official ``get_doc_content``)."""
        note_id = (note_id or "").strip()
        if not note_id:
            raise ImaApiError(-1, "缺少 note_id")
        data = await self._post(
            f"{_NOTE}/get_doc_content",
            {"note_id": note_id, "target_content_format": 0},
        )
        return str(data.get("content") or "")

    async def _fetch_media_text(self, media_id: str) -> DocumentText:
        info = await self.get_media_info(media_id)
        media_type = _to_int(info.get("media_type"), 0)
        url_info = info.get("url_info") if isinstance(info.get("url_info"), dict) else None
        note_info = info.get("notebook_ext_info") if isinstance(info.get("notebook_ext_info"), dict) else None

        title = ""
        if media_type == 11 and note_info and note_info.get("notebook_id"):
            note_id = str(note_info["notebook_id"]).strip()
            text = await self.read_note_text(note_id)
            source = "note"
        else:
            url = str((url_info or {}).get("url") or "").strip()
            if not url:
                raise DocumentUnavailableError("该文档暂无可访问的原文链接，请使用 ima 客户端查看原文")
            raw_headers = (url_info or {}).get("headers")
            headers: dict[str, str] = {}
            if isinstance(raw_headers, dict):
                headers = {str(k): str(v) for k, v in raw_headers.items() if str(k).strip()}
            data_bytes = await self._download(url, headers)
            title = _title_from_url(url)
            text = await asyncio.to_thread(extract_text, media_type, data_bytes, title)
            source = media_type_label(media_type) or "file"

        text = (text or "").strip()
        if not text:
            raise DocumentUnavailableError(
                "未能从该文档中提取到文本内容（可能是扫描版 PDF / 纯图片，或该文件类型暂不支持文本提取），请使用 ima 客户端查看原文"
            )
        return DocumentText(
            media_id=media_id,
            title=title,
            media_type=media_type,
            text=text,
            source=source,
        )

    def _store_document(self, doc: DocumentText) -> None:
        self._doc_cache[doc.media_id] = (time.monotonic() + _DOC_CACHE_TTL_S, doc)
        self._doc_cache.move_to_end(doc.media_id)
        while len(self._doc_cache) > _DOC_CACHE_MAX_ENTRIES:
            self._doc_cache.popitem(last=False)
        total_chars = sum(len(entry[1].text) for entry in self._doc_cache.values())
        while total_chars > _DOC_CACHE_MAX_CHARS and len(self._doc_cache) > 1:
            _, evicted = self._doc_cache.popitem(last=False)
            total_chars -= len(evicted.text)

    async def get_document(self, media_id: str) -> DocumentText:
        """Return the extracted document text, cached; single-flight per document."""
        now = time.monotonic()
        cached = self._doc_cache.get(media_id)
        if cached is not None and cached[0] > now:
            self._doc_cache.move_to_end(media_id)
            return cached[1]

        lock = self._doc_locks.get(media_id)
        if lock is None:
            lock = asyncio.Lock()
            self._doc_locks[media_id] = lock
            if len(self._doc_locks) > 512:  # keep the lock table bounded
                for key in [k for k, v in list(self._doc_locks.items()) if not v.locked() and k != media_id][:256]:
                    self._doc_locks.pop(key, None)

        async with lock:
            cached = self._doc_cache.get(media_id)
            now = time.monotonic()
            if cached is not None and cached[0] > now:
                self._doc_cache.move_to_end(media_id)
                return cached[1]
            doc = await self._fetch_media_text(media_id)
            self._store_document(doc)
            return doc

    async def read_document(
        self,
        media_id: str,
        *,
        query: str = "",
        max_chars: int = 6000,
        offset: int = 0,
        scope_key: str | None = None,
    ) -> dict[str, Any]:
        """Read a knowledge-base document (query excerpts, or a page without query)."""
        doc = await self.get_document(media_id)
        return await self._read_extracted(
            doc, query=query, max_chars=max_chars, offset=offset, scope_key=scope_key
        )

    async def read_note(
        self,
        note_id: str,
        *,
        query: str = "",
        max_chars: int = 6000,
        offset: int = 0,
        scope_key: str | None = None,
    ) -> dict[str, Any]:
        """Read an ima note by ``note_id`` with the same excerpt / ledger pipeline."""
        note_id = (note_id or "").strip()
        text = (await self.read_note_text(note_id)).strip()
        if not text:
            raise DocumentUnavailableError("该笔记没有可读取的文本内容（可能为空或已被删除）")
        doc = DocumentText(
            media_id=f"note:{note_id}",
            title="",
            media_type=11,
            text=text,
            source="note",
        )
        return await self._read_extracted(
            doc, query=query, max_chars=max_chars, offset=offset, scope_key=scope_key
        )

    async def _read_extracted(
        self,
        doc: DocumentText,
        *,
        query: str = "",
        max_chars: int = 6000,
        offset: int = 0,
        scope_key: str | None = None,
    ) -> dict[str, Any]:
        """Return query-focused excerpts or a page of an already extracted document.

        ``scope_key`` identifies the user query this read belongs to (LangBot's
        ``query_uuid``). When given, the per-query read ledger makes repeated
        reads of the same document return only *new* excerpts and finally an
        ``already_read`` result instead of letting an agent fish for content
        with endless reworded queries.
        """
        media_key = doc.media_id
        text = doc.text
        total = len(text)
        offset = max(0, min(_to_int(offset, 0), total))
        max_chars = max(500, min(_to_int(max_chars, 6000), 20000))
        scope_key = (scope_key or "").strip() or None

        query = (query or "").strip()
        if query:
            excerpt = excerpt_text(text, query, max_chars)
            if excerpt is not None:
                content, windows, matched_terms, ranges = excerpt
                if scope_key is not None:
                    async with self._read_ledger_lock:
                        gated = self._gated_excerpt(
                            scope_key, doc, max_chars, content, windows, matched_terms, ranges
                        )
                    return gated
                return self._excerpt_result(doc, content, windows, matched_terms, ranges)

        result: dict[str, Any] = {}
        if doc.title:
            result["title"] = doc.title
        result["media_type"] = doc.media_type
        result["total_chars"] = total
        content = text[offset : offset + max_chars]
        next_offset = offset + len(content)
        result["mode"] = "page"
        result["offset"] = offset
        result["returned_chars"] = len(content)
        result["content"] = content
        result["truncated"] = next_offset < total
        if next_offset < total:
            result["next_offset"] = next_offset
            if query:
                result["note"] = "未找到查询关键词，返回了文档片段；可用 next_offset 继续读取。"
        # Tell the model to stop paging when the page is mostly a table of contents.
        if toc_line_count(content) >= 5:
            result["note"] = (
                "本页主要是文档目录（章节标题与页码），不是正文。"
                "不必逐页阅读目录：带 query 调用会直接检索全文并返回最相关的正文片段。"
            )
        if scope_key is not None and content:
            async with self._read_ledger_lock:
                state = self._scope_doc_state(scope_key, media_key, create=True)
                if state is not None:
                    state.ranges.append((offset, offset + len(content)))
                    state.served_chars += len(content)
        return result

    # -- read ledger helpers ------------------------------------------------
    def _scope_doc_state(
        self, scope_key: str, media_id: str, *, create: bool
    ) -> _DocReadState | None:
        now = time.monotonic()
        entry = self._read_ledger.get(scope_key)
        if entry is not None and entry[0] < now:
            self._read_ledger.pop(scope_key, None)
            entry = None
        if entry is None:
            if not create:
                return None
            entry = (now + _READ_LEDGER_TTL_S, {})
            self._read_ledger[scope_key] = entry
            while len(self._read_ledger) > _READ_LEDGER_MAX_SCOPES:
                self._read_ledger.popitem(last=False)
        else:
            entry = (now + _READ_LEDGER_TTL_S, entry[1])
            self._read_ledger[scope_key] = entry
            self._read_ledger.move_to_end(scope_key)
        state = entry[1].get(media_id)
        if state is None and create:
            state = _DocReadState(ranges=[])
            entry[1][media_id] = state
        return state

    @staticmethod
    def _render_ranges(text: str, ranges: list[tuple[int, int]]) -> str:
        total = len(text)
        parts: list[str] = []
        for start, end in ranges:
            piece = text[start:end].strip()
            if not piece:
                continue
            prefix = "…" if start > 0 else ""
            suffix = "…" if end < total else ""
            parts.append(f"{prefix}{piece}{suffix}")
        return "\n\n".join(parts)

    @staticmethod
    def _excerpt_result(
        doc: DocumentText,
        content: str,
        windows: int,
        matched_terms: list[str],
        ranges: list[tuple[int, int]],
        *,
        skipped: int = 0,
    ) -> dict[str, Any]:
        total = len(doc.text)
        result: dict[str, Any] = {}
        if doc.title:
            result["title"] = doc.title
        result.update(
            {
                "media_type": doc.media_type,
                "total_chars": total,
                "mode": "excerpt",
                "content": content,
                "matched_windows": windows,
                "excerpt_ranges": [[start, end] for start, end in ranges],
            }
        )
        if matched_terms:
            result["matched_terms"] = matched_terms[:12]
        if total <= len(content) + 400 and not skipped:
            result["note"] = "以上片段已基本覆盖全文。请直接据此作答，无需再次读取本文档。"
        else:
            skipped_note = f"，已跳过此前已返回的 {skipped} 段" if skipped else ""
            result["note"] = (
                f"以上是按查询词从全文（共 {total} 字符）中摘取的最相关片段"
                f"（{windows} 段{skipped_note}，excerpt_ranges 为它们在全文中的位置）。"
                "若已能回答问题请直接作答，不要反复换关键词重读同一文档；"
                "仅在确实缺少关键事实时再读 1 次（用更具体的关键词），或按 offset 分页读取全文。"
            )
        return result

    def _gated_excerpt(
        self,
        scope_key: str,
        doc: DocumentText,
        max_chars: int,
        content: str,
        windows: int,
        matched_terms: list[str],
        ranges: list[tuple[int, int]],
    ) -> dict[str, Any]:
        """Apply the per-query read ledger; caller must hold ``_read_ledger_lock``."""
        text = doc.text
        total = len(text)
        state = self._scope_doc_state(scope_key, doc.media_id, create=True)
        assert state is not None  # create=True never returns None

        fresh = [
            (start, end)
            for start, end in ranges
            if _overlap_len(start, end, state.ranges) * 2 < (end - start)
        ]
        fresh_chars = sum(end - start for start, end in fresh)
        cap_reached = (
            state.excerpt_calls >= _MAX_EXCERPT_CALLS_PER_DOC
            or state.served_chars >= _MAX_SERVED_CHARS_PER_DOC
        )

        if cap_reached or fresh_chars < _MIN_FRESH_CHARS:
            if state.excerpt_calls == 0 and state.served_chars == 0:
                # No earlier read of this document at all: serve it normally.
                state.ranges.extend(ranges)
                state.excerpt_calls = 1
                state.served_chars += sum(end - start for start, end in ranges)
                return self._excerpt_result(doc, content, windows, matched_terms, ranges)
            if cap_reached and fresh_chars >= _MIN_FRESH_CHARS:
                note = (
                    f"本轮对话中本文档已被读取 {state.excerpt_calls} 次（约 {state.served_chars} 字符的相关片段），"
                    "已达到单文档读取上限。请直接基于此前已读取的片段作答，不要再次读取本文档；"
                    "若确有具体缺口，请说明缺少哪一点，或只用 offset 对遗漏位置做一次精确定位读取。"
                )
            else:
                note = (
                    f"本轮对话此前已读取过本文档的相关片段（共 {state.excerpt_calls} 次、约 {state.served_chars} 字符，"
                    "served_ranges 为已读位置），本次查询没有新的相关内容。"
                    "请直接基于此前已读取的内容作答，不要反复调用本工具重读本文档。"
                )
            already: dict[str, Any] = {}
            if doc.title:
                already["title"] = doc.title
            already.update(
                {
                    "media_type": doc.media_type,
                    "total_chars": total,
                    "mode": "excerpt",
                    "already_read": True,
                    "content": "",
                    "matched_windows": 0,
                    "excerpt_ranges": [],
                    "served_ranges": [[start, end] for start, end in state.ranges][:40],
                    "served_excerpts": state.excerpt_calls,
                    "served_chars": state.served_chars,
                    "note": note,
                }
            )
            return already

        fresh_content = self._render_ranges(text, fresh)
        if not fresh_content.strip():
            return self._excerpt_result(doc, content, windows, matched_terms, ranges)

        state.ranges.extend(fresh)
        state.excerpt_calls += 1
        state.served_chars += fresh_chars
        skipped = len(ranges) - len(fresh)
        return self._excerpt_result(
            doc,
            fresh_content,
            len(fresh),
            matched_terms,
            fresh,
            skipped=skipped,
        )

    # -- notes (read-only) -------------------------------------------------
    async def list_notebooks(self, *, cursor: str = "", limit: int = 20) -> dict[str, Any]:
        """List note notebooks / folders (official ``list_notebook``)."""
        payload = {
            "cursor": (cursor or "").strip() or "0",
            "limit": max(1, min(_to_int(limit, 20), 20)),
        }
        return await self._post(f"{_NOTE}/list_notebook", payload)

    async def list_notes(
        self,
        *,
        folder_id: str = "",
        sort_type: int = 0,
        cursor: str = "",
        limit: int = 10,
    ) -> dict[str, Any]:
        """List notes, optionally inside one notebook (official ``list_note``)."""
        payload = {
            "folder_id": (folder_id or "").strip(),
            "sort_type": max(0, min(_to_int(sort_type, 0), 3)),
            "cursor": (cursor or "").strip(),
            "limit": max(1, min(_to_int(limit, 10), 20)),
        }
        return await self._post(f"{_NOTE}/list_note", payload)

    async def search_notes(
        self,
        query: str,
        *,
        search_in: str = "title",
        offset: int = 0,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Search notes by title or content (official ``search_note``)."""
        query = (query or "").strip()
        if not query:
            raise ImaApiError(-1, "搜索笔记需要提供关键词")
        content_mode = (search_in or "").strip().lower() in {"content", "body", "text", "fulltext", "full_text"}
        start = max(0, _to_int(offset, 0))
        end = start + max(1, min(_to_int(limit, 10), 20))
        payload: dict[str, Any] = {
            "search_type": 1 if content_mode else 0,
            "query_info": {"content": query} if content_mode else {"title": query},
            "start": start,
            "end": end,
        }
        return await self._post(f"{_NOTE}/search_note", payload)


# ---------------------------------------------------------------------------
# Per-credential client registry
# ---------------------------------------------------------------------------
_clients: dict[tuple[str, str], ImaClient] = {}


def get_client(config: dict[str, Any]) -> ImaClient:
    client_id = str((config or {}).get("ima_client_id") or "").strip()
    api_key = str((config or {}).get("ima_api_key") or "").strip()
    if not client_id or not api_key:
        raise ImaConfigError(
            "插件尚未配置 ima 凭证：请在 LangBot 的插件配置中填写 IMA Client ID 与 IMA API Key 后重试。"
        )
    key = (client_id, api_key)
    client = _clients.get(key)
    if client is None:
        client = ImaClient(client_id, api_key)
        _clients[key] = client
    return client


async def close_clients() -> None:
    clients = list(_clients.values())
    _clients.clear()
    for client in clients:
        await client.close()
