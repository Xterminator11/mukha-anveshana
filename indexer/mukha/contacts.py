"""Reference faces for people you have not labeled yet, from pictures you already have on this Mac.

* `read_macos_contacts()` reads contact photos from the local Contacts (AddressBook) database. The
  terminal / app running it needs *Full Disk Access* (System Settings → Privacy & Security) to open it.
* `read_folder(dir)` reads `Name.jpg` files instead (export from Contacts, or any folder of portraits).

Photos are only compared on this machine; nothing is uploaded and no one is renamed automatically — a
match just becomes an "Is this …?" suggestion.
"""
import glob
import io
import os
import re
import sqlite3
from pathlib import Path

import numpy as np

from .config import IMAGE_EXTS
from .db import emb_to_blob

_MAGICS = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")


def _image_bytes(blob: bytes | None) -> bytes | None:
    """Contacts prefixes some images with a flag byte: start at the real JPEG/PNG signature."""
    if not blob:
        return None
    for m in _MAGICS:
        i = blob.find(m, 0, 16)
        if i >= 0:
            return blob[i:]
    return None


def read_macos_contacts(root: str = "~/Library/Application Support/AddressBook") -> list[tuple[str, bytes]]:
    out = []
    for dbp in glob.glob(os.path.join(os.path.expanduser(root), "**", "AddressBook-v22.abcddb"), recursive=True):
        try:
            con = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
            cols = {r[1] for r in con.execute("PRAGMA table_info(ZABCDRECORD)")}
            img_cols = [c for c in ("ZIMAGEDATA", "ZTHUMBNAILIMAGEDATA") if c in cols]
            if not img_cols or "ZFIRSTNAME" not in cols:
                continue
            uid = "ZUNIQUEID" if "ZUNIQUEID" in cols else "NULL"
            sel = ", ".join(["ZFIRSTNAME", "ZLASTNAME", uid] + img_cols)
            images_dir = Path(dbp).parent / ".AddressBookImages"
            for first, last, uniq, *blobs in con.execute(f"SELECT {sel} FROM ZABCDRECORD"):
                name = " ".join(x for x in (first, last) if x).strip()
                if not name:
                    continue
                data = next((b for b in map(_image_bytes, blobs) if b), None)
                if data is None and uniq and images_dir.is_dir():     # large photos can live outside the database
                    for f in images_dir.glob(uniq.split(":")[0] + "*"):
                        data = _image_bytes(f.read_bytes()[:16]) and f.read_bytes()
                        break
                if data:
                    out.append((name, data))
        except sqlite3.Error:
            continue
    return out


def read_folder(folder: str) -> list[tuple[str, bytes]]:
    """`Ravi Kumar.jpg`, `Ravi_Kumar 2.jpg` -> ("Ravi Kumar", bytes)."""
    out = []
    for p in sorted(Path(folder).expanduser().iterdir()):
        if p.suffix.lower() in IMAGE_EXTS and not p.name.startswith("."):
            name = re.sub(r"[\s_]*\(?\d+\)?$", "", p.stem.replace("_", " ")).strip()
            if name:
                out.append((name, p.read_bytes()))
    return out


def add_references(con, items, engine, source: str, log=print) -> int:
    """Embed the largest face of each picture and store it as a reference for `name`."""
    from PIL import Image, ImageOps
    n = 0
    for name, data in items:
        try:
            img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
            img.thumbnail((1024, 1024))
            faces = list(engine.analyze(np.asarray(img)))
        except Exception as e:
            log(f"skip {name}: {e}")
            continue
        if not faces:
            continue
        (x, y, w, h), _score, _sharp, emb, _thumb = max(faces, key=lambda f: f[0][2] * f[0][3])
        con.execute("INSERT OR IGNORE INTO reference_faces(name,source,embedding) VALUES(?,?,?)", (name, source, emb_to_blob(emb)))
        n += 1
    con.commit()
    return n
