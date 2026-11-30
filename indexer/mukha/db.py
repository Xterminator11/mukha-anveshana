import sqlite3
from pathlib import Path

import numpy as np

from .config import Settings

SCHEMA_VERSION = 2

# Hot table `faces` is kept lean (~60 B/row) so scans, GROUP BYs and index lookups stay in
# cache; the heavy payloads (2 KB embedding, ~3 KB thumbnail) live in `face_blobs` and are
# only read by primary key. `group_summary` pre-computes the grids the app shows.
SCHEMA = """
CREATE TABLE IF NOT EXISTS photos(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, mtime REAL NOT NULL,
  width INTEGER, height INTEGER);
CREATE TABLE IF NOT EXISTS people(
  id INTEGER PRIMARY KEY, name TEXT);
CREATE INDEX IF NOT EXISTS people_name ON people(name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS faces(
  id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
  x REAL, y REAL, w REAL, h REAL, det_score REAL, sharpness REAL,
  quality REAL,                       -- det_score*h: picks the best avatar for a group
  cluster_id INTEGER, person_id INTEGER REFERENCES people(id));
CREATE INDEX IF NOT EXISTS faces_photo ON faces(photo_id);
CREATE INDEX IF NOT EXISTS faces_cluster ON faces(cluster_id, quality);
CREATE INDEX IF NOT EXISTS faces_person ON faces(person_id, quality);
CREATE TABLE IF NOT EXISTS face_blobs(
  face_id INTEGER PRIMARY KEY REFERENCES faces(id) ON DELETE CASCADE,
  embedding BLOB NOT NULL, thumb BLOB);
CREATE TABLE IF NOT EXISTS group_summary(
  kind INTEGER NOT NULL,              -- 0 = unnamed cluster, 1 = named person
  key INTEGER NOT NULL,               -- cluster_id or person_id
  photo_count INTEGER NOT NULL, cover_face_id INTEGER NOT NULL,
  PRIMARY KEY(kind, key)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value REAL);
"""

_SUMMARY_SQL = """
INSERT INTO group_summary(kind,key,photo_count,cover_face_id)
SELECT {kind}, {col}, COUNT(DISTINCT photo_id),
       (SELECT g.id FROM faces g WHERE g.{col}=f.{col} ORDER BY g.quality DESC LIMIT 1)
FROM faces f WHERE {where} GROUP BY {col}"""


def refresh_summary(con, *, clusters=None, person=None) -> None:
    """Rebuild group_summary: everything, or just the given clusters / person (after naming)."""
    cl = "f.person_id IS NULL AND f.cluster_id IS NOT NULL"
    if clusters is None and person is None:
        con.execute("DELETE FROM group_summary")
        con.execute(_SUMMARY_SQL.format(kind=0, col="cluster_id", where=cl))
        con.execute(_SUMMARY_SQL.format(kind=1, col="person_id", where="f.person_id IS NOT NULL"))
    else:
        for c in clusters or []:
            con.execute("DELETE FROM group_summary WHERE kind=0 AND key=?", (c,))
            con.execute(_SUMMARY_SQL.format(kind=0, col="cluster_id", where=cl + " AND f.cluster_id=%d" % int(c)))
        if person is not None:
            con.execute("DELETE FROM group_summary WHERE kind=1 AND key=?", (person,))
            con.execute(_SUMMARY_SQL.format(kind=1, col="person_id", where="f.person_id=%d" % int(person)))
    con.commit()


def _migrate_v1(con) -> None:
    """v1 stored thumb+embedding inline in `faces`; split them out."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(faces)")}
    if "embedding" not in cols:
        return
    con.executescript("ALTER TABLE faces RENAME TO faces_v1; DROP INDEX IF EXISTS faces_cluster; DROP INDEX IF EXISTS faces_person;")
    con.executescript(SCHEMA)
    con.executescript("""
    INSERT INTO faces(id,photo_id,x,y,w,h,det_score,sharpness,quality,cluster_id,person_id)
      SELECT id,photo_id,x,y,w,h,det_score,sharpness,det_score*h,cluster_id,person_id FROM faces_v1;
    INSERT INTO face_blobs(face_id,embedding,thumb) SELECT id,embedding,{thumb} FROM faces_v1;
    DROP TABLE faces_v1;""".replace("{thumb}", "thumb" if "thumb" in cols else "NULL"))
    refresh_summary(con)
    con.execute("VACUUM")


def connect(path: str | Path) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")      # the app reads while the indexer writes
    con.execute("PRAGMA synchronous=NORMAL")
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='faces'").fetchone():
        _migrate_v1(con)
    con.executescript(SCHEMA)
    con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    return con


def load_settings(con) -> Settings:
    s = Settings()
    for k, v in con.execute("SELECT key,value FROM settings"):
        if hasattr(s, k):
            setattr(s, k, v)
    return s


def save_setting(con, key: str, value: float) -> None:
    con.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
    con.commit()


def emb_to_blob(e: np.ndarray) -> bytes:
    return np.asarray(e, dtype=np.float32).tobytes()


def blob_to_emb(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)
