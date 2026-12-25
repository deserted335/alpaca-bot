"""Discord 서버별 설정(예: B50 기본 레이아웃)을 JSON 파일 하나에 보관합니다.

위치는 $BOT_DATA_DIR/guild_settings.json이며 로컬 기본값은 ./.data입니다.
"""

import asyncio
import json
import logging
import os
from pathlib import Path

from maishift_cache import _write_atomic

logger = logging.getLogger("alpaca_bot.guild_settings")

DEFAULT_DATA_DIR = "./.data"


def default_path() -> Path:
    return Path(os.getenv("BOT_DATA_DIR", DEFAULT_DATA_DIR)) / "guild_settings.json"


class GuildSettings:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path or default_path()
        self._lock = asyncio.Lock()
        self._data: dict[str, dict[str, str]] = self._load()

    def _load(self) -> dict[str, dict[str, str]]:
        try:
            raw = json.loads(self._path.read_text("utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            logger.warning("Guild settings unreadable; starting empty path=%s", self._path, exc_info=True)
            return {}
        if not isinstance(raw, dict):
            logger.warning("Guild settings malformed; starting empty path=%s", self._path)
            return {}
        return {str(k): v for k, v in raw.items() if isinstance(v, dict)}

    def get(self, guild_id: int | None, key: str) -> str | None:
        if guild_id is None:
            return None
        value = self._data.get(str(guild_id), {}).get(key)
        return value if isinstance(value, str) else None

    async def set(self, guild_id: int, key: str, value: str) -> None:
        async with self._lock:
            self._data.setdefault(str(guild_id), {})[key] = value
            payload = json.dumps(self._data, ensure_ascii=False, indent=2, sort_keys=True)
            await asyncio.to_thread(_write_atomic, self._path, payload.encode("utf-8"))
