"""User edits to the grouping — naming, merging, splitting, un-naming — with an undo journal.

Every edit snapshots the previous (person, cluster) of each face it touches into `action_faces`,
so `undo()` can put things back exactly. Unnamed-cluster edits survive later scans because
new faces are assigned incrementally (see cluster.assign_new) instead of re-clustering everything.
"""
import time

from .db import refresh_summary

KEEP_ACTIONS = 100


def _begin(con, kind: str, label: str, new_person_id=None) -> int:
    return con.execute("INSERT INTO actions(ts,kind,label,new_person_id) VALUES(?,?,?,?)",
                       (time.time(), kind, label, new_person_id)).lastrowid


def _snapshot(con, aid: int, where: str, params=()) -> int:
    return con.execute(
        f"INSERT INTO action_faces(action_id,face_id,old_person,old_cluster) "
        f"SELECT ?, id, person_id, cluster_id FROM faces WHERE {where}", (aid, *params)).rowcount


def _finish(con, aid: int, clusters, persons) -> None:
    con.execute("DELETE FROM actions WHERE id <= (SELECT MAX(id) FROM actions) - ?", (KEEP_ACTIONS,))
    con.execute("DELETE FROM suggestions WHERE cluster_id IN (SELECT DISTINCT old_cluster FROM action_faces WHERE action_id=?)", (aid,))
    con.commit()
    refresh_summary(con, clusters=clusters, persons=persons)


def _person_id(con, name: str):
    row = con.execute("SELECT id FROM people WHERE name=? COLLATE NOCASE", (name,)).fetchone()
    return (row[0], False) if row else (con.execute("INSERT INTO people(name) VALUES(?)", (name,)).lastrowid, True)


def _new_cluster_id(con) -> int:
    return (con.execute("SELECT COALESCE(MAX(cluster_id), -1) FROM faces").fetchone()[0]) + 1


def name_cluster(con, cluster_id: int, name: str) -> int:
    """Name a whole cluster in one shot. Naming with an existing name adds to that person."""
    name = name.strip()
    if not name:
        raise ValueError("empty name")
    pid, created = _person_id(con, name)
    aid = _begin(con, "name", f'Named "{name}"', pid if created else None)
    _snapshot(con, aid, "cluster_id=? AND person_id IS NULL", (cluster_id,))
    con.execute("UPDATE faces SET person_id=?, cluster_id=NULL WHERE cluster_id=? AND person_id IS NULL", (pid, cluster_id))
    _finish(con, aid, [cluster_id], [pid])
    return pid


def merge(con, src_kind: str, src: int, dst_kind: str, dst: int) -> dict:
    """Merge group `src` into `dst`. Kinds are 'person' or 'cluster'. A named person always wins:
    cluster→person and person→cluster both add the cluster to the person."""
    if src_kind == dst_kind and src == dst:
        return {"ok": False, "reason": "same group"}
    if src_kind == "person" and dst_kind == "cluster":
        src_kind, src, dst_kind, dst = "cluster", dst, "person", src
    name = lambda p: con.execute("SELECT name FROM people WHERE id=?", (p,)).fetchone()[0]
    if src_kind == "cluster" and dst_kind == "cluster":
        aid = _begin(con, "merge", "Merged two groups")
        _snapshot(con, aid, "cluster_id=? AND person_id IS NULL", (src,))
        con.execute("UPDATE faces SET cluster_id=? WHERE cluster_id=? AND person_id IS NULL", (dst, src))
        _finish(con, aid, [src, dst], [])
    elif src_kind == "cluster":
        aid = _begin(con, "merge", f"Added group to {name(dst)}")
        _snapshot(con, aid, "cluster_id=? AND person_id IS NULL", (src,))
        con.execute("UPDATE faces SET person_id=?, cluster_id=NULL WHERE cluster_id=? AND person_id IS NULL", (dst, src))
        _finish(con, aid, [src], [dst])
    else:  # person -> person: the source person disappears
        aid = _begin(con, "merge", f"Merged {name(src)} into {name(dst)}")
        con.execute("INSERT INTO action_people(action_id,person_id,name) SELECT ?, id, name FROM people WHERE id=?", (aid, src))
        _snapshot(con, aid, "person_id=?", (src,))
        con.execute("UPDATE faces SET person_id=? WHERE person_id=?", (dst, src))
        con.execute("DELETE FROM people WHERE id=?", (src,))
        con.execute("DELETE FROM group_summary WHERE kind=1 AND key=?", (src,))
        _finish(con, aid, [], [dst])
    return {"ok": True, "action": aid}


def split(con, kind: str, key: int, photo_ids: list[int]) -> dict:
    """Move this group's faces in the given photos into a new unnamed group
    ("this isn't Bo" / "these two are different people")."""
    col = "person_id" if kind == "person" else "cluster_id"
    if not photo_ids:
        return {"ok": False, "reason": "nothing selected"}
    marks = ",".join("?" * len(photo_ids))
    where = f"{col}=? AND photo_id IN ({marks})" + (" AND person_id IS NULL" if kind == "cluster" else "")
    aid = _begin(con, "split", f"Split {len(photo_ids)} photo(s) out")
    n = _snapshot(con, aid, where, (key, *photo_ids))
    if n == 0:
        con.execute("DELETE FROM actions WHERE id=?", (aid,))
        return {"ok": False, "reason": "no matching faces"}
    new_c = _new_cluster_id(con)
    con.execute(f"UPDATE faces SET person_id=NULL, cluster_id=? WHERE {where}", (new_c, key, *photo_ids))
    _finish(con, aid, [key, new_c] if kind == "cluster" else [new_c], [key] if kind == "person" else [])
    return {"ok": True, "action": aid, "cluster": new_c, "faces": n}


def remove_name(con, person_id: int) -> dict:
    """Take a name back: the person's faces become one unnamed group again (undoable)."""
    row = con.execute("SELECT name FROM people WHERE id=?", (person_id,)).fetchone()
    if not row:
        return {"ok": False, "reason": "no such person"}
    aid = _begin(con, "unname", f'Removed name "{row[0]}"')
    con.execute("INSERT INTO action_people(action_id,person_id,name) VALUES(?,?,?)", (aid, person_id, row[0]))
    _snapshot(con, aid, "person_id=?", (person_id,))
    new_c = _new_cluster_id(con)
    con.execute("UPDATE faces SET person_id=NULL, cluster_id=? WHERE person_id=?", (new_c, person_id))
    con.execute("DELETE FROM people WHERE id=?", (person_id,))
    con.execute("DELETE FROM group_summary WHERE kind=1 AND key=?", (person_id,))
    _finish(con, aid, [new_c], [])
    return {"ok": True, "action": aid, "cluster": new_c}


def rename(con, person_id: int, new_name: str) -> dict:
    new_name = new_name.strip()
    other = con.execute("SELECT id FROM people WHERE name=? COLLATE NOCASE AND id<>?", (new_name, person_id)).fetchone()
    if other:      # renaming onto an existing person = merge
        return merge(con, "person", person_id, "person", other[0])
    old = con.execute("SELECT name FROM people WHERE id=?", (person_id,)).fetchone()
    if not old or not new_name:
        return {"ok": False, "reason": "bad rename"}
    aid = _begin(con, "rename", f'Renamed "{old[0]}" to "{new_name}"')
    con.execute("INSERT INTO action_people(action_id,person_id,name) VALUES(?,?,?)", (aid, person_id, old[0]))
    con.execute("UPDATE people SET name=? WHERE id=?", (new_name, person_id))
    con.commit()
    return {"ok": True, "action": aid}


def last_action(con):
    row = con.execute("SELECT id, label FROM actions WHERE undone=0 ORDER BY id DESC LIMIT 1").fetchone()
    return {"id": row[0], "label": row[1]} if row else None


def undo(con) -> dict:
    """Revert the most recent edit that has not been undone."""
    a = con.execute("SELECT id, kind, label, new_person_id FROM actions WHERE undone=0 ORDER BY id DESC LIMIT 1").fetchone()
    if not a:
        return {"ok": False, "reason": "nothing to undo"}
    aid, kind, label, new_pid = a
    touched = con.execute("SELECT f.cluster_id, f.person_id, af.old_cluster, af.old_person FROM action_faces af "
                          "JOIN faces f ON f.id=af.face_id WHERE af.action_id=?", (aid,)).fetchall()
    clusters = {c for r in touched for c in (r[0], r[2]) if c is not None}
    persons = {p for r in touched for p in (r[1], r[3]) if p is not None}
    # a person row removed by the edit (merge / un-name) or renamed by it
    for pid, name in con.execute("SELECT person_id, name FROM action_people WHERE action_id=?", (aid,)).fetchall():
        if con.execute("SELECT 1 FROM people WHERE id=?", (pid,)).fetchone():
            con.execute("UPDATE people SET name=? WHERE id=?", (name, pid))
        else:
            con.execute("INSERT INTO people(id,name) VALUES(?,?)", (pid, name))
        persons.add(pid)
    con.execute("UPDATE faces SET person_id=(SELECT old_person FROM action_faces a WHERE a.action_id=? AND a.face_id=faces.id), "
                "cluster_id=(SELECT old_cluster FROM action_faces a WHERE a.action_id=? AND a.face_id=faces.id) "
                "WHERE id IN (SELECT face_id FROM action_faces WHERE action_id=?)", (aid, aid, aid))
    if new_pid is not None:
        con.execute("DELETE FROM people WHERE id=? AND NOT EXISTS (SELECT 1 FROM faces WHERE person_id=?)", (new_pid, new_pid))
        con.execute("DELETE FROM group_summary WHERE kind=1 AND key=?", (new_pid,))
    con.execute("UPDATE actions SET undone=1 WHERE id=?", (aid,))
    con.commit()
    refresh_summary(con, clusters=clusters, persons=persons)
    return {"ok": True, "label": label}
