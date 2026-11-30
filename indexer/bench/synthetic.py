"""Benchmark clustering + the app's grid queries on a synthetic library.

    python indexer/bench/synthetic.py [N_FACES=400000]
"""
import os, sys, tempfile, time
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from mukha import cluster, db

N = int(sys.argv[1]) if len(sys.argv) > 1 else 400_000
path = os.path.join(tempfile.mkdtemp(), "bench.db")
con = db.connect(path)
rng = np.random.default_rng(1)
K = max(N // 20, 10)
centers = rng.normal(size=(K, 512)).astype(np.float32)
p = rng.zipf(1.6, size=K).clip(1, 3000).astype(float); p /= p.sum()
ident = rng.choice(K, size=N, p=p)
photos = N * 3 // 4
con.executemany("INSERT INTO photos(id,path,mtime,width,height) VALUES(?,?,?,4000,3000)",
                ((i + 1, f"/photos/IMG_{i:07d}.CR3", float(i)) for i in range(photos)))
named = set(range(0, K, 40))
con.executemany("INSERT INTO people(id,name) VALUES(?,?)", [(i + 1, f"Person {i}") for i in sorted(named)])
thumb = rng.bytes(3000)
for s in range(0, N, 20_000):
    e = (centers[ident[s:s + 20_000]] + rng.normal(scale=0.35, size=(min(20_000, N - s), 512))).astype(np.float32)
    for j in range(len(e)):
        i, k = s + j, int(ident[s + j])
        h = float(rng.random() * 0.2)
        con.execute("INSERT INTO faces(id,photo_id,x,y,w,h,det_score,sharpness,quality,person_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (i + 1, int(rng.integers(1, photos + 1)), 0.1, 0.1, h, h, 0.9, 50.0, 0.9 * h, k + 1 if k in named else None))
        con.execute("INSERT INTO face_blobs VALUES(?,?,?)", (i + 1, e[j].tobytes(), thumb))
con.commit()

t = time.time(); cluster.recluster(con, db.load_settings(con)); print(f"recluster {N} faces: {time.time() - t:.1f}s")
Q = ("SELECT s.kind,s.key,p.name,s.photo_count,ph.path,f.x,f.y,f.w,f.h,b.thumb FROM group_summary s "
     "JOIN faces f ON f.id=s.cover_face_id JOIN photos ph ON ph.id=f.photo_id "
     "LEFT JOIN face_blobs b ON b.face_id=f.id LEFT JOIN people p ON s.kind=1 AND p.id=s.key WHERE s.kind=?")
for kind, label in ((0, "unnamed groups grid"), (1, "named people grid")):
    t = time.time(); n = len(con.execute(Q, (kind,)).fetchall()); print(f"{label}: {time.time() - t:.3f}s ({n} rows)")
