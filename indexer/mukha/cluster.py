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
    centroids = {}
    for pid, blob in named:
        centroids.setdefault(pid, []).append(blob_to_emb(blob))
    cents = {p: _norm(np.mean(_norm(np.stack(v)), axis=0)) for p, v in centroids.items()}

    rows = con.execute("SELECT id, embedding FROM faces WHERE person_id IS NULL").fetchall()
    rest = []
    for fid, blob in rows:
        e = _norm(blob_to_emb(blob))
        best = min(((1 - float(e @ c), p) for p, c in cents.items()), default=None)
        if best and best[0] <= s.auto_assign_distance:
            con.execute("UPDATE faces SET person_id=?, cluster_id=NULL WHERE id=?", (best[1], fid))
        else:
            rest.append((fid, e))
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
