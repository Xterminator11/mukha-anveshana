"""Group faces into clusters; match new faces to already-named people.

Scales to hundreds of thousands of faces: neighbours come from an in-memory HNSW index
(usearch) instead of an O(n²) distance matrix.
"""
import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from sklearn.cluster import AgglomerativeClustering

from .config import Settings
from .db import refresh_summary

# Below this many unnamed faces we keep exact average-linkage clustering (n² memory is fine);
# above it we switch to the kNN-graph method.
EXACT_MAX = 15_000
KNN = 25


def _norm(x: np.ndarray) -> np.ndarray:
    return x / np.clip(np.linalg.norm(x, axis=-1, keepdims=True), 1e-9, None)


def _index(embs: np.ndarray):
    from usearch.index import Index
    ix = Index(ndim=embs.shape[1], metric="cos", dtype="f16", connectivity=32,
               expansion_add=128, expansion_search=128)
    ix.add(np.arange(len(embs)), embs)
    return ix


def cluster_embeddings(embs: np.ndarray, distance: float) -> np.ndarray:
    """Return a cluster label per embedding (cosine distance threshold)."""
    n = len(embs)
    if n == 0:
        return np.array([], dtype=int)
    if n == 1:
        return np.array([0])
    embs = _norm(embs.astype(np.float32, copy=False))
    if n <= EXACT_MAX:
        return AgglomerativeClustering(
            n_clusters=None, metric="cosine", linkage="average", distance_threshold=distance
        ).fit_predict(embs)
    # kNN graph: link every face to its neighbours within `distance`, then take connected
    # components. O(n log n) time, O(n·k) memory.
    m = _index(embs).search(embs, min(KNN, n))
    keys, dist = m.keys.astype(np.int64), m.distances
    src, col = np.nonzero((dist <= distance) & (keys != np.arange(n)[:, None]))
    graph = sp.coo_matrix((np.ones(len(src), np.int8), (src, keys[src, col])), shape=(n, n))
    return connected_components(graph, directed=False)[1]


def _load_embeddings(con, where: str):
    ids, blobs = [], []
    for fid, b in con.execute(f"SELECT f.id, b.embedding FROM faces f JOIN face_blobs b ON b.face_id=f.id WHERE {where}"):
        ids.append(fid)
        blobs.append(b)
    if not ids:
        return np.zeros(0, np.int64), np.zeros((0, 0), np.float32)
    return np.array(ids), _norm(np.frombuffer(b"".join(blobs), np.float32).reshape(len(ids), -1))


def recluster(con, s: Settings) -> None:
    """Assign cluster_id to unlabeled faces; auto-assign to named people when close.

    Faces already assigned to a person are never moved.
    """
    n_ids, n_emb = _load_embeddings(con, "f.person_id IS NOT NULL")
    u_ids, u_emb = _load_embeddings(con, "f.person_id IS NULL")
    if len(u_ids) == 0:
        refresh_summary(con)
        return

    assigned = np.zeros(len(u_ids), bool)
    if len(n_ids):
        # Nearest neighbour against EVERY named face (not an average), so once one side-profile
        # of a person is named, other profiles close to it join automatically.
        pid_of = dict(con.execute("SELECT id, person_id FROM faces WHERE person_id IS NOT NULL"))
        n_pid = np.array([pid_of[i] for i in n_ids.tolist()])
        m = _index(n_emb).search(u_emb, 1)
        near, dist = m.keys[:, 0].astype(int), m.distances[:, 0]
        assigned = dist <= s.auto_assign_distance
        con.executemany("UPDATE faces SET person_id=?, cluster_id=NULL WHERE id=?",
                        zip(n_pid[near[assigned]].tolist(), u_ids[assigned].tolist()))

    rest = ~assigned
    if rest.any():
        labels = cluster_embeddings(u_emb[rest], s.cluster_distance)
        con.executemany("UPDATE faces SET cluster_id=? WHERE id=?", zip(labels.tolist(), u_ids[rest].tolist()))
    con.commit()
    refresh_summary(con)


def name_cluster(con, cluster_id: int, name: str) -> int:
    """Name a whole cluster in one shot."""
    row = con.execute("SELECT id FROM people WHERE name=?", (name,)).fetchone()
    pid = row[0] if row else con.execute("INSERT INTO people(name) VALUES(?)", (name,)).lastrowid
    con.execute("UPDATE faces SET person_id=?, cluster_id=NULL WHERE cluster_id=? AND person_id IS NULL", (pid, cluster_id))
    con.commit()
    refresh_summary(con, clusters=[cluster_id], person=pid)
    return pid
