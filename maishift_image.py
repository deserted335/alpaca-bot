"""maishift B50 기록을 카드 이미지로 그립니다. 네트워크를 쓰지 않습니다.

로컬 미리보기 (재킷 없이):
    python maishift_image.py records.json songs.json out.png
"""

import io
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"
FONT_FILES = {"regular": "NotoSansCJKjp-Regular.otf", "bold": "NotoSansCJKjp-Bold.otf"}

MARGIN = 24
GAP = 12
COLUMNS = 5
CARD_W, CARD_H = 320, 124
JACKET = 104
PAD = 10
HEADER_H = 120
SECTION_H = 48
FOOTER_H = 52
WIDTH = MARGIN * 2 + COLUMNS * CARD_W + (COLUMNS - 1) * GAP
MAX_BYTES = 8 * 1024 * 1024

BG = (24, 25, 32)
CARD_BG = (40, 42, 54)
TEXT = (238, 238, 244)
SUBTEXT = (160, 163, 180)
PLACEHOLDER = (70, 72, 86)
ATTRIBUTION = "Data: maishift (maimai.shiftpsh.com) · SEGA와 무관한 비공식 앱 · alpaca-bot"

DIFFICULTY_STYLE = {
    "BASIC": ("BAS", (69, 193, 36)),
    "ADVANCED": ("ADV", (240, 180, 0)),
    "EXPERT": ("EXP", (255, 90, 110)),
    "MASTER": ("MAS", (166, 91, 255)),
    "RE_MASTER": ("Re:M", (222, 196, 255)),
}
COMBO_LABEL = {"FULL_COMBO": "FC", "FULL_COMBO_PLUS": "FC+", "ALL_PERFECT": "AP", "ALL_PERFECT_PLUS": "AP+"}
SYNC_LABEL = {"SYNC_PLAY": "SYNC", "FULL_SYNC": "FS", "FULL_SYNC_PLUS": "FS+",
              "FULL_SYNC_DX": "FDX", "FULL_SYNC_DX_PLUS": "FDX+"}
BADGE_COLOR = (255, 200, 80)
RANKS = [(1005000, "SSS+"), (1000000, "SSS"), (995000, "SS+"), (990000, "SS"), (980000, "S+"),
         (970000, "S"), (940000, "AAA"), (900000, "AA"), (800000, "A")]
SECTIONS = (("new", "신곡 B15"), ("old", "구곡 B35"))


@lru_cache(maxsize=None)
def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / FONT_FILES[weight]), size)


def rank_label(achievement: int) -> str:
    """achievement(×10000)에 맞는 랭크 이름을 돌려줍니다."""
    for threshold, label in RANKS:
        if achievement >= threshold:
            return label
    return "B"


def truncate(text: str, fnt: ImageFont.FreeTypeFont, width: int) -> str:
    """폭을 넘으면 끝을 '…'로 줄입니다."""
    if fnt.getlength(text) <= width:
        return text
    while text and fnt.getlength(text + "…") > width:
        text = text[:-1]
    return text + "…"


def b50_sections(data: dict) -> list[tuple[str, list[tuple[int, dict | None]], int]]:
    """[(구역 이름, [(chartId, 기록 또는 None)], 소계)]를 best 순서대로 돌려줍니다."""
    by_chart = {record["chartId"]: record for record in data.get("records", [])}
    best = data.get("best", {})
    sections = []
    for key, label in SECTIONS:
        entries = [(chart_id, by_chart.get(chart_id)) for chart_id in best.get(key, [])]
        subtotal = sum(record["rating"] for _, record in entries if record)
        sections.append((label, entries, subtotal))
    return sections


def _rows(count: int) -> int:
    return max(1, (count + COLUMNS - 1) // COLUMNS)


def _jacket_image(data: bytes | None) -> Image.Image | None:
    if not data:
        return None
    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.convert("RGB").resize((JACKET, JACKET), Image.Resampling.LANCZOS)
    except Exception:
        return None


def _draw_card(canvas: Image.Image, x: int, y: int, rank: int, chart_id: int,
               record: dict | None, jacket: Image.Image | None) -> None:
    draw = ImageDraw.Draw(canvas)
    difficulty = record.get("difficulty") if record else None
    short, color = DIFFICULTY_STYLE.get(difficulty, ("?", SUBTEXT))
    draw.rounded_rectangle((x, y, x + CARD_W - 1, y + CARD_H - 1), radius=10, fill=CARD_BG)

    jx, jy = x + PAD, y + PAD
    draw.rounded_rectangle((jx - 3, jy - 3, jx + JACKET + 2, jy + JACKET + 2), radius=6, fill=color)
    if jacket is not None:
        canvas.paste(jacket, (jx, jy))
    else:
        draw.rectangle((jx, jy, jx + JACKET - 1, jy + JACKET - 1), fill=PLACEHOLDER)
        draw.text((jx + JACKET / 2, jy + JACKET / 2), "?", font=font("bold", 40), fill=SUBTEXT, anchor="mm")
    number = f"#{rank}"
    nfont = font("bold", 13)
    nw = int(nfont.getlength(number))
    draw.rounded_rectangle((jx, jy, jx + nw + 10, jy + 20), radius=4, fill=(0, 0, 0))
    draw.text((jx + 5, jy + 10), number, font=nfont, fill=TEXT, anchor="lm")

    tx = jx + JACKET + 14
    tw = x + CARD_W - PAD - tx
    if record is None:
        draw.text((tx, y + 20), "기록 없음", font=font("bold", 17), fill=SUBTEXT)
        draw.text((tx, y + 48), f"chartId {chart_id}", font=font("regular", 13), fill=SUBTEXT)
        return

    draw.text((tx, y + 8), truncate(record.get("title", ""), font("bold", 17), tw),
              font=font("bold", 17), fill=TEXT)
    level = record["internalLevel"] / 10
    approx = "" if record.get("ratingAccurate", True) else "~"
    kind = "DX" if record.get("type") == "DX" else "ST"
    info_font = font("bold", 13)
    draw.text((tx, y + 38), f"{short} {approx}{level:.1f}", font=info_font, fill=color)
    draw.text((x + CARD_W - PAD, y + 38), kind, font=info_font, fill=SUBTEXT, anchor="ra")

    achievement = record["achievement"]
    draw.text((tx, y + 56), f"{achievement / 10000:.4f}%", font=font("bold", 22), fill=TEXT)
    draw.text((x + CARD_W - PAD, y + 62), rank_label(achievement), font=font("bold", 15),
              fill=BADGE_COLOR, anchor="ra")

    draw.text((tx, y + 92), f"Rating {record['rating']}", font=font("regular", 14), fill=SUBTEXT)
    badges = " ".join(label for label in (COMBO_LABEL.get(record.get("combo")),
                                          SYNC_LABEL.get(record.get("sync"))) if label)
    if badges:
        draw.text((x + CARD_W - PAD, y + 93), badges, font=font("bold", 13), fill=BADGE_COLOR, anchor="ra")


def render_b50(data: dict, index: dict[int, dict], jackets: dict[str, bytes | None]) -> tuple[bytes, str]:
    """B50 이미지를 그려 (이미지 바이트, 확장자)를 돌려줍니다.

    index는 {chartId: {"jacketUrl", ...}}, jackets는 {jacketUrl: 이미지 바이트 또는 None}입니다.
    """
    sections = b50_sections(data)
    height = HEADER_H + FOOTER_H
    for _, entries, _ in sections:
        rows = _rows(len(entries))
        height += SECTION_H + rows * CARD_H + (rows - 1) * GAP
    canvas = Image.new("RGB", (WIDTH, height), BG)
    draw = ImageDraw.Draw(canvas)

    total = sum(subtotal for _, _, subtotal in sections)
    synced = str(data.get("syncedAt") or "-").replace("T", " ")[:16]
    draw.text((MARGIN, 22), f"@{data.get('handle', '')}", font=font("bold", 40), fill=TEXT)
    draw.text((MARGIN, 78), f"{data.get('region')} · 버전 {data.get('version')} · 동기화 {synced}",
              font=font("regular", 18), fill=SUBTEXT)
    draw.text((WIDTH - MARGIN, 22), f"B50 {total}", font=font("bold", 40), fill=TEXT, anchor="ra")
    draw.text((WIDTH - MARGIN, 78), " · ".join(f"{label.split()[0]} {sub}" for label, _, sub in sections),
              font=font("regular", 18), fill=SUBTEXT, anchor="ra")

    decoded: dict[str, Image.Image | None] = {}
    y = HEADER_H
    for label, entries, subtotal in sections:
        draw.text((MARGIN, y + 10), f"{label}  ·  {len(entries)}곡  ·  합계 {subtotal}",
                  font=font("bold", 20), fill=TEXT)
        y += SECTION_H
        for i, (chart_id, record) in enumerate(entries):
            url = (index.get(chart_id) or {}).get("jacketUrl")
            if url not in decoded:
                decoded[url] = _jacket_image(jackets.get(url)) if url else None
            x = MARGIN + (i % COLUMNS) * (CARD_W + GAP)
            cy = y + (i // COLUMNS) * (CARD_H + GAP)
            _draw_card(canvas, x, cy, i + 1, chart_id, record, decoded[url])
        rows = _rows(len(entries))
        y += rows * CARD_H + (rows - 1) * GAP
        if not entries:
            draw.text((MARGIN, y - CARD_H / 2), "기록 없음", font=font("regular", 16), fill=SUBTEXT, anchor="lm")

    draw.text((WIDTH / 2, height - FOOTER_H / 2), ATTRIBUTION, font=font("regular", 14),
              fill=SUBTEXT, anchor="mm")

    out = io.BytesIO()
    canvas.save(out, "PNG")
    if out.tell() <= MAX_BYTES:
        return out.getvalue(), "png"
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=90)
    return out.getvalue(), "jpg"


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    import json
    from maishift_cache import build_chart_index

    records = json.loads(Path(argv[0]).read_text("utf-8"))
    songs = json.loads(Path(argv[1]).read_text("utf-8"))
    image, ext = render_b50(records, build_chart_index(songs), {})
    out = Path(argv[2])
    out.write_bytes(image)
    print(f"{out} ({ext}, {len(image)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
