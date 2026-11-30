import numpy as np
from mukha import db, cluster
from mukha.config import Settings
from mukha.quality import keep_face


def test_quality_strictness():
    lo, hi = Settings(strictness=0.0), Settings(strictness=1.0)
    # small background face: kept when lenient, dropped when strict
    assert keep_face(60, 2000, 0.8, 30, lo)
    assert not keep_face(60, 2000, 0.8, 30, hi)
    # large sharp face survives strict mode
    assert keep_face(400, 2000, 0.95, 80, hi)


def _add(con, emb, person=None):
    pid = con.execute("INSERT INTO photos(path,mtime) VALUES(?,0)", (str(np.random.rand()),)).lastrowid
    fid = con.execute("INSERT INTO faces(photo_id,person_id,quality) VALUES(?,?,1)", (pid, person)).lastrowid
    con.execute("INSERT INTO face_blobs(face_id,embedding) VALUES(?,?)", (fid, db.emb_to_blob(emb)))


def test_cluster_and_name_and_autoassign(tmp_path):
    rng = np.random.default_rng(0)
    a, b = rng.normal(size=512), rng.normal(size=512)
    con = db.connect(tmp_path / "t.db")
    for _ in range(4): _add(con, a + rng.normal(scale=0.05, size=512))
    for _ in range(3): _add(con, b + rng.normal(scale=0.05, size=512))
    s = Settings()
    cluster.recluster(con, s)
    ids = {r[0] for r in con.execute("SELECT cluster_id FROM faces")}
    assert len(ids) == 2
    cid = con.execute("SELECT cluster_id FROM faces ORDER BY id LIMIT 1").fetchone()[0]
    cluster.name_cluster(con, cid, "Alice")
    assert con.execute("SELECT COUNT(*) FROM faces WHERE person_id IS NOT NULL").fetchone()[0] == 4
    _add(con, a + rng.normal(scale=0.05, size=512))   # new photo of Alice
    cluster.recluster(con, s)
    assert con.execute("SELECT COUNT(*) FROM faces f JOIN people p ON p.id=f.person_id WHERE p.name='Alice'").fetchone()[0] == 5


def test_graph_clustering_matches_truth(monkeypatch):
    monkeypatch.setattr(cluster, "EXACT_MAX", 10)          # force the kNN-graph path
    rng = np.random.default_rng(1)
    centers = rng.normal(size=(30, 128))
    y = rng.integers(0, 30, 600)
    labels = cluster.cluster_embeddings(centers[y] + rng.normal(scale=0.6, size=(600, 128)), 0.6)
    pairs = {(a, b) for a, b in zip(y.tolist(), labels.tolist())}
    assert len(pairs) == len(set(y.tolist())) == len(set(labels.tolist()))   # 1:1 mapping


def test_summary_and_migration_from_v1(tmp_path):
    import sqlite3
    p = tmp_path / "old.db"
    old = sqlite3.connect(p)
    old.executescript("""
    CREATE TABLE photos(id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, mtime REAL NOT NULL, width INTEGER, height INTEGER);
    CREATE TABLE people(id INTEGER PRIMARY KEY, name TEXT);
    CREATE TABLE faces(id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL, x REAL, y REAL, w REAL, h REAL,
      det_score REAL, sharpness REAL, thumb BLOB, embedding BLOB NOT NULL, cluster_id INTEGER, person_id INTEGER);
    INSERT INTO photos VALUES(1,'/a.jpg',0,10,10),(2,'/b.jpg',0,10,10);
    """)
    e = db.emb_to_blob(np.ones(8))
    old.execute("INSERT INTO faces VALUES(1,1,0,0,.1,.2,.9,5,x'01',?,7,NULL)", (e,))
    old.execute("INSERT INTO faces VALUES(2,2,0,0,.1,.5,.9,5,x'02',?,7,NULL)", (e,))
    old.commit(); old.close()
    con = db.connect(p)
    assert con.execute("SELECT COUNT(*) FROM face_blobs").fetchone()[0] == 2
    assert con.execute("SELECT photo_count, cover_face_id FROM group_summary WHERE kind=0 AND key=7").fetchone() == (2, 2)
    cluster.name_cluster(con, 7, "Bo")
    assert con.execute("SELECT COUNT(*) FROM group_summary WHERE kind=0").fetchone()[0] == 0
    assert con.execute("SELECT photo_count FROM group_summary WHERE kind=1").fetchone()[0] == 2
