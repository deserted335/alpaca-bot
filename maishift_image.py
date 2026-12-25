"""maishift B50 기록을 카드 이미지로 그립니다. 네트워크를 쓰지 않습니다.

레이아웃은 LAYOUTS에 있습니다 (classic, gradient, band, focus).

로컬 미리보기 (재킷 없이):
    python maishift_image.py records.json songs.json out.png [레이아웃]
"""

import io
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"
FONT_FILES = {"regular": "NotoSansCJKjp-Regular.otf", "bold": "NotoSansCJKjp-Bold.otf"}

MARGIN = 24
GAP = 12
COLUMNS = 5
HEADER_H = 120
SECTION_H = 64          # 구역 제목 영역
SECTION_GAP = 44        # 신곡 블록과 구곡 블록 사이 여백 (가운데에 구분선)
FOOTER_H = 52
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
UNKNOWN_COLOR = (90, 90, 100)
COMBO_LABEL = {"FULL_COMBO": "FC", "FULL_COMBO_PLUS": "FC+", "ALL_PERFECT": "AP", "ALL_PERFECT_PLUS": "AP+"}
SYNC_LABEL = {"SYNC_PLAY": "SYNC", "FULL_SYNC": "FS", "FULL_SYNC_PLUS": "FS+",
              "FULL_SYNC_DX": "FDX", "FULL_SYNC_DX_PLUS": "FDX+"}
BADGE_COLOR = (255, 200, 80)
RANKS = [(1005000, "SSS+"), (1000000, "SSS"), (995000, "SS+"), (990000, "SS"), (980000, "S+"),
         (970000, "S"), (940000, "AAA"), (900000, "AA"), (800000, "A")]
SECTIONS = (("new", "신곡 B15"), ("old", "구곡 B35"))

WHITE = (255, 255, 255, 255)
BLACK = (0, 0, 0, 255)
GOLD = (255, 206, 84, 255)
SMALL = (200, 202, 215, 255)
DIVIDER = (60, 62, 78)
SECTION_ACCENT = {"신곡 B15": (80, 200, 255), "구곡 B35": (255, 140, 90)}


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


def _decode_jacket(data: bytes | None) -> Image.Image | None:
    if not data:
        return None
    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.convert("RGB")
    except Exception:
        return None


def _labels(record: dict) -> tuple[str, str, str, tuple[int, int, int]]:
    """(난이도·상수, DX/ST, 콤보·싱크 배지, 난이도 색)을 돌려줍니다."""
    short, color = DIFFICULTY_STYLE.get(record.get("difficulty"), ("?", UNKNOWN_COLOR))
    approx = "" if record.get("ratingAccurate", True) else "~"
    level = f"{short} {approx}{record['internalLevel'] / 10:.1f}"
    kind = "DX" if record.get("type") == "DX" else "ST"
    badges = " ".join(label for label in (COMBO_LABEL.get(record.get("combo")),
                                          SYNC_LABEL.get(record.get("sync"))) if label)
    return level, kind, badges, color


def _ink_on(color: tuple) -> tuple:
    r, g, b = color[:3]
    return BLACK if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else WHITE


# ---------------------------------------------------------------- classic

CLASSIC_W, CLASSIC_H = 320, 124
CLASSIC_JACKET = 104
PAD = 10


def _card_classic(rank: int, chart_id: int, record: dict | None, jacket: Image.Image | None) -> Image.Image:
    """재킷을 왼쪽에 작게 두고, 오른쪽에 레이팅을 크게 쓰는 카드입니다."""
    tile = Image.new("RGBA", (CLASSIC_W, CLASSIC_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(tile)
    color = _labels(record)[3] if record else SUBTEXT
    draw.rounded_rectangle((0, 0, CLASSIC_W - 1, CLASSIC_H - 1), radius=10, fill=CARD_BG)

    j = CLASSIC_JACKET
    jx = jy = PAD
    draw.rounded_rectangle((jx - 3, jy - 3, jx + j + 2, jy + j + 2), radius=6, fill=color)
    if jacket is not None:
        tile.paste(jacket.resize((j, j), Image.Resampling.LANCZOS), (jx, jy))
    else:
        draw.rectangle((jx, jy, jx + j - 1, jy + j - 1), fill=PLACEHOLDER)
        draw.text((jx + j / 2, jy + j / 2), "?", font=font("bold", 40), fill=SUBTEXT, anchor="mm")
    number = f"#{rank}"
    nfont = font("bold", 12)
    draw.rounded_rectangle((jx, jy, jx + nfont.getlength(number) + 10, jy + 18), radius=4, fill=(0, 0, 0))
    draw.text((jx + 5, jy + 9), number, font=nfont, fill=TEXT, anchor="lm")

    tx = jx + j + 14
    right = CLASSIC_W - PAD
    if record is None:
        draw.text((tx, 20), "기록 없음", font=font("bold", 16), fill=SUBTEXT)
        draw.text((tx, 46), f"chartId {chart_id}", font=font("regular", 12), fill=SUBTEXT)
        return tile

    level, kind, badges, _ = _labels(record)
    draw.text((tx, 7), truncate(record.get("title", ""), font("bold", 14), right - tx), font=font("bold", 14), fill=TEXT)
    draw.text((tx, 28), level, font=font("bold", 12), fill=color)
    draw.text((right, 28), kind, font=font("bold", 12), fill=SUBTEXT, anchor="ra")
    draw.text((tx - 2, CLASSIC_H - 10), str(record["rating"]), font=font("bold", 50), fill=WHITE, anchor="ls")
    achievement = record["achievement"]
    draw.text((right, CLASSIC_H - 46), f"{achievement / 10000:.4f}%", font=font("bold", 14), fill=TEXT, anchor="rs")
    draw.text((right, CLASSIC_H - 28), rank_label(achievement), font=font("bold", 13), fill=GOLD, anchor="rs")
    if badges:
        draw.text((right, CLASSIC_H - 10), badges, font=font("bold", 11), fill=SMALL, anchor="rs")
    return tile


# ---------------------------------------------------------------- 재킷 위 오버레이 (gradient, band, focus)

TILE = 240


def _chip(draw: ImageDraw.ImageDraw, x: float, y: float, text: str, fnt: ImageFont.FreeTypeFont,
          fill: tuple, right: bool = False, pad: int = 6, h: int = 22) -> float:
    """둥근 배지를 그리고 왼쪽 x를 돌려줍니다. right=True면 x가 오른쪽 끝입니다."""
    w = int(fnt.getlength(text)) + pad * 2
    if right:
        x -= w
    draw.rounded_rectangle((x, y, x + w, y + h), radius=6, fill=fill)
    draw.text((x + pad, y + h / 2), text, font=fnt, fill=_ink_on(fill), anchor="lm")
    return x


def _outlined(draw: ImageDraw.ImageDraw, xy: tuple, text: str, fnt: ImageFont.FreeTypeFont,
              fill: tuple = WHITE, anchor: str = "la", stroke: int = 2) -> None:
    draw.text(xy, text, font=fnt, fill=fill, anchor=anchor, stroke_width=stroke, stroke_fill=(0, 0, 0, 200))


def _jacket_tile(jacket: Image.Image | None, faint: bool = False) -> Image.Image:
    if jacket is not None:
        return jacket.convert("RGBA").resize((TILE, TILE), Image.Resampling.LANCZOS)
    tile = Image.new("RGBA", (TILE, TILE), (52, 54, 66, 255))
    draw = ImageDraw.Draw(tile)
    for i in range(-TILE, TILE, 18):
        draw.line((i, 0, i + TILE, TILE), fill=(60, 62, 76, 255), width=6)
    mark = (80, 82, 98, 255) if faint else (110, 112, 130, 255)
    draw.text((TILE / 2, TILE / 2 - 10), "?", font=font("bold", 72), fill=mark, anchor="mm")
    return tile


def _gradient(y0: int, alpha_bottom: int) -> Image.Image:
    layer = Image.new("RGBA", (TILE, TILE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for y in range(y0, TILE):
        t = (y - y0) / max(1, TILE - y0)
        draw.line((0, y, TILE, y), fill=(0, 0, 0, int(alpha_bottom * t ** 0.7)))
    return layer


def _finish(tile: Image.Image, border: tuple) -> Image.Image:
    """난이도 색 테두리를 두르고 모서리를 둥글게 깎습니다."""
    draw = ImageDraw.Draw(tile)
    draw.rounded_rectangle((1, 1, TILE - 2, TILE - 2), radius=12, outline=border[:3] + (255,), width=4)
    mask = Image.new("L", (TILE, TILE), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, TILE - 1, TILE - 1), radius=12, fill=255)
    tile.putalpha(mask)
    return tile


def _top_chips(draw: ImageDraw.ImageDraw, rank: int, record: dict | None) -> None:
    _chip(draw, 6, 6, f"#{rank}", font("bold", 12), (0, 0, 0, 190), pad=5, h=19)
    if record is not None:
        level, kind, _, color = _labels(record)
        x = _chip(draw, TILE - 6, 6, level, font("bold", 12), color + (255,), right=True, pad=5, h=19)
        _chip(draw, x - 3, 6, kind, font("bold", 11), (0, 0, 0, 190), right=True, pad=5, h=19)


def _bottom_block(draw: ImageDraw.ImageDraw, record: dict, outlined: bool) -> None:
    """아래쪽: 곡명(작게), 왼쪽에 큰 레이팅 숫자, 오른쪽에 달성률·랭크·배지(작게)."""
    _, _, badges, _ = _labels(record)
    s1, s2 = (2, 3) if outlined else (0, 0)
    _outlined(draw, (10, TILE - 84), truncate(record.get("title", ""), font("bold", 14), TILE - 20),
              font("bold", 14), stroke=s1)
    _outlined(draw, (8, TILE - 8), str(record["rating"]), font("bold", 58), WHITE, "ls", s2)
    _outlined(draw, (TILE - 10, TILE - 46), f"{record['achievement'] / 10000:.4f}%", font("bold", 15), WHITE, "rs", s1)
    _outlined(draw, (TILE - 10, TILE - 27), rank_label(record["achievement"]), font("bold", 14), GOLD, "rs", s1)
    if badges:
        _outlined(draw, (TILE - 10, TILE - 9), badges, font("bold", 12), SMALL, "rs", s1)


def _no_record(draw: ImageDraw.ImageDraw, chart_id: int, y: float) -> None:
    _outlined(draw, (TILE / 2, y), "기록 없음", font("bold", 18), anchor="mm")
    _outlined(draw, (TILE / 2, y + 24), f"chartId {chart_id}", font("regular", 12), (190, 190, 200, 255), "mm")


def _card_gradient(rank: int, chart_id: int, record: dict | None, jacket: Image.Image | None) -> Image.Image:
    """재킷 전체 위에 아래쪽 그라디언트를 깔고 정보를 올립니다."""
    tile = Image.alpha_composite(_jacket_tile(jacket), _gradient(int(TILE * 0.42), 240))
    draw = ImageDraw.Draw(tile)
    _top_chips(draw, rank, record)
    if record is None:
        _no_record(draw, chart_id, TILE - 44)
        return _finish(tile, UNKNOWN_COLOR)
    _bottom_block(draw, record, outlined=True)
    return _finish(tile, _labels(record)[3])


def _card_band(rank: int, chart_id: int, record: dict | None, jacket: Image.Image | None) -> Image.Image:
    """위에는 난이도 색 띠, 아래에는 어두운 패널을 두고 정보를 올립니다."""
    tile = _jacket_tile(jacket)
    color = UNKNOWN_COLOR if record is None else _labels(record)[3]
    layer = Image.new("RGBA", (TILE, TILE), (0, 0, 0, 0))
    layer_draw = ImageDraw.Draw(layer)
    layer_draw.rectangle((0, 0, TILE, 28), fill=color + (215,))
    layer_draw.rectangle((0, TILE - 92, TILE, TILE), fill=(10, 10, 14, 205))
    tile = Image.alpha_composite(tile, layer)
    draw = ImageDraw.Draw(tile)
    ink = _ink_on(color)
    draw.text((10, 14), f"#{rank}", font=font("bold", 13), fill=ink, anchor="lm")
    if record is None:
        _no_record(draw, chart_id, TILE - 56)
        return _finish(tile, color)
    level, kind, _, _ = _labels(record)
    draw.text((TILE / 2, 14), level, font=font("bold", 13), fill=ink, anchor="mm")
    draw.text((TILE - 10, 14), kind, font=font("bold", 12), fill=ink, anchor="rm")
    _bottom_block(draw, record, outlined=False)
    return _finish(tile, color)


def _card_focus(rank: int, chart_id: int, record: dict | None, jacket: Image.Image | None) -> Image.Image:
    """재킷 전체를 어둡게 하고 레이팅을 가운데에 아주 크게 씁니다."""
    tile = Image.alpha_composite(_jacket_tile(jacket, faint=True), Image.new("RGBA", (TILE, TILE), (0, 0, 0, 130)))
    draw = ImageDraw.Draw(tile)
    _top_chips(draw, rank, record)
    if record is None:
        _no_record(draw, chart_id, TILE / 2)
        return _finish(tile, UNKNOWN_COLOR)
    _, _, badges, color = _labels(record)
    _outlined(draw, (TILE / 2, 44), truncate(record.get("title", ""), font("bold", 14), TILE - 20),
              font("bold", 14), anchor="mm")
    _outlined(draw, (TILE / 2, TILE / 2 + 2), str(record["rating"]), font("bold", 84), WHITE, "mm", 4)
    line = f"{record['achievement'] / 10000:.4f}%  {rank_label(record['achievement'])}"
    _outlined(draw, (TILE / 2, TILE / 2 + 58), line, font("bold", 16), GOLD, "mm")
    if badges:
        _outlined(draw, (TILE / 2, TILE - 16), badges, font("bold", 12), SMALL, "mm")
    return _finish(tile, color)


# ---------------------------------------------------------------- 레이아웃 목록과 전체 그리기

@dataclass(frozen=True)
class Layout:
    label: str
    card_w: int
    card_h: int
    draw_card: Callable[[int, int, dict | None, Image.Image | None], Image.Image]

    @property
    def width(self) -> int:
        return MARGIN * 2 + COLUMNS * self.card_w + (COLUMNS - 1) * GAP


LAYOUTS: dict[str, Layout] = {
    "classic": Layout("기본 (재킷 작게)", CLASSIC_W, CLASSIC_H, _card_classic),
    "gradient": Layout("큰 재킷 · 하단 그라디언트", TILE, TILE, _card_gradient),
    "band": Layout("큰 재킷 · 상하 띠", TILE, TILE, _card_band),
    "focus": Layout("큰 재킷 · 큰 숫자", TILE, TILE, _card_focus),
}
DEFAULT_LAYOUT = "classic"


def image_size(layout: str, new_count: int, old_count: int) -> tuple[int, int]:
    spec = LAYOUTS[layout]
    height = HEADER_H + FOOTER_H + SECTION_GAP
    for count in (new_count, old_count):
        rows = _rows(count)
        height += SECTION_H + rows * spec.card_h + (rows - 1) * GAP
    return spec.width, height


def render_b50(data: dict, index: dict[int, dict], jackets: dict[str, bytes | None],
               layout: str = DEFAULT_LAYOUT) -> tuple[bytes, str]:
    """B50 이미지를 그려 (이미지 바이트, 확장자)를 돌려줍니다.

    index는 {chartId: {"jacketUrl", ...}}, jackets는 {jacketUrl: 이미지 바이트 또는 None}입니다.
    """
    if layout not in LAYOUTS:
        raise ValueError(f"알 수 없는 레이아웃: {layout}")
    spec = LAYOUTS[layout]
    sections = b50_sections(data)
    width, height = image_size(layout, len(sections[0][1]), len(sections[1][1]))
    canvas = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(canvas)

    total = sum(subtotal for _, _, subtotal in sections)
    synced = str(data.get("syncedAt") or "-").replace("T", " ")[:16]
    draw.text((MARGIN, 22), f"@{data.get('handle', '')}", font=font("bold", 40), fill=TEXT)
    draw.text((MARGIN, 78), f"{data.get('region')} · 버전 {data.get('version')} · 동기화 {synced}",
              font=font("regular", 18), fill=SUBTEXT)
    draw.text((width - MARGIN, 18), str(total), font=font("bold", 52), fill=TEXT, anchor="ra")
    draw.text((width - MARGIN, 82), " · ".join(f"{label.split()[0]} {sub}" for label, _, sub in sections),
              font=font("regular", 18), fill=SUBTEXT, anchor="ra")

    decoded: dict[str, Image.Image | None] = {}
    y = HEADER_H
    for n, (label, entries, subtotal) in enumerate(sections):
        if n:
            y += SECTION_GAP
            line_y = y - SECTION_GAP / 2
            draw.line((MARGIN, line_y, width - MARGIN, line_y), fill=DIVIDER, width=2)
        accent = SECTION_ACCENT.get(label, TEXT)
        title_font = font("bold", 26)
        draw.rounded_rectangle((MARGIN, y + 14, MARGIN + 6, y + 46), radius=3, fill=accent)
        draw.text((MARGIN + 18, y + 30), label, font=title_font, fill=accent, anchor="lm")
        draw.text((MARGIN + 34 + title_font.getlength(label), y + 32), f"{len(entries)}곡",
                  font=font("regular", 16), fill=SUBTEXT, anchor="lm")
        draw.text((width - MARGIN, y + 30), str(subtotal), font=title_font, fill=TEXT, anchor="rm")
        y += SECTION_H
        for i, (chart_id, record) in enumerate(entries):
            url = (index.get(chart_id) or {}).get("jacketUrl")
            if url not in decoded:
                decoded[url] = _decode_jacket(jackets.get(url)) if url else None
            tile = spec.draw_card(i + 1, chart_id, record, decoded[url])
            x = MARGIN + (i % COLUMNS) * (spec.card_w + GAP)
            cy = y + (i // COLUMNS) * (spec.card_h + GAP)
            canvas.paste(tile, (x, cy), tile)
        rows = _rows(len(entries))
        y += rows * spec.card_h + (rows - 1) * GAP
        if not entries:
            draw.text((MARGIN, y - spec.card_h / 2), "기록 없음", font=font("regular", 16), fill=SUBTEXT, anchor="lm")

    draw.text((width / 2, height - FOOTER_H / 2), ATTRIBUTION, font=font("regular", 14),
              fill=SUBTEXT, anchor="mm")

    out = io.BytesIO()
    canvas.save(out, "PNG")
    if out.tell() <= MAX_BYTES:
        return out.getvalue(), "png"
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=90)
    return out.getvalue(), "jpg"


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 4) or (len(argv) == 4 and argv[3] not in LAYOUTS):
        print(__doc__.strip(), file=sys.stderr)
        print("레이아웃: " + ", ".join(LAYOUTS), file=sys.stderr)
        return 2
    import json
    from maishift_cache import build_chart_index

    records = json.loads(Path(argv[0]).read_text("utf-8"))
    songs = json.loads(Path(argv[1]).read_text("utf-8"))
    layout = argv[3] if len(argv) == 4 else DEFAULT_LAYOUT
    image, ext = render_b50(records, build_chart_index(songs), {}, layout)
    out = Path(argv[2])
    out.write_bytes(image)
    print(f"{out} ({layout}, {ext}, {len(image)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
