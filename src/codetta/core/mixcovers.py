"""Mix covers: one look for every mix, in the page and in music apps.

Each cover is a colour field for the mix (sunny yellow in the morning, deep blue at night; a genre or
artist gets one of the genre tiles' colours), Codetta's logo in the top-left corner, the mix's name in
big letters, and a few covers from the mix laid on a slant in the bottom-right corner, as the genre
tiles do. Drawn with Pillow from the bundled Schibsted Grotesk, so it needs nothing from the internet.

``cover_key`` says when a cover has to be drawn again (another subject this week, other albums, a new
version of this file); ``render`` draws it. The web layer keeps the result on disk.
"""

from __future__ import annotations

import hashlib
import io
import random
from functools import cache
from pathlib import Path

VERSION = 1  # bump when the drawing changes: every cover is drawn again
MASTER = 1000  # px: drawn once at this size, scaled down for smaller requests
FONT = Path(__file__).resolve().parent.parent / "web" / "static" / "fonts" / "schibsted-grotesk.woff2"
LANG_DIR = FONT.parent.parent / "i18n"
TILES = 6  # covers taken from a mix (fewer are repeated)

# (top-left, bottom-right, glow): a field of colour with one soft swirl of the third.
PALETTES = {
    "morning": ("#ffc23a", "#ff7f1c", "#ffe58a"),
    "afternoon": ("#38b6e8", "#1f6fd1", "#8ae6cf"),
    "evening": ("#ff7a3d", "#b8306e", "#ffb45c"),
    "night": ("#1b2a72", "#070b26", "#4257c4"),
    "onrepeat": ("#ee3a6c", "#86206e", "#ff8a8a"),
    "rediscover": ("#7b5cff", "#35279f", "#c693ff"),
    "essentials": ("#14a593", "#0a524d", "#68dcc6"),
    "new": ("#ff4f7b", "#ff8a4c", "#ffc1d1"),
    "gems": ("#21a06c", "#0c4f46", "#e2c95e"),
    "discover": ("#00a3c4", "#173b8f", "#7ff0d8"),
    "daily": ("#f25c3c", "#8f2a5c", "#ffc08a"),
    "weekly": ("#5c7cfa", "#26307f", "#a5d8ff"),
    "monthly": ("#c2477f", "#4c1d5e", "#ff9ec4"),
    "yearly": ("#e0a526", "#7a3210", "#fff0a8"),
}
# Genre and artist mixes: the genre tiles' colours (Your music → Genres), picked by the subject.
TONES = ("#b4485c", "#c2643a", "#a07c1e", "#5a8a3a", "#2f8a74", "#2f7a9e", "#4a62b8", "#7354b0", "#9c4a9a", "#5b6472")

# The name in two parts, big and bold then light, as it reads on the cover (English; other languages
# show the whole translated name).
LINES = {
    "morning": ("Morning", "Mix"), "afternoon": ("Afternoon", "Mix"), "evening": ("Evening", "Mix"), "night": ("Night", "Mix"),
    "onrepeat": ("On Repeat", ""), "rediscover": ("Rediscover", ""), "essentials": ("Essentials", ""),
    "new": ("New", "in Your Library"), "gems": ("Forgotten", "Gems"),
    "discover": ("Discovery", ""), "daily": ("Daily", "Mix"), "weekly": ("Weekly", "Mix"), "monthly": ("Monthly", "Mix"),
}
MIX_WORD = "Mix"  # after a genre or an artist: "Hip hop / Mix"


def _rgb(hex_: str) -> tuple[int, int, int]:
    return tuple(int(hex_[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def _shade(rgb, f: float):
    """Lighter (f > 0, towards white) or darker (f < 0, towards black)."""
    return tuple(round(c + (255 - c) * f) if f > 0 else round(c * (1 + f)) for c in rgb)


def palette(mix_id: str, family: str, subject: str = "") -> tuple:
    """A mix's colours: its own, or (a genre, an artist, a mix of your own) picked by what it's about."""
    if mix_id in PALETTES:
        return tuple(_rgb(c) for c in PALETTES[mix_id])
    seed = int(hashlib.sha1(f"{family}:{subject.casefold()}".encode()).hexdigest()[:8], 16)
    tone = _rgb(TONES[seed % len(TONES)])
    return (_shade(tone, 0.12), _shade(tone, -0.45), _shade(tone, 0.45))


@cache
def _strings(lang: str) -> dict:
    import json

    if not lang or lang == "en" or not lang.isalpha():
        return {}
    try:
        return json.loads((LANG_DIR / f"{lang}.json").read_text(encoding="utf-8")).get("strings", {})
    except (OSError, ValueError):
        return {}


def lines(mix_id: str, name: str, subject: str = "", lang: str = "en") -> tuple[str, str]:
    """(bold, light) for the cover."""
    tr = _strings(lang)
    if subject:
        return subject, tr.get(MIX_WORD, MIX_WORD)
    if tr:
        return tr.get(name, name), ""
    return LINES.get(mix_id, (name, ""))


def cover_key(mix_id: str, family: str, subject: str, text: tuple[str, str], art: list[str]) -> str:
    """Changes whenever the cover would look different. ``art``: the covers' content hashes, in order."""
    raw = "\x1f".join([str(VERSION), mix_id, family, subject, *text, *art])
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


# ---- Drawing -------------------------------------------------------------------------------------------

def _font(size: int, weight: int):
    from PIL import ImageFont

    f = ImageFont.truetype(str(FONT), size)
    try:
        f.set_variation_by_axes([weight])
    except Exception:  # noqa: BLE001 - a build without variable fonts: the default weight
        pass
    return f


def covers_text(text: str) -> bool:
    """Whether the bundled font has every letter (it has Latin; Cyrillic, CJK… would come out as boxes)."""
    from PIL import Image, ImageDraw, ImageFont

    f = ImageFont.truetype(str(FONT), 40)

    def shape(ch: str) -> bytes:
        im = Image.new("L", (60, 60))
        ImageDraw.Draw(im).text((5, 5), ch, font=f, fill=255)
        return im.tobytes()

    missing = shape(chr(0xFFFF))  # a letter no font has: the "missing" box
    return all(ch.isspace() or shape(ch) != missing for ch in set(text))


def _wrap(draw, text: str, font, width: int) -> list[str]:
    out: list[str] = []
    for word in text.split():
        if out and draw.textlength(f"{out[-1]} {word}", font=font) <= width:
            out[-1] += f" {word}"
        else:
            out.append(word)
    return out or [""]


def _fit(draw, bold: str, light: str, width: int, start: int, smallest: int, max_lines: int = 3):
    """The biggest size where the name fits in ``max_lines`` lines (a word too long is cut short)."""
    size = start
    while True:
        fb, fl = _font(size, 800), _font(size, 400)
        head = _wrap(draw, bold, fb, width)
        tail = _wrap(draw, light, fl, width) if light else []
        widest = max(draw.textlength(x, font=fb) for x in head)
        if (len(head) + len(tail) <= max_lines and widest <= width) or size <= smallest:
            break
        size = max(smallest, int(size * 0.9))
    head = head[:max_lines]
    for i, line in enumerate(head):
        while draw.textlength(line, font=fb) > width and len(line) > 1:
            line = line[:-2] + "…"
        head[i] = line
    return size, fb, fl, head, tail[:max(0, max_lines - len(head))]


def _field(colours, seed: str, s: int):
    """The colour field: a diagonal gradient with soft swirls, drawn small and blown up (smooth, and fast)."""
    from PIL import Image, ImageDraw, ImageFilter

    a, b, glow = colours
    n = 64
    im = Image.new("RGB", (n, n))
    px = im.load()
    for y in range(n):
        for x in range(n):
            t = (x + y) / (2 * n - 2)
            px[x, y] = tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))
    r = random.Random(seed)
    d = ImageDraw.Draw(im, "RGBA")
    for colour, alpha in ((glow, 190), (_shade(a, 0.25), 150), (_shade(b, -0.2), 120)):
        cx, cy = r.uniform(0.1, 0.9) * n, r.uniform(0.05, 0.75) * n
        rx, ry = r.uniform(0.25, 0.45) * n, r.uniform(0.12, 0.3) * n
        d.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=(*colour, alpha))
    im = im.filter(ImageFilter.GaussianBlur(7))
    return im.resize((s, s), Image.Resampling.BICUBIC)


def _tile(data: bytes, t: int, radius: int):
    from PIL import Image, ImageDraw, ImageOps

    Image.MAX_IMAGE_PIXELS = 40_000_000
    with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP", "GIF")) as src:
        src.draft("RGB", (t, t))
        im = ImageOps.fit(src.convert("RGB"), (t, t), Image.Resampling.LANCZOS)
    mask = Image.new("L", (t, t), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, t - 1, t - 1), radius, fill=255)
    im.putalpha(mask)
    return im


def _mosaic(covers: list[bytes], s: int, top: int):
    """Covers in a slanted grid running off the bottom-right corner, below ``top`` (where the name
    ends), as a layer the size of the cover. None when there are no covers to show."""
    from PIL import Image, ImageFilter

    tiles = []
    t = int(s * 0.27)
    for data in covers:
        try:
            tiles.append(_tile(data, t, int(s * 0.02)))
        except Exception:  # noqa: BLE001 - a damaged cover is left out
            continue
    if not tiles:
        return None
    gap, n = int(s * 0.03), 4
    side = n * t + (n - 1) * gap
    grid = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    for row in range(n):
        for col in range(n):
            grid.alpha_composite(tiles[(row * 4 + col + row) % len(tiles)], (col * (t + gap), row * (t + gap)))
    grid = grid.rotate(-14, resample=Image.Resampling.BICUBIC, expand=True)
    layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    layer.paste(grid, (int(s * 0.04), top), grid)
    shadow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    shadow.putalpha(layer.getchannel("A").point(lambda v: v * 0.35).filter(ImageFilter.GaussianBlur(s * 0.018)))
    out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    out.alpha_composite(shadow, (0, int(s * 0.012)))
    out.alpha_composite(layer)
    return out


def render(mix_id: str, family: str, subject: str, text: tuple[str, str], covers: list[bytes], size: int = MASTER) -> bytes:
    """The cover as a JPEG, ``size`` px square."""
    from PIL import Image, ImageDraw, ImageFilter

    s = MASTER
    colours = palette(mix_id, family, subject or (text[0] if family == "custom" else ""))
    im = _field(colours, f"{mix_id}:{subject}", s).convert("RGBA")
    d = ImageDraw.Draw(im)
    white = (255, 255, 255, 255)

    # Codetta's logo: the app icon's "C" in a white square, and the name.
    m, box = int(s * 0.07), int(s * 0.085)
    d.rounded_rectangle((m, m, m + box, m + box), int(box * 0.22), fill=white)
    c = _font(int(box * 0.8), 900)
    d.text((m + box / 2, m + box / 2 + box * 0.03), "C", font=c, fill=(*_shade(colours[1], -0.1), 255), anchor="mm")
    d.text((m + box + int(s * 0.025), m + box / 2), "Codetta", font=_font(int(s * 0.062), 700), fill=white, anchor="lm")

    bold, light = text
    if not covers_text(bold + light):
        bold, light = LINES.get(mix_id, (family.title(), "Mix"))
    top = m + box + int(s * 0.06)
    size_, fb, fl, head, tail = _fit(d, bold, light, s - 2 * m, int(s * 0.15), int(s * 0.075))
    step = int(size_ * 1.02)
    words = Image.new("RGBA", (s, s), (0, 0, 0, 0))  # on a layer of its own, for a soft shadow behind it
    w = ImageDraw.Draw(words)
    y = top
    for line in head:
        w.text((m - size_ * 0.04, y), line, font=fb, fill=white, anchor="la")
        y += step
    for line in tail:
        w.text((m - size_ * 0.03, y), line, font=fl, fill=(255, 255, 255, 240), anchor="la")
        y += step
    shadow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    shadow.putalpha(words.getchannel("A").point(lambda v: v * 0.22).filter(ImageFilter.GaussianBlur(s * 0.012)))
    im.alpha_composite(shadow, (0, int(s * 0.004)))
    im.alpha_composite(words)

    if (layer := _mosaic(covers, s, max(int(s * 0.5), int(y + s * 0.03)))) is not None:
        im.alpha_composite(layer)

    out = im.convert("RGB")
    if size < s:
        out = out.resize((size, size), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=88, optimize=True, progressive=True)
    return buf.getvalue()


# ---- Kept on disk --------------------------------------------------------------------------------------

SIZES = (300, 600, MASTER)  # what's kept: a card, a page or a phone's player, the full cover
KEEP_DAYS = 21  # covers nobody has asked for in three weeks go (subjects rotate every week)


class CoverStore:
    """Drawn covers in ``mix-covers/`` in the config folder, at a few sizes, named by ``cover_key``."""

    def __init__(self, folder: Path) -> None:
        import threading

        self.folder = folder
        self._lock = threading.Lock()

    def get(self, key: str, size: int | None, draw) -> bytes:
        """The cover for ``key`` at the nearest kept size; ``draw()`` gives the full-size JPEG when
        there's none yet."""
        from codetta.core.atomicwrite import atomic_write
        from codetta.core.covers import resize

        size = next((x for x in SIZES if (size or MASTER) <= x), MASTER)
        target = self.folder / f"{key}-{size}.jpg"
        try:
            data = target.read_bytes()
            target.touch()
            return data
        except OSError:
            pass
        with self._lock:
            master = self.folder / f"{key}-{MASTER}.jpg"
            try:
                full = master.read_bytes()
            except OSError:
                full = draw()
                self._save(master, full, atomic_write)
                self._prune()
            data = (resize(full, size) or full) if size < MASTER else full
            if size < MASTER:
                self._save(target, data, atomic_write)
            return data

    def _save(self, path: Path, data: bytes, atomic_write) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            atomic_write(path, data)
        except OSError:  # a full or read-only config folder: the cover is drawn again next time
            pass

    def _prune(self) -> None:
        import time

        cutoff = time.time() - KEEP_DAYS * 86400
        try:
            for f in self.folder.glob("*.jpg"):
                if f.stat().st_mtime < cutoff:
                    f.unlink(missing_ok=True)
        except OSError:
            pass
