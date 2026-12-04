"""Find duplicates and near-duplicate burst shots from 64-bit perceptual hashes.

Candidates are photos taken within `dup_window_s` of each other (a burst, or the same file copied
twice, share a capture time), so 400K photos need ~n·k comparisons, not n². Nothing is ever deleted.
"""
import numpy as np
from pathlib import Path
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from .config import Settings


def find_duplicates(con, s: Settings) -> int:
    rows = con.execute("SELECT id, path, phash, COALESCE(taken_at,0), COALESCE(width,0)*COALESCE(height,0), COALESCE(size,0) "
                       "FROM photos WHERE phash IS NOT NULL ORDER BY COALESCE(taken_at,0), id").fetchall()
    con.execute("DELETE FROM dup_groups")
    n = len(rows)
    if n < 2:
        con.commit()
        return 0
    ids = np.array([r[0] for r in rows], np.int64)
    h = np.array([r[2] for r in rows], np.int64).view(np.uint64)
    t = np.array([r[3] for r in rows], np.float64)
    stems = [str(Path(r[1]).with_suffix("")) for r in rows]
    ends = np.searchsorted(t, t + s.dup_window_s, side="right")
    thr = int(s.dup_distance)
    src, dst = [], []
    for i in range(n - 1):
        e = ends[i]
        if e <= i + 1:
            continue
        d = np.bitwise_count(h[i + 1:e] ^ h[i])
        for k in np.nonzero(d <= thr)[0]:
            j = i + 1 + int(k)
            if stems[i] != stems[j]:         # a RAW + JPEG pair of one shot is not a duplicate
                src.append(i); dst.append(j)
    if not src:
        con.commit()
        return 0
    comp = connected_components(coo_matrix((np.ones(len(src), np.int8), (src, dst)), shape=(n, n)), directed=False)[1]
    members: dict[int, list[int]] = {}
    for i in set(src) | set(dst):
        members.setdefault(int(comp[i]), []).append(i)
    out, gid = [], 0
    for idx in members.values():
        gid += 1
        best = max(idx, key=lambda i: (rows[i][4], rows[i][5], -rows[i][0]))   # most pixels, then biggest file
        for i in idx:
            out.append((int(ids[i]), gid, int(i == best), int(np.bitwise_count(h[i] ^ h[best]))))
    con.executemany("INSERT INTO dup_groups(photo_id,group_id,is_best,dist) VALUES(?,?,?,?)", out)
    con.commit()
    return gid
