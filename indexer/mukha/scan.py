import sys
import time

from .db import emb_to_blob, load_settings
from .images import iter_images
from .images import load_rgb
from .quality import keep_face


def _fmt(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}h{sec % 3600 // 60:02d}m" if sec >= 3600 else f"{sec // 60}m{sec % 60:02d}s"


def scan(con, roots, engine, log=print) -> int:
    """Index new/changed images with live progress. Returns number of faces stored."""
    s = load_settings(con)
    log("Finding images…")
    paths = list(iter_images(roots))
    total = len(paths)
    log(f"Found {total} images.")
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
        row = con.execute("SELECT id, mtime FROM photos WHERE path=?", (str(p),)).fetchone()
        if row and row[1] == mtime:
            skipped += 1
            progress()
            continue
        try:
            rgb = load_rgb(p)
        except Exception as e:  # unreadable file: skip, keep going
            sys.stderr.write("\n") if tty else None
            log(f"skip {p}: {e}")
            progress()
            continue
        h, w = rgb.shape[:2]
        if row:
            con.execute("DELETE FROM photos WHERE id=?", (row[0],))
        pid = con.execute("INSERT INTO photos(path,mtime,width,height) VALUES(?,?,?,?)", (str(p), mtime, w, h)).lastrowid
        for (x, y, fw, fh), score, sharp, emb, thumb in engine.analyze(rgb):
            if keep_face(fh, h, score, sharp, s):
                fid = con.execute(
                    "INSERT INTO faces(photo_id,x,y,w,h,det_score,sharpness,quality) VALUES(?,?,?,?,?,?,?,?)",
                    (pid, x / w, y / h, fw / w, fh / h, score, sharp, score * fh / h)).lastrowid
                con.execute("INSERT INTO face_blobs(face_id,embedding,thumb) VALUES(?,?,?)", (fid, emb_to_blob(emb), thumb))
                stored += 1
        con.commit()
        progress()
    progress(force=True)
    if tty:
        sys.stderr.write("\n")
    log(f"Done in {_fmt(time.time() - t0)}: {stored} faces stored.")
    return stored
