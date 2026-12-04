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


def _nearest(ix, q: np.ndarray):
    """(index of nearest neighbour, cosine distance) per row of q. usearch returns 1-D for a single query."""
    m = ix.search(q, 1)
    return np.asarray(m.keys).reshape(len(q), -1)[:, 0].astype(int), np.asarray(m.distances).reshape(len(q), -1)[:, 0]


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
    # Full regroup invalidates cluster ids, so edit history / suggestions that mention them go too.
    con.execute("DELETE FROM actions")
    con.execute("DELETE FROM suggestions")
    if len(u_ids) == 0:
        refresh_summary(con)
        return

    assigned = np.zeros(len(u_ids), bool)
    if len(n_ids):
        # Nearest neighbour against EVERY named face (not an average), so once one side-profile
        # of a person is named, other profiles close to it join automatically.
        pid_of = dict(con.execute("SELECT id, person_id FROM faces WHERE person_id IS NOT NULL"))
        n_pid = np.array([pid_of[i] for i in n_ids.tolist()])
        near, dist = _nearest(_index(n_emb), u_emb)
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
    """Name a whole cluster in one shot (journaled, so it can be undone)."""
    from . import actions
    return actions.name_cluster(con, cluster_id, name)


# --------------------------------------------------------------------------------------
# Incremental assignment (new photos, watch mode) — keeps manual merges/splits intact
# --------------------------------------------------------------------------------------
NAMED_EXEMPLARS = 300     # best faces kept per named person when matching new faces
CLUSTER_EXEMPLARS = 10    # best faces kept per unnamed group


def _embs_for(con, ids: list[int]) -> np.ndarray:
    out = []
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        got = dict(con.execute(f"SELECT face_id, embedding FROM face_blobs WHERE face_id IN ({','.join('?' * len(chunk))})", chunk))
        out.append(b"".join(got[c] for c in chunk))
    return _norm(np.frombuffer(b"".join(out), np.float32).reshape(len(ids), -1)) if ids else np.zeros((0, 0), np.float32)


def load_exemplars(con, kind: str, per_group: int):
    """Best `per_group` faces of every named person (kind='person') or unnamed group (kind='cluster')."""
    col, where = ("person_id", "person_id IS NOT NULL") if kind == "person" else ("cluster_id", "person_id IS NULL AND cluster_id IS NOT NULL")
    rows = con.execute(
        f"SELECT id, key FROM (SELECT id, {col} AS key, ROW_NUMBER() OVER (PARTITION BY {col} ORDER BY quality DESC) rn "
        f"FROM faces WHERE {where}) WHERE rn<=?", (per_group,)).fetchall()
    ids = [r[0] for r in rows]
    return np.array(ids, np.int64), np.array([r[1] for r in rows], np.int64), _embs_for(con, ids)


def assign_new(con, s: Settings) -> int:
    """Place faces that have no group yet: a named person if close, else an existing group if close,
    else new groups among themselves. Existing groups (including your merges/splits) are never touched."""
    rows = con.execute("SELECT id FROM faces WHERE person_id IS NULL AND cluster_id IS NULL").fetchall()
    ids = np.array([r[0] for r in rows], np.int64)
    if len(ids) == 0:
        return 0
    emb = _embs_for(con, ids.tolist())
    todo = np.ones(len(ids), bool)
    touched = {"person_id": set(), "cluster_id": set()}

    for kind, cap, limit, col in (("person", NAMED_EXEMPLARS, s.auto_assign_distance, "person_id"),
                                  ("cluster", CLUSTER_EXEMPLARS, s.cluster_distance, "cluster_id")):
        if not todo.any():
            break
        e_ids, e_key, e_emb = load_exemplars(con, kind, cap)
        if len(e_ids) == 0:
            continue
        near, dist = _nearest(_index(e_emb), emb[todo])
        key = e_key[near]
        hit = dist <= limit
        idx = np.nonzero(todo)[0][hit]
        con.executemany(f"UPDATE faces SET {col}=? WHERE id=?", zip(key[hit].tolist(), ids[idx].tolist()))
        todo[idx] = False
        touched[col].update(key[hit].tolist())

    if todo.any():
        labels = cluster_embeddings(emb[todo], s.cluster_distance)
        base = con.execute("SELECT COALESCE(MAX(cluster_id), -1) + 1 FROM faces").fetchone()[0]
        con.executemany("UPDATE faces SET cluster_id=? WHERE id=?", zip((labels + base).tolist(), ids[todo].tolist()))
        touched["cluster_id"].update((labels + base).tolist())
    con.commit()
    # only the groups that gained faces are re-summarised: cheap even with 400K faces
    refresh_summary(con, clusters=touched["cluster_id"], persons=touched["person_id"])
    return len(ids)


def compute_suggestions(con, s: Settings) -> int:
    """For each unnamed group find the closest already-named person ("Is this Ravi?").

    Matches may be looser when the two photos are years apart: the same person as a child and as an
    adult looks different to the model, so the allowed distance grows with the date gap (capped).
    Suggestions are never applied automatically; confirming one adds the group to the person, and the
    newly named faces then act as stepping stones for the next age.
    """
    n_ids, n_key, n_emb = load_exemplars(con, "person", NAMED_EXEMPLARS)
    c_ids, c_key, c_emb = load_exemplars(con, "cluster", CLUSTER_EXEMPLARS)
    live = {r[0] for r in con.execute("SELECT key FROM group_summary WHERE kind=0")}
    con.execute("DELETE FROM suggestions WHERE cluster_id NOT IN (SELECT key FROM group_summary WHERE kind=0)")
    if len(n_ids) == 0 or len(c_ids) == 0:
        con.commit()
        return 0
    near, dist = _nearest(_index(n_emb), c_emb)
    when = {}
    need = list(set(c_ids.tolist()) | set(n_ids[near].tolist()))
    for i in range(0, len(need), 500):
        ch = need[i:i + 500]
        when.update(con.execute(f"SELECT f.id, p.taken_at FROM faces f JOIN photos p ON p.id=f.photo_id WHERE f.id IN ({','.join('?' * len(ch))})", ch))
    best: dict[int, tuple] = {}     # cluster -> (margin, dist, person, gap_years)
    for i in range(len(c_ids)):
        cl = int(c_key[i])
        if cl not in live:
            continue
        a, b = when.get(int(c_ids[i])), when.get(int(n_ids[near[i]]))
        gap = abs(a - b) / (365.25 * 86400) if a and b else None
        allowed = s.suggest_distance + (min(s.age_slack_max, s.age_slack_per_year * gap) if gap else 0)
        margin = float(dist[i]) - allowed
        if margin <= 0 and (cl not in best or margin < best[cl][0]):
            best[cl] = (margin, float(dist[i]), int(n_key[near[i]]), gap)
    for cl, (_, d, pid, gap) in best.items():
        con.execute("""INSERT INTO suggestions(cluster_id,person_id,distance,gap_years) VALUES(?,?,?,?)
                       ON CONFLICT(cluster_id) DO UPDATE SET distance=excluded.distance, gap_years=excluded.gap_years,
                         dismissed=CASE WHEN person_id=excluded.person_id THEN dismissed ELSE 0 END, person_id=excluded.person_id""",
                    (cl, pid, d, gap))
    con.execute("DELETE FROM suggestions WHERE cluster_id NOT IN (%s)" % ",".join(str(int(c)) for c in best) if best
                else "DELETE FROM suggestions")
    con.commit()
    return len(best)
