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
    con.execute("INSERT INTO faces(photo_id,embedding,person_id) VALUES(?,?,?)", (pid, db.emb_to_blob(emb), person))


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
