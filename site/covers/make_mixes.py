"""Four mix covers for the website's Listen scene, drawn by Codetta's own core/mixcovers.py from the
site's invented album covers (so nothing here is real artwork either).

Run from the repo root: uv run python site/covers/make_mixes.py"""
import io
from pathlib import Path

from PIL import Image

from codetta.core import mixcovers

HERE = Path(__file__).resolve().parent
MIXES = [("morning", "time", "", ["coastline", "sunday-static", "slow-bloom", "fieldwork"]),
         ("evening", "time", "", ["afterhours", "glass-garden", "ferry-lights", "low-tide"]),
         ("night", "time", "", ["midnight-tapes", "low-orbit", "northern-signal", "afterhours"]),
         ("genre-1", "genre", "Synth-pop", ["low-orbit", "paper-satellites", "northern-signal", "glass-garden"])]
for mid, fam, subject, holds in MIXES:
    art = []
    for name in holds:
        buf = io.BytesIO()
        Image.open(HERE / f"{name}.webp").convert("RGB").save(buf, "PNG")
        art.append(buf.getvalue())
    jpg = mixcovers.render(mid, fam, subject, mixcovers.lines(mid, "", subject), art, 600)
    out = HERE / f"mix-{mid}.webp"
    Image.open(io.BytesIO(jpg)).resize((400, 400), Image.Resampling.LANCZOS).save(out, "WEBP", quality=82)
    print(out.name, out.stat().st_size)
