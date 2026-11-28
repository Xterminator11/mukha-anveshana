import sqlite3
from pathlib import Path

import numpy as np

from .config import Settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, mtime REAL NOT NULL,
  width INTEGER, height INTEGER);
CREATE TABLE IF NOT EXISTS people(
  id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE IF NOT EXISTS faces(
  id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
  x REAL, y REAL, w REAL, h REAL, det_score REAL, sharpness REAL, thumb BLOB,
  embedding BLOB NOT NULL, cluster_id INTEGER, person_id INTEGER REFERENCES people(id));
CREATE INDEX IF NOT EXISTS faces_cluster ON faces(cluster_id);
CREATE INDEX IF NOT EXISTS faces_person ON faces(person_id);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value REAL);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    try:  # migrate DBs created before face thumbnails existed
        con.execute("ALTER TABLE faces ADD COLUMN thumb BLOB")
    except sqlite3.OperationalError:
        pass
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
