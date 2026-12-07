import email.message
import io
import json
import unittest
import urllib.error
from unittest.mock import patch

import maishift_check as mc


def http_error(status, code, message, retry_after=None):
    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    body = json.dumps({"error": {"code": code, "message": message}}).encode()
    return urllib.error.HTTPError("https://example.invalid", status, "err", headers, io.BytesIO(body))


def record(chart_id, title, rating, achievement=1005000, internal=134, accurate=True):
    return {"chartId": chart_id, "title": title, "type": "DX", "difficulty": "MASTER",
            "level": "13+", "internalLevel": internal, "achievement": achievement,
            "combo": "PLAYED", "sync": "PLAYED", "dxScore": 0, "dxScoreMax": 0,
            "rating": rating, "ratingAccurate": accurate}


class ErrorTests(unittest.TestCase):
    def run_with_error(self, err, argv):
        with patch.object(mc.urllib.request, "urlopen", side_effect=err), \
                patch.dict(mc.os.environ, {"MAISHIFT_API_KEY": "k"}), \
                patch("sys.stderr", new_callable=io.StringIO) as stderr:
            code = mc.main(argv)
        return code, stderr.getvalue()

    def test_404(self):
        code, out = self.run_with_error(http_error(404, "not_found", "No such player"), ["profile", "ghost"])
        self.assertEqual(code, 1)
        self.assertIn("'ghost' 핸들을 찾을 수 없습니다", out)
        self.assertIn("HTTP 404, not_found", out)

    def test_403_not_public(self):
        code, out = self.run_with_error(http_error(403, "not_public", "Private"), ["b50", "secret"])
        self.assertIn("'secret' 프로필이 비공개", out)

    def test_429_retry_after(self):
        code, out = self.run_with_error(http_error(429, "rate_limited", "Slow down", 7), ["versions"])
        self.assertIn("요청 한도를 초과했습니다. 7초 뒤에", out)

    def test_401(self):
        code, out = self.run_with_error(http_error(401, "invalid_api_key", "Bad key"), ["versions"])
        self.assertIn("API 키가 없거나 올바르지 않습니다", out)

    def test_missing_key(self):
        with patch.dict(mc.os.environ, {}, clear=True), patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(mc.main(["versions"]), 2)

    def test_handle_is_escaped(self):
        self.assertEqual(mc.profile_path("a/b c", "/records"), "/api/v1/profiles/a%2Fb%20c/records")


class FormatTests(unittest.TestCase):
    def test_b50_matches_chart_ids_in_best_order(self):
        data = {
            "handle": "me", "region": "intl", "version": 25, "syncedAt": "2026-12-01T00:00:00Z",
            "records": [record(1, "Old A", 300), record(2, "New A", 320),
                        record(3, "Old B", 310, accurate=False), record(4, "Unused", 100)],
            "best": {"new": [2], "old": [3, 1, 99]},
        }
        out = mc.format_b50(data)
        self.assertIn("[신곡 B15] 1곡, 합계 320", out)
        self.assertIn("[구곡 B35] 3곡, 합계 610", out)
        self.assertIn("B50 합계: 930", out)
        self.assertLess(out.index("Old B"), out.index("Old A"))
        self.assertIn("100.5000%", out)
        self.assertIn("13.4", out)
        self.assertIn("(추정 상수)", out)
        self.assertIn("records에 없는 chartId 99", out)
        self.assertNotIn("Unused", out)

    def test_profile(self):
        data = {"handle": "me", "region": "intl", "profile": {"name": "ＮＡＭＥ", "rating": 15000}}
        self.assertEqual(mc.format_profile(data), "ＮＡＭＥ (@me, intl) — 레이팅 15000")


if __name__ == "__main__":
    unittest.main()
