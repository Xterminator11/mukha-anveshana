"""Group faces into clusters; match new faces to already-named people."""
import numpy as np
from sklearn.cluster import AgglomerativeClustering

from .db import blob_to_emb
from .config import Settings


def _norm(x: np.ndarray) -> np.ndarray:
    return x / np.clip(np.linalg.norm(x, axis=-1, keepdims=True), 1e-9, None)


def cluster_embeddings(embs: np.ndarray, distance: float) -> np.ndarray:
    """Return a cluster label per embedding (cosine distance, average linkage)."""
    if len(embs) == 0:
        return np.array([], dtype=int)
    if len(embs) == 1:
        return np.array([0])
    return AgglomerativeClustering(
        n_clusters=None, metric="cosine", linkage="average", distance_threshold=distance
    ).fit_predict(_norm(embs))


def recluster(con, s: Settings) -> None:
    """Assign cluster_id to unlabeled faces; auto-assign to named people when close.

    Faces already assigned to a person are never moved.
    """
    named = con.execute("SELECT person_id, embedding FROM faces WHERE person_id IS NOT NULL").fetchall()
    # Match against EVERY named face (nearest neighbour), not just an average, so once one
    # side-profile of a person is named, other profiles close to it join automatically.
    n_pid = np.array([r[0] for r in named], dtype=int)
    n_emb = _norm(np.stack([blob_to_emb(r[1]) for r in named])) if named else np.zeros((0, 512), np.float32)

    rows = con.execute("SELECT id, embedding FROM faces WHERE person_id IS NULL").fetchall()
    rest = []
    for start in range(0, len(rows), 2000):
        chunk = rows[start:start + 2000]
        E = _norm(np.stack([blob_to_emb(r[1]) for r in chunk]))
        if len(n_emb):
            sim = E @ n_emb.T
            j = sim.argmax(axis=1)
            dist = 1 - sim[np.arange(len(chunk)), j]
        for i, (fid, _) in enumerate(chunk):
            if len(n_emb) and dist[i] <= s.auto_assign_distance:
                con.execute("UPDATE faces SET person_id=?, cluster_id=NULL WHERE id=?", (int(n_pid[j[i]]), fid))
            else:
                rest.append((fid, E[i]))
    if rest:
        labels = cluster_embeddings(np.stack([e for _, e in rest]), s.cluster_distance)
        con.executemany("UPDATE faces SET cluster_id=? WHERE id=?", [(int(l), f) for (f, _), l in zip(rest, labels)])
    con.commit()


def name_cluster(con, cluster_id: int, name: str) -> int:
    """Name a whole cluster in one shot."""
    row = con.execute("SELECT id FROM people WHERE name=?", (name,)).fetchone()
    pid = row[0] if row else con.execute("INSERT INTO people(name) VALUES(?)", (name,)).lastrowid
    con.execute("UPDATE faces SET person_id=?, cluster_id=NULL WHERE cluster_id=? AND person_id IS NULL", (pid, cluster_id))
    con.commit()
    return pid
