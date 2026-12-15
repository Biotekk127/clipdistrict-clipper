"""Title, ranking-list and rank-badge graphics (transparent PNGs) in the styles trending on Shorts.

Drawn with Pillow using bundled open-source fonts (SIL OFL): Luckiest Guy, Anton, Montserrat Black.
Emoji are Microsoft's Fluent 3D emoji (MIT, bundled in app/emoji3d, close to modern iPhone emoji) when the
emoji is in the bundled set, otherwise the system's Noto Color Emoji font.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).parent / "fonts"
EMOJI3D = Path(__file__).parent / "emoji3d"
FONT_FILES = {"lucky": "LuckiestGuy-Regular.ttf", "anton": "Anton-Regular.ttf", "mont": "Montserrat-Black.ttf"}
EMOJI_PATHS = ["/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", "/usr/share/fonts/noto/NotoColorEmoji.ttf",
               "/System/Library/Fonts/Apple Color Emoji.ttc"]
WHITE, YELLOW, GREEN, RED, BLACK = "#FFFFFF", "#FFE11A", "#3EE04C", "#FF3B3B", "#000000"
TITLE_CYCLE = [WHITE, YELLOW, GREEN, WHITE, YELLOW, RED]
RANK_COLOURS = ["#FF3B3B", "#FF8A1A", "#FFE11A", "#3EE04C", "#22D3EE", "#3B82F6", "#A855F7", "#EC4899",
                "#FFFFFF", "#F97316", "#84CC16", "#14B8A6", "#F43F5E", "#EAB308", "#8B5CF6"]
EMOJI_RE = re.compile("([\U0001F000-\U0001FAFF☀-➿⬀-⯿⌀-⏿][️‍"
                      "\U0001F3FB-\U0001F3FF\U0001F000-\U0001FAFF☀-➿]*)")


@lru_cache(maxsize=64)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / FONT_FILES[kind]), size)


@lru_cache(maxsize=1)
def emoji_font():
    for p in EMOJI_PATHS:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, 109)
            except OSError:
                continue
    return None


def emoji_key(ch: str) -> str:
    return "-".join(f"{ord(c):x}" for c in ch if ord(c) != 0xFE0F)


@lru_cache(maxsize=256)
def emoji_image(ch: str, size: int) -> Image.Image | None:
    f3d = EMOJI3D / f"{emoji_key(ch)}.png"
    if not f3d.exists():  # skin tones etc.: try the base emoji
        f3d = EMOJI3D / f"{emoji_key(ch[0])}.png" if ch else f3d
    if f3d.exists():
        im = Image.open(f3d).convert("RGBA")
        box = im.getbbox()
        if box:
            im = im.crop(box)
            scale = size / max(1, im.height)
            return im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
    ef = emoji_font()
    if ef is None:
        return None
    im = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
    try:
        ImageDraw.Draw(im).text((10, 10), ch, font=ef, embedded_color=True)
    except Exception:
        return None
    box = im.getbbox()
    if not box:
        return None
    im = im.crop(box)
    scale = size / max(1, im.height)
    return im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)


ONE_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF]"
                       "(?:[\uFE0F\U0001F3FB-\U0001F3FF]|\u200D[\U0001F000-\U0001FAFF\u2600-\u27BF]\uFE0F?)*")


def _runs(text: str) -> list[tuple[str, bool]]:
    """Split into (text, is_emoji) pieces, one piece per emoji."""
    out = []
    for part in EMOJI_RE.split(text):
        if not part:
            continue
        if EMOJI_RE.fullmatch(part):
            out += [(e, True) for e in ONE_EMOJI.findall(part)] or [(part, True)]
        else:
            out.append((part, False))
    return out


def _word_width(word: str, f: ImageFont.FreeTypeFont, stroke: int) -> int:
    w = 0
    for part, is_emoji in _runs(word):
        if is_emoji:
            w += int(f.size * 1.05)
        else:
            w += int(f.getlength(part)) + stroke
    return w


def _draw_word(img: Image.Image, x: int, y: int, word: str, f: ImageFont.FreeTypeFont, fill: str,
               stroke: int, stroke_fill: str = BLACK) -> None:
    d = ImageDraw.Draw(img)
    for part, is_emoji in _runs(word):
        if is_emoji:
            em = emoji_image(part, int(f.size * 0.95))
            if em:
                img.alpha_composite(em, (x, y + int(f.size * 0.05)))
            x += int(f.size * 1.05)
        else:
            d.text((x, y), part, font=f, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill)
            x += int(f.getlength(part)) + stroke


def parse_marked(text: str) -> list[tuple[str, bool]]:
    """'Ranking *best* moments' -> [('Ranking', False), ('best', True), ('moments', False)].
    Stars can sit next to punctuation ('“*No* way'), and can span several words ('*so funny*')."""
    words, on = [], False
    for raw in text.split():
        if "*" not in raw:
            words.append((raw, on))
            continue
        pieces = raw.split("*")
        hl = False
        for k, piece in enumerate(pieces):
            if k:
                on = not on
            if piece.strip() and on:
                hl = True
        clean = raw.replace("*", "")
        if clean:
            words.append((clean, hl or on))
    return words


def _wrap(words: list, f, stroke: int, max_w: int, space: int) -> list[list]:
    lines, cur, cur_w = [], [], 0
    for item in words:
        w = _word_width(item[0], f, stroke)
        if cur and cur_w + space + w > max_w:
            lines.append(cur)
            cur, cur_w = [], 0
        cur.append(item)
        cur_w += (space if len(cur) > 1 else 0) + w
    if cur:
        lines.append(cur)
    return lines


def title_png(text: str, out: Path, style: str = "pop", width: int = 1080, subtitle: str | None = None,
              uppercase: bool = True) -> tuple[int, int]:
    """Headline graphic. style 'pop': big multi-coloured outlined words. 'bar': black text on a white bar.
    Words wrapped in *asterisks* are highlighted. Returns (width, height)."""
    text = re.sub(r"\s+", " ", text or "").strip()[:140]
    marked = parse_marked(text.upper() if uppercase and style == "pop" else text)
    has_marks = any(m for _, m in marked)
    max_w = width - 80
    if style == "bar":
        f, stroke, colour_for = None, 0, None
        for size in (76, 68, 60, 54, 48):
            f = font("mont", size)
            lines = _wrap(marked, f, 0, max_w - 40, int(size * 0.28))
            if len(lines) <= 3:
                break
        line_h = int(f.size * 1.22)
        h = line_h * len(lines) + 70
        img = Image.new("RGBA", (width, h), (255, 255, 255, 255))
        y = 35
        for line in lines:
            space = int(f.size * 0.28)
            lw = sum(_word_width(w, f, 0) for w, _ in line) + space * (len(line) - 1)
            x = (width - lw) // 2
            for w, hl in line:
                _draw_word(img, x, y, w, f, "#E11D2E" if hl else BLACK, 0)
                x += _word_width(w, f, 0) + space
            y += line_h
        img.save(out)
        return width, h

    for size in (104, 94, 84, 76, 68, 60):
        f = font("lucky", size)
        stroke = max(4, size // 11)
        lines = _wrap(marked, f, stroke, max_w, int(size * 0.3))
        if len(lines) <= 3:
            break
    line_h = int(f.size * 1.08)
    sub_lines = []
    sf = font("lucky", max(40, int(f.size * 0.52)))
    if subtitle:
        sub_lines = _wrap(parse_marked(subtitle.upper() if uppercase else subtitle), sf, 4, max_w, 14)[:2]
    h = line_h * len(lines) + int(sf.size * 1.15) * len(sub_lines) + stroke * 4 + 20
    img = Image.new("RGBA", (width, h), (0, 0, 0, 0))
    y, k = 10, 0
    for line in lines:
        space = int(f.size * 0.3)
        lw = sum(_word_width(w, f, stroke) for w, _ in line) + space * (len(line) - 1)
        x = (width - lw) // 2
        for w, hl in line:
            colour = YELLOW if hl else (WHITE if has_marks else TITLE_CYCLE[k % len(TITLE_CYCLE)])
            _draw_word(img, x, y, w, f, colour, stroke)
            x += _word_width(w, f, stroke) + space
            k += 1
        y += line_h
    for line in sub_lines:
        lw = sum(_word_width(w, sf, 4) for w, _ in line) + 14 * (len(line) - 1)
        x = (width - lw) // 2
        for w, hl in line:
            _draw_word(img, x, y, w, sf, WHITE if hl else YELLOW, 4)
            x += _word_width(w, sf, 4) + 14
        y += int(sf.size * 1.15)
    img.save(out)
    return width, h


def rank_list_png(n: int, labels: dict[int, str], current: int | None, out: Path,
                  width: int = 760, height: int = 1000) -> tuple[int, int]:
    """Numbered list '1. 2. 3. ...' down the left; labels appear as each rank is revealed."""
    row_h = min(110, height // max(1, n))
    nf = font("lucky", int(row_h * 0.78))
    lf = font("anton", int(row_h * 0.52))
    img = Image.new("RGBA", (width, row_h * n + 10), (0, 0, 0, 0))
    for i in range(1, n + 1):
        y = (i - 1) * row_h
        _draw_word(img, 0, y, f"{i}.", nf, RANK_COLOURS[(i - 1) % len(RANK_COLOURS)], max(3, row_h // 18))
        label = labels.get(i)
        if label:
            label = re.sub(r"\s+", " ", label).strip().upper()
            num_w = int(nf.getlength("10.")) + 18
            while lf.getlength(label) > width - num_w - 20 and len(label) > 4:
                label = label[:-2].rstrip() + "…"
            _draw_word(img, num_w, y + int(row_h * 0.18), label, lf, YELLOW if i == current else WHITE,
                       max(3, row_h // 20))
    img.save(out)
    return img.size


def badge_png(rank: int, out: Path) -> tuple[int, int]:
    """Big '#3' that pops up at the start of each ranked clip."""
    f = font("lucky", 300)
    text = f"#{rank}"
    stroke = 22
    w = int(f.getlength(text)) + stroke * 2 + 20
    img = Image.new("RGBA", (w, 380), (0, 0, 0, 0))
    _draw_word(img, stroke + 10, 30, text, f, YELLOW if rank == 1 else WHITE, stroke)
    img.save(out)
    return img.size


def emoji_png(text: str, out: Path, size: int = 150) -> tuple[int, int] | None:
    """Colour emoji as a transparent PNG (for captions: the subtitle renderer can't draw colour emoji)."""
    ims = [emoji_image(part, size) for part, is_emoji in _runs(text) if is_emoji]
    ims = [im for im in ims if im is not None][:4]
    if not ims:
        return None
    gap = size // 10
    w = sum(im.width for im in ims) + gap * (len(ims) - 1)
    img = Image.new("RGBA", (w, size), (0, 0, 0, 0))
    x = 0
    for im in ims:
        img.alpha_composite(im, (x, (size - im.height) // 2))
        x += im.width + gap
    img.save(out)
    return img.size


def pill_png(text: str, out: Path, size: int = 64, fill: str = "#FFFFFF", ink: str = BLACK,
             max_w: int = 1000) -> tuple[int, int]:
    """Rounded label like 'Part 2 🎬' or 'Part 3 on my page 👉' (bold, high contrast, phone-app look)."""
    words = text.split(" ")

    def text_w(f: ImageFont.FreeTypeFont, size: int) -> int:  # exactly as drawn below
        return sum(_word_width(wd, f, 0) for wd in words) + int(size * 0.3) * (len(words) - 1)
    f = font("mont", size)
    while text_w(f, size) + 2 * int(size * 0.55) > max_w and size > 28:
        size -= 4
        f = font("mont", size)
    pad_x, pad_y = int(size * 0.55), int(size * 0.32)
    tw = text_w(f, size)
    w, h = tw + pad_x * 2, int(size * 1.25) + pad_y * 2
    img = Image.new("RGBA", (w + 16, h + 16), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((10, 12, w + 10, h + 12), radius=h // 2, fill=(0, 0, 0, 90))   # soft shadow
    d.rounded_rectangle((6, 6, w + 6, h + 6), radius=h // 2, fill=fill)
    x = 6 + pad_x
    for word in words:
        _draw_word(img, x, 6 + pad_y, word, f, ink, 0)
        x += _word_width(word, f, 0) + int(size * 0.3)
    img.save(out)
    return img.size
