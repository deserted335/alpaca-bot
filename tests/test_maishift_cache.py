import asyncio
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
from PIL import Image

import maishift_cache as mcache
import maishift_check as mc

SONGS = {"region": "intl", "songs": [
    {"id": 10, "title": "A", "jacketUrl": "https://j/a.png",
     "charts": [{"id": 1, "difficulty": "MASTER"}, {"id": 2, "difficulty": "EXPERT"}]},
    {"id": 11, "title": "B", "jacketUrl": None, "charts": [{"id": 3, "difficulty": "MASTER"}]},
]}


class FakeFetch:
    def __init__(self, body=SONGS, error=None):
        self.calls = 0
        self.body = body
        self.error = error

    async def __call__(self, path, params=None):
        self.calls += 1
        assert path == "/api/v1/songs" and params == {"region": "intl"}
        if self.error:
            raise self.error
        return self.body, {"remaining": 100}


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def run(coro):
    return asyncio.run(coro)


class SongIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.clock = Clock()

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_and_ttl(self):
        fetch = FakeFetch()
        songs = mcache.SongIndex(self.dir, self.clock)
        index = run(songs.get("intl", fetch))
        self.assertEqual(index[2], {"songId": 10, "title": "A", "jacketUrl": "https://j/a.png"})
        self.assertIsNone(index[3]["jacketUrl"])
        self.clock.now += mcache.SONGS_TTL - 1
        run(songs.get("intl", fetch))
        self.assertEqual(fetch.calls, 1)
        self.clock.now += 2
        run(songs.get("intl", fetch))
        self.assertEqual(fetch.calls, 2)

    def test_reload_from_disk(self):
        run(mcache.SongIndex(self.dir, self.clock).get("intl", FakeFetch()))
        fetch = FakeFetch()
        index = run(mcache.SongIndex(self.dir, self.clock).get("intl", fetch))
        self.assertEqual(fetch.calls, 0)
        self.assertEqual(index[1]["title"], "A")

    def test_missing_chart_refetch_only_after_delay(self):
        fetch = FakeFetch()
        songs = mcache.SongIndex(self.dir, self.clock)
        run(songs.get("intl", fetch))
        run(songs.get("intl", fetch, needed=[1, 999]))
        self.assertEqual(fetch.calls, 1)
        self.clock.now += mcache.MISSING_REFRESH_AFTER
        run(songs.get("intl", fetch, needed=[1, 999]))
        self.assertEqual(fetch.calls, 2)

    def test_refresh_error_uses_stale_cache(self):
        songs = mcache.SongIndex(self.dir, self.clock)
        run(songs.get("intl", FakeFetch()))
        self.clock.now += mcache.SONGS_TTL + 1
        with self.assertLogs("alpaca_bot.maishift_cache", "WARNING"):
            index = run(songs.get("intl", FakeFetch(error=mc.MaishiftError(429, "rate_limited", "slow"))))
        self.assertIn(1, index)

    def test_error_without_cache_raises(self):
        songs = mcache.SongIndex(self.dir, self.clock)
        with self.assertRaises(mc.MaishiftError):
            run(songs.get("intl", FakeFetch(error=mc.MaishiftError(429, "rate_limited", "slow"))))


def png_bytes():
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (1, 2, 3)).save(out, "PNG")
    return out.getvalue()


class JacketCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = mcache.JacketCache(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_download_saves_and_reuses(self):
        good = png_bytes()
        responses = {"https://j/a.png": good, "https://j/bad.png": b"<html>nope</html>"}
        calls = []

        async def fake_download(session, semaphore, url):
            calls.append(url)
            data = responses[url]
            return data if mcache._valid_image(data) else None

        with patch.object(self.cache, "_download", side_effect=fake_download):
            result = run(self.cache.get_many(["https://j/a.png", None, "https://j/bad.png", "https://j/a.png"]))
            self.assertEqual(result, {"https://j/a.png": good, "https://j/bad.png": None})
            self.assertEqual(calls, ["https://j/a.png", "https://j/bad.png"])
            result = run(self.cache.get_many(["https://j/a.png"]))
        self.assertEqual(result["https://j/a.png"], good)
        self.assertEqual(calls, ["https://j/a.png", "https://j/bad.png"])
        self.assertEqual(len(list((Path(self.tmp.name) / "jackets").iterdir())), 1)

    def test_http_download(self):
        big = io.BytesIO()
        Image.frombytes("RGB", (300, 300), os.urandom(300 * 300 * 3)).save(big, "PNG")
        big = big.getvalue()  # 여러 청크로 나뉘어 도착하는 크기
        self.assertGreater(len(big), 200 * 1024)
        bodies = {"/big.png": big, "/huge.png": b"\x89PNG" + b"0" * (mcache.JACKET_MAX_BYTES + 1)}
        hits = []

        async def handler(request):
            hits.append(request.path)
            if request.path not in bodies:
                return web.Response(status=404)
            return web.Response(body=bodies[request.path], content_type="image/png")

        async def scenario():
            app = web.Application()
            app.router.add_get("/{name}", handler)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            urls = [f"http://127.0.0.1:{port}{name}" for name in ("/big.png", "/huge.png", "/missing.png")]
            try:
                with self.assertLogs("alpaca_bot.maishift_cache", "WARNING"):
                    first = await self.cache.get_many(urls)
                second = await self.cache.get_many(urls)
            finally:
                await runner.cleanup()
            return urls, first, second

        urls, first, second = run(scenario())
        self.assertEqual(first[urls[0]], big)
        self.assertIsNone(first[urls[1]])
        self.assertIsNone(first[urls[2]])
        self.assertEqual(second, first)
        self.assertEqual(sorted(hits), ["/big.png", "/huge.png", "/missing.png"])

    def test_no_urls(self):
        self.assertEqual(run(self.cache.get_many([None, ""])), {})


if __name__ == "__main__":
    unittest.main()
