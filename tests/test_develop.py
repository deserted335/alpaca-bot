import base64
import unittest

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import worker


def encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


class ParseAttachmentsTests(unittest.TestCase):
    def test_none_means_no_attachments(self):
        self.assertEqual(worker.parse_attachments(None), [])

    def test_decodes_and_sanitizes_names(self):
        files = worker.parse_attachments([
            {"filename": "../../etc/passwd", "data": encode(b"a")},
            {"filename": "스크린샷 1.png", "data": encode(b"b")},
            {"filename": "..", "data": encode(b"c")},
        ])
        self.assertEqual(files, [("1_passwd", b"a"), ("2_스크린샷_1.png", b"b"), ("3_attachment", b"c")])

    def test_rejects_invalid_input(self):
        for raw in ("x", [1], [{"filename": "a"}], [{"filename": "a", "data": "!!"}],
                    [{"filename": "a", "data": encode(b"a")}] * (worker.MAX_ATTACHMENTS + 1)):
            with self.assertRaises(ValueError):
                worker.parse_attachments(raw)

    def test_rejects_oversized(self):
        big = encode(b"0" * (worker.MAX_ATTACHMENT_BYTES + 1))
        with self.assertRaises(ValueError):
            worker.parse_attachments([{"filename": "big", "data": big}])
        half = encode(b"0" * (worker.MAX_TOTAL_ATTACHMENT_BYTES // 2 + 1))
        with self.assertRaises(ValueError):
            worker.parse_attachments([{"filename": "a", "data": half}, {"filename": "b", "data": half}])


class DevelopValidationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app = web.Application()
        app.router.add_post("/develop", worker.develop)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def test_bad_attachment_rejected(self):
        response = await self.client.post("/develop", json={"task": "test", "attachments": [{"filename": "a", "data": "!!"}]})
        self.assertEqual(response.status, 400)
        self.assertIn("첨부 파일", (await response.json())["message"])


if __name__ == "__main__":
    unittest.main()
