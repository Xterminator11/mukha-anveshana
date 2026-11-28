from pathlib import Path

from .db import emb_to_blob, load_settings
from .images import iter_images, load_rgb
from .quality import keep_face


def scan(con, roots, engine, log=print) -> int:
    """Index new/changed images. Returns number of faces stored."""
    s = load_settings(con)
    stored = 0
    for p in iter_images(roots):
        mtime = p.stat().st_mtime
        row = con.execute("SELECT id, mtime FROM photos WHERE path=?", (str(p),)).fetchone()
        if row and row[1] == mtime:
            continue
        try:
            rgb = load_rgb(p)
        except Exception as e:  # unreadable file: skip, keep going
            log(f"skip {p}: {e}")
            continue
        h, w = rgb.shape[:2]
        if row:
            con.execute("DELETE FROM photos WHERE id=?", (row[0],))
        pid = con.execute("INSERT INTO photos(path,mtime,width,height) VALUES(?,?,?,?)", (str(p), mtime, w, h)).lastrowid
        for (x, y, fw, fh), score, sharp, emb, thumb in engine.analyze(rgb):
            if keep_face(fh, h, score, sharp, s):
                con.execute(
                    "INSERT INTO faces(photo_id,x,y,w,h,det_score,sharpness,embedding,thumb) VALUES(?,?,?,?,?,?,?,?,?)",
                    (pid, x / w, y / h, fw / w, fh / h, score, sharp, emb_to_blob(emb), thumb))
                stored += 1
        con.commit()
    return stored
