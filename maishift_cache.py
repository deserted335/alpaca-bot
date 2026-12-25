"""maishift 곡 목록(chartId → 곡 정보)과 재킷 이미지를 가져와 캐시합니다.

곡 목록은 /api/v1/songs(10유닛)에서 받아 메모리와 디스크에 보관합니다.
재킷은 곡 목록의 jacketUrl(SEGA 서버)에서 받아 디스크에 보관합니다.
캐시 위치는 MAISHIFT_CACHE_DIR 환경변수로 정합니다.
"""

import asyncio
import hashlib
import io
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path

import aiohttp
from PIL import Image

import maishift_check as maishift

logger = logging.getLogger("alpaca_bot.maishift_cache")

DEFAULT_CACHE_DIR = "./.cache/maishift"
SONGS_TTL = 6 * 60 * 60          # 곡 목록 캐시 유지 시간
MISSING_REFRESH_AFTER = 10 * 60  # 없는 chartId가 있으면 이 시간보다 오래된 캐시만 다시 받음
JACKET_TIMEOUT = 10
JACKET_MAX_BYTES = 2 * 1024 * 1024
JACKET_CONCURRENCY = 8
JACKET_RETRY_AFTER = 10 * 60     # 받기에 실패한 재킷은 이 시간 동안 다시 요청하지 않음

Fetch = Callable[[str, dict[str, str] | None], Awaitable[tuple[dict, dict]]]
ChartIndex = dict[int, dict]


def cache_dir() -> Path:
    return Path(os.getenv("MAISHIFT_CACHE_DIR", DEFAULT_CACHE_DIR))


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def build_chart_index(songs_body: dict) -> ChartIndex:
    """/songs 응답을 {chartId: {"songId", "title", "jacketUrl"}}로 바꿉니다."""
    index: ChartIndex = {}
    for song in songs_body.get("songs", []):
        info = {"songId": song.get("id"), "title": song.get("title"), "jacketUrl": song.get("jacketUrl")}
        for chart in song.get("charts", []):
            if isinstance(chart.get("id"), int):
                index[chart["id"]] = info
    return index


class SongIndex:
    def __init__(self, directory: Path | None = None, clock: Callable[[], float] = time.time) -> None:
        self._directory = directory
        self._clock = clock
        self._memory: dict[str, tuple[float, ChartIndex]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _path(self, region: str) -> Path:
        return (self._directory or cache_dir()) / f"songs_{region}.json"

    def _load_disk(self, region: str) -> tuple[float, ChartIndex] | None:
        try:
            raw = json.loads(self._path(region).read_text("utf-8"))
            return float(raw["fetchedAt"]), {int(k): v for k, v in raw["charts"].items()}
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _save_disk(self, region: str, fetched_at: float, index: ChartIndex) -> None:
        raw = {"fetchedAt": fetched_at, "charts": {str(k): v for k, v in index.items()}}
        try:
            _write_atomic(self._path(region), json.dumps(raw, ensure_ascii=False).encode("utf-8"))
        except OSError:
            logger.warning("Failed to save song index region=%s", region, exc_info=True)

    async def get(self, region: str, fetch: Fetch, needed: Iterable[int] = ()) -> ChartIndex:
        """지역의 chartId 색인을 돌려줍니다.

        캐시가 만료됐거나, needed 중 색인에 없는 chartId가 있고 캐시가 10분보다 오래됐으면
        곡 목록을 다시 받습니다. 다시 받다가 실패해도 이전 캐시가 있으면 그것을 씁니다.
        """
        lock = self._locks.setdefault(region, asyncio.Lock())
        async with lock:
            cached = self._memory.get(region) or self._load_disk(region)
            now = self._clock()
            if cached is not None:
                self._memory[region] = cached
                fetched_at, index = cached
                age = now - fetched_at
                missing = any(chart_id not in index for chart_id in needed)
                if age < SONGS_TTL and not (missing and age >= MISSING_REFRESH_AFTER):
                    return index
            try:
                body, limits = await fetch("/api/v1/songs", {"region": region})
            except maishift.MaishiftError:
                if cached is not None:
                    logger.warning("Song list refresh failed; using cached index region=%s", region, exc_info=True)
                    return cached[1]
                raise
            index = build_chart_index(body)
            logger.info("Fetched song list region=%s charts=%d remaining=%s",
                        region, len(index), limits.get("remaining"))
            self._memory[region] = (now, index)
            self._save_disk(region, now, index)
            return index


def _valid_image(data: bytes) -> bool:
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
        return True
    except Exception:
        return False


class JacketCache:
    def __init__(self, directory: Path | None = None, clock: Callable[[], float] = time.time) -> None:
        self._directory = directory
        self._clock = clock
        self._failed: dict[str, float] = {}

    def _path(self, url: str) -> Path:
        name = hashlib.sha1(url.encode("utf-8")).hexdigest()
        return (self._directory or cache_dir()) / "jackets" / f"{name}.img"

    async def _download(self, session: aiohttp.ClientSession, semaphore: asyncio.Semaphore,
                        url: str) -> bytes | None:
        async with semaphore:
            try:
                async with session.get(url) as response:
                    if response.status != 200:
                        logger.warning("Jacket download failed status=%s url=%s", response.status, url)
                        return None
                    if (response.content_length or 0) > JACKET_MAX_BYTES:
                        logger.warning("Jacket too large size=%s url=%s", response.content_length, url)
                        return None
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(64 * 1024):
                        data += chunk
                        if len(data) > JACKET_MAX_BYTES:
                            break
            except (aiohttp.ClientError, TimeoutError):
                logger.warning("Jacket download failed url=%s", url, exc_info=True)
                return None
        if len(data) > JACKET_MAX_BYTES or not _valid_image(data):
            logger.warning("Jacket rejected size=%d url=%s", len(data), url)
            return None
        return bytes(data)

    async def _get(self, session: aiohttp.ClientSession, semaphore: asyncio.Semaphore,
                   url: str) -> bytes | None:
        path = self._path(url)
        try:
            return path.read_bytes()
        except OSError:
            pass
        failed_at = self._failed.get(url)
        if failed_at is not None and self._clock() - failed_at < JACKET_RETRY_AFTER:
            return None
        data = await self._download(session, semaphore, url)
        if data is None:
            self._failed[url] = self._clock()
        else:
            self._failed.pop(url, None)
            try:
                _write_atomic(path, data)
            except OSError:
                logger.warning("Failed to save jacket url=%s", url, exc_info=True)
        return data

    async def get_many(self, urls: Iterable[str | None]) -> dict[str, bytes | None]:
        unique = list(dict.fromkeys(url for url in urls if url))
        if not unique:
            return {}
        semaphore = asyncio.Semaphore(JACKET_CONCURRENCY)
        timeout = aiohttp.ClientTimeout(total=JACKET_TIMEOUT)
        headers = {"User-Agent": maishift.USER_AGENT}
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            results = await asyncio.gather(*(self._get(session, semaphore, url) for url in unique))
        return dict(zip(unique, results))
