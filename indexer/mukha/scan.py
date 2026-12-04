import sys
import time
from pathlib import Path

from .db import emb_to_blob, load_settings
from .images import dhash, iter_images, load_rgb_dated
from .quality import keep_face


def _fmt(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}h{sec % 3600 // 60:02d}m" if sec >= 3600 else f"{sec // 60}m{sec % 60:02d}s"


def scan(con, roots, engine, log=print) -> int:
    """Index new/changed images with live progress. Returns number of faces stored."""
    log("Finding images…")
    for r in roots:     # remembered so the folder watcher knows what to watch
        con.execute("INSERT OR IGNORE INTO folders(path) VALUES(?)", (str(Path(r).expanduser().resolve()),))
    con.commit()
    paths = list(iter_images(roots))
    log(f"Found {len(paths)} images.")
    return index_paths(con, paths, engine, log)


def _backfill(con, row, p, mtime) -> None:
    """Unchanged photo from before v3: record capture time / hash / size without re-running the face model."""
    try:
        rgb, taken = load_rgb_dated(p, 256)
        con.execute("UPDATE photos SET taken_at=?, phash=?, size=? WHERE id=?",
                    (taken or mtime, dhash(rgb), p.stat().st_size, row[0]))
    except Exception:
        con.execute("UPDATE photos SET taken_at=?, size=? WHERE id=?", (mtime, p.stat().st_size, row[0]))


def index_paths(con, paths, engine, log=print) -> int:
    """Index these image files (new or changed ones only). Returns number of faces stored."""
    s = load_settings(con)
    paths = list(paths)
    total = len(paths)
    tty = sys.stderr.isatty()
    stored = done = skipped = 0
    t0 = time.time()
    last = 0.0

    def progress(force=False):
        nonlocal last
        now = time.time()
        if not force and now - last < (0.5 if tty else 30):
            return
        last = now
        worked = done - skipped
        eta = (now - t0) / worked * (total - done) if worked > 0 else 0
        line = f"[{done}/{total}] {done * 100 // max(total, 1)}%  faces kept: {stored}  skipped(unchanged): {skipped}  ETA {_fmt(eta)}"
        if tty:
            sys.stderr.write("\r" + line + "   ")
            sys.stderr.flush()
        else:
            print(line, flush=True)

    for p in paths:
        done += 1
        mtime = p.stat().st_mtime
        row = con.execute("SELECT id, mtime, phash IS NULL FROM photos WHERE path=?", (str(p),)).fetchone()
        if row and row[1] == mtime:
            skipped += 1
            if row[2]:
                _backfill(con, row, p, mtime)
                con.commit()
            progress()
            continue
        try:
            rgb, taken = load_rgb_dated(p)
        except Exception as e:  # unreadable file: skip, keep going
            sys.stderr.write("\n") if tty else None
            log(f"skip {p}: {e}")
            progress()
            continue
        h, w = rgb.shape[:2]
        if row:
            con.execute("DELETE FROM photos WHERE id=?", (row[0],))
        pid = con.execute("INSERT INTO photos(path,mtime,width,height,taken_at,phash,size) VALUES(?,?,?,?,?,?,?)",
                          (str(p), mtime, w, h, taken or mtime, dhash(rgb), p.stat().st_size)).lastrowid
        stored_here = 0
        for (x, y, fw, fh), score, sharp, emb, thumb in engine.analyze(rgb):
            if keep_face(fh, h, score, sharp, s):
                fid = con.execute(
                    "INSERT INTO faces(photo_id,x,y,w,h,det_score,sharpness,quality) VALUES(?,?,?,?,?,?,?,?)",
                    (pid, x / w, y / h, fw / w, fh / h, score, sharp, score * fh / h)).lastrowid
                con.execute("INSERT INTO face_blobs(face_id,embedding,thumb) VALUES(?,?,?)", (fid, emb_to_blob(emb), thumb))
                stored += 1
                stored_here += 1
        if stored_here:
            from .xmp import import_hints
            import_hints(con, pid, p)
        con.commit()
        progress()
    progress(force=True)
    if tty:
        sys.stderr.write("\n")
    log(f"Done in {_fmt(time.time() - t0)}: {stored} faces stored.")
    return stored
