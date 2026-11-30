"""Albums as one file with a .cue sheet: spot them, and split them into tracks."""
from __future__ import annotations

import contextlib
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import mutagen
from fastapi import HTTPException, Query

from codetta.core import cue
from codetta.core.engine import MetadataError
from codetta.core.library import DELETED, LibraryPathError, is_special
from codetta.core.loudness import find_ffmpeg
from codetta.core.organize import Move, safe_name
from codetta.web.common import MAX_PATH_CHARS, CueSplitIn

SPLIT_TIMEOUT = 600  # seconds for one track (a slow NAS decoding Monkey's Audio)
ALBUM_KEYS = ("album", "albumartist", "date", "originaldate", "genre", "label", "catalognumber", "barcode",
              "musicbrainz_albumid", "musicbrainz_releasegroupid", "musicbrainz_albumartistid")


def register(app, shared) -> None:
    engine = shared.engine
    library = shared.library
    require_library = shared.require_library
    run_moves = shared.later("run_moves")  # routes/files.py
    ffmpeg = find_ffmpeg(shared.settings.ffmpeg)

    def folder_of(folder: str) -> Path:
        folder = folder.strip().strip("/")
        if is_special(folder):
            raise HTTPException(422, "Choose an album in your music folder.")
        target = library.resolve(folder)
        if not target.is_dir():
            raise HTTPException(404, "That folder isn't there any more.")
        return target

    def probe(path: Path) -> dict:
        """What ffmpeg needs to know: sample rate, bit depth, codec, length."""
        try:
            f = mutagen.File(path)
        except Exception:  # noqa: BLE001 - mutagen raises many kinds for damaged files
            f = None
        info = getattr(f, "info", None)
        return {"sample_rate": int(getattr(info, "sample_rate", 0) or 0),
                "bits": int(getattr(info, "bits_per_sample", 0) or 16),
                "codec": str(getattr(info, "codec", "") or ""),
                "length": float(getattr(info, "length", 0) or 0)}

    def found(folder: str) -> list[dict]:
        """Cue sheets in the folder that describe one audio file there."""
        target = folder_of(folder)
        try:
            names = sorted(e.name for e in os.scandir(target) if e.is_file() and not e.name.startswith("."))
        except OSError:
            return []
        audio = [n for n in names if Path(n).suffix.lower() in cue.LOSSLESS_EXT | set(cue.LOSSY_EXT)]
        out = []
        for name in names:
            if not name.lower().endswith(".cue"):
                continue
            try:
                sheet = cue.read(target / name)
            except (OSError, ValueError):
                continue
            src = cue.audio_for(sheet, audio)
            if not src or not sheet.splittable():
                continue
            info = probe(target / src)
            out.append({"cue": name, "audio": src, "sheet": sheet, "info": info,
                        "lossless": cue.is_lossless(src, info["codec"]), "can_split": cue.can_split(src, info["codec"])})
        return out

    def public(f: dict, folder: str) -> dict:
        sheet, info = f["sheet"], f["info"]
        starts = [t.start for t in sheet.tracks] + [round(info["length"] * cue.FRAMES) or None]
        return {
            "folder": folder.strip("/"), "cue": f["cue"], "audio": f["audio"],
            "album": sheet.title, "artist": sheet.performer, "lossless": f["lossless"],
            "can_split": f["can_split"] and bool(ffmpeg), "result": "FLAC" if f["lossless"] else Path(f["audio"]).suffix[1:].upper(),
            "tracks": [{"number": t.number, "title": t.title or f"Track {t.number}", "artist": t.performer or sheet.performer,
                        "start": t.start / cue.FRAMES,
                        "length": (starts[i + 1] - t.start) / cue.FRAMES if starts[i + 1] else None}
                       for i, t in enumerate(sheet.tracks)],
        }

    @app.get("/api/cue")
    def cue_albums(folder: str = Query(..., max_length=MAX_PATH_CHARS)) -> dict:
        """Albums in this folder kept as one file with a .cue sheet."""
        require_library()
        return {"albums": [public(f, folder) for f in found(folder)], "ffmpeg": bool(ffmpeg)}

    @app.post("/api/cue/split")
    def cue_split(body: CueSplitIn) -> dict:
        """Split one big file into its tracks, tagged from the cue. The original and its cue go to
        Recently deleted; one Undo puts everything back."""
        require_library()
        if not ffmpeg:
            raise HTTPException(503, "Splitting needs ffmpeg, which isn't installed on this server. "
                                     "It's included in the Docker image.")
        folder = body.folder.strip().strip("/")
        match = next((f for f in found(folder) if f["cue"] == body.cue), None)
        if match is None:
            raise HTTPException(404, "That cue sheet isn't there any more (or doesn't describe one file here).")
        if not match["can_split"]:
            raise HTTPException(422, f"Codetta can't split {Path(match['audio']).suffix[1:].upper()} files.")
        target = folder_of(folder)
        src = target / match["audio"]
        info, lossless = match["info"], match["lossless"]
        if lossless and not info["sample_rate"]:
            raise HTTPException(422, "Codetta couldn't read this file's sample rate, so it can't cut it exactly.")
        try:
            meta = engine.load_metadata(src)
            album = {k: v for k, v in meta.tags.items() if k in ALBUM_KEYS and v}
            art = engine.read_artwork(src)
        except (MetadataError, OSError):
            album, art = {}, None
        out_ext = ".flac" if lossless else src.suffix.lower()
        plan = cue.pieces(match["sheet"], out_ext, album, safe_name)
        taken = {n.casefold() for n in os.listdir(target)}
        clash = [p.name for p in plan if p.name.casefold() in taken]
        if clash:
            raise HTTPException(409, f"There's already a file called “{clash[0]}” here. Move it first.")

        def rel(*parts: str) -> str:
            return "/".join(p for p in parts if p)

        stamp = time.strftime("%Y%m%d-%H%M%S")
        staged = {p.name: library.resolve(rel(DELETED, stamp, folder, p.name)) for p in plan}
        next(iter(staged.values())).parent.mkdir(parents=True, exist_ok=True)

        def make(p: cue.Piece) -> None:
            out = staged[p.name]
            tmp = out.with_name(f".codetta-split-{p.number}{out_ext}")
            args = cue.ffmpeg_args(ffmpeg, src, p, tmp, lossless, info["sample_rate"], info["bits"])
            run = subprocess.run(args, capture_output=True, timeout=SPLIT_TIMEOUT, check=False)
            if run.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
                tmp.unlink(missing_ok=True)
                said = run.stderr.decode("utf-8", "replace").strip().splitlines()
                raise RuntimeError(said[-1] if said else f"ffmpeg stopped with code {run.returncode}")
            os.replace(tmp, out)
            changes = {k: v for k, v in p.tags.items()}
            if art is not None:
                engine.update_tags_and_artwork(out, changes, art.data)
            else:
                engine.update_tags(out, changes)

        try:
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="codetta-split") as pool:
                list(pool.map(make, plan))
        except (RuntimeError, OSError, MetadataError, subprocess.TimeoutExpired) as exc:
            for path in staged.values():
                path.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                for d in [staged[plan[0].name].parent, *staged[plan[0].name].parents]:
                    if d == library.deleted:
                        break
                    d.rmdir()
            raise HTTPException(500, f"Couldn't split “{match['audio']}”: {exc}") from exc

        moves = [Move(rel(folder, match["audio"]), rel(DELETED, stamp, folder, match["audio"]), "move"),
                 Move(rel(folder, match["cue"]), rel(DELETED, stamp, folder, match["cue"]), "move")]
        moves += [Move(rel(DELETED, stamp, folder, p.name), rel(folder, p.name), "move") for p in plan]
        name = match["sheet"].title or folder.rsplit("/", 1)[-1]
        out = run_moves(moves, "split", f"Split “{name}” into {len(plan)} tracks (the original is in Recently deleted)",
                        [{"key": "tracks", "old": match["audio"], "new": f"{len(plan)} {'FLAC ' if lossless else ''}files"}])
        with contextlib.suppress(OSError):
            staged[plan[0].name].parent.rmdir()  # held the new tracks until they moved; now holds the original
        return {**out, "tracks": [rel(folder, p.name) for p in plan]}
