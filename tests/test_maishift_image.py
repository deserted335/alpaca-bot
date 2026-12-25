import io
import unittest

from PIL import Image

import maishift_image as mi


def record(chart_id, rating=300, achievement=1005000, accurate=True):
    return {"chartId": chart_id, "title": f"曲 {chart_id} 아주 긴 제목 테스트 Long Title", "type": "DX",
            "difficulty": "MASTER", "level": "13+", "internalLevel": 134, "achievement": achievement,
            "combo": "ALL_PERFECT", "sync": "FULL_SYNC_DX", "dxScore": 0, "dxScoreMax": 0,
            "rating": rating, "ratingAccurate": accurate}


def jacket_bytes(color):
    out = io.BytesIO()
    Image.new("RGB", (200, 200), color).save(out, "PNG")
    return out.getvalue()


def size_for(layout, rows_new, rows_old):
    spec = mi.LAYOUTS[layout]
    rows = lambda n: n * spec.card_h + (n - 1) * mi.GAP
    width = 2 * mi.MARGIN + mi.COLUMNS * spec.card_w + (mi.COLUMNS - 1) * mi.GAP
    return width, mi.HEADER_H + mi.FOOTER_H + 2 * mi.SECTION_H + mi.SECTION_GAP + rows(rows_new) + rows(rows_old)


class RenderTests(unittest.TestCase):
    def test_full_b50_with_some_jackets(self):
        records = [record(i, accurate=i % 3 != 0) for i in range(1, 51)]
        index = {i: {"jacketUrl": f"https://j/{i}"} for i in range(1, 51) if i % 2}
        jackets = {f"https://j/{i}": jacket_bytes((i * 5, 100, 150)) for i in range(1, 51, 4)}
        jackets["https://j/3"] = b"not an image"
        data = {"handle": "me", "region": "intl", "version": 25, "syncedAt": "2026-12-01T00:00:00Z",
                "records": records, "best": {"new": list(range(1, 16)), "old": list(range(16, 51))}}
        for layout in mi.LAYOUTS:
            with self.subTest(layout=layout):
                image, ext = mi.render_b50(data, index, jackets, layout)
                self.assertEqual(ext, "png")
                with Image.open(io.BytesIO(image)) as img:
                    self.assertEqual(img.format, "PNG")
                    self.assertEqual(img.size, size_for(layout, 3, 7))
                    self.assertEqual(img.size, mi.image_size(layout, 15, 35))

    def test_default_layout_is_classic(self):
        data = {"handle": "me", "records": [record(1)], "best": {"new": [1], "old": []}}
        self.assertEqual(mi.render_b50(data, {}, {}), mi.render_b50(data, {}, {}, "classic"))

    def test_missing_chart_and_empty_new(self):
        data = {"handle": "me", "records": [record(1)], "best": {"new": [], "old": [1, 99]}}
        for layout in mi.LAYOUTS:
            with self.subTest(layout=layout):
                image, _ = mi.render_b50(data, {}, {}, layout)
                with Image.open(io.BytesIO(image)) as img:
                    self.assertEqual(img.size, size_for(layout, 1, 1))

    def test_unknown_layout(self):
        with self.assertRaises(ValueError):
            mi.render_b50({"records": [], "best": {}}, {}, {}, "nope")

    def test_sections(self):
        data = {"records": [record(1, 300), record(2, 320)], "best": {"new": [2], "old": [1, 99]}}
        (new_label, new, new_sum), (old_label, old, old_sum) = mi.b50_sections(data)
        self.assertEqual((new_label, new_sum, old_label, old_sum), ("신곡 B15", 320, "구곡 B35", 300))
        self.assertEqual([cid for cid, _ in old], [1, 99])
        self.assertIsNone(old[1][1])


class HelperTests(unittest.TestCase):
    def test_rank_boundaries(self):
        cases = {1010000: "SSS+", 1005000: "SSS+", 1004999: "SSS", 1000000: "SSS", 995000: "SS+",
                 990000: "SS", 980000: "S+", 970000: "S", 940000: "AAA", 900000: "AA",
                 800000: "A", 799999: "B"}
        for achievement, label in cases.items():
            self.assertEqual(mi.rank_label(achievement), label, achievement)

    def test_truncate(self):
        fnt = mi.font("regular", 16)
        self.assertEqual(mi.truncate("short", fnt, 500), "short")
        cut = mi.truncate("とても長いタイトル" * 5, fnt, 120)
        self.assertTrue(cut.endswith("…"))
        self.assertLessEqual(fnt.getlength(cut), 120)


if __name__ == "__main__":
    unittest.main()
