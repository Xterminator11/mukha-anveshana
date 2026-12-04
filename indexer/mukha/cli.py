import argparse
import json
import sys

# numpy / scipy / the face model are imported lazily inside commands so quick edits
# (merge, undo, search) from the app start in a fraction of a second.


def _group(s: str):
    kind, _, key = s.partition(":")
    if kind not in ("person", "cluster") or not key.isdigit():
        raise argparse.ArgumentTypeError("expected person:<id> or cluster:<id>")
    return kind, int(key)


def _out(obj) -> None:
    print(json.dumps(obj), flush=True)


def regroup_and_refresh(con, s, log=print) -> None:
    """After indexing: group new faces, refresh suggestions and duplicate groups."""
    from . import cluster, dups
    has_groups = con.execute("SELECT 1 FROM group_summary LIMIT 1").fetchone()
    log("Grouping similar faces…")
    if has_groups:
        cluster.assign_new(con, s)     # keeps your names, merges and splits
    else:
        cluster.recluster(con, s)
    n = cluster.compute_suggestions(con, s)
    log(f"Grouping done. {n} name suggestion(s).")
    log(f"Finding duplicates… {dups.find_duplicates(con, s)} group(s).")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mukha")
    ap.add_argument("--db", default="mukha.db")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scan", help="index folders, group faces"); sc.add_argument("folders", nargs="+")
    sub.add_parser("cluster", help="re-group ALL unnamed faces from scratch (drops your unnamed merges/splits and the undo history)")
    sub.add_parser("suggest", help="refresh 'Is this …?' name suggestions")
    sub.add_parser("dups", help="refresh duplicate / burst groups")
    nm = sub.add_parser("name"); nm.add_argument("cluster_id", type=int); nm.add_argument("name")
    mg = sub.add_parser("merge", help="merge SRC into DST (person:<id> / cluster:<id>)"); mg.add_argument("src", type=_group); mg.add_argument("dst", type=_group)
    sp = sub.add_parser("split", help="move a group's faces in these photos into a new group"); sp.add_argument("group", type=_group); sp.add_argument("--photos", type=int, nargs="+", required=True)
    un = sub.add_parser("unname", help="take a name back"); un.add_argument("person_id", type=int)
    rn = sub.add_parser("rename"); rn.add_argument("person_id", type=int); rn.add_argument("name")
    sub.add_parser("undo", help="undo the last naming/merge/split")
    se = sub.add_parser("search", help='e.g. "Mom AND Dad"'); se.add_argument("query")
    xm = sub.add_parser("xmp", help="write names into XMP sidecars (and JPEGs with --embed-jpeg)"); xm.add_argument("--embed-jpeg", action="store_true")
    ct = sub.add_parser("contacts", help="use Contacts photos (or a folder of 'Name.jpg' portraits) to suggest names")
    ct.add_argument("--folder")
    sub.add_parser("import-hints", help="read existing face names (Lightroom/MWG XMP) for photos indexed earlier")
    wa = sub.add_parser("watch", help="index new photos as they arrive"); wa.add_argument("folders", nargs="*")
    st = sub.add_parser("set"); st.add_argument("key"); st.add_argument("value", type=float)
    a = ap.parse_args(argv)

    from . import db
    con = db.connect(a.db)
    s = db.load_settings(con)
    if a.cmd == "scan":
        from . import scan as scanmod
        from .faces import FaceEngine
        scanmod.scan(con, a.folders, FaceEngine())
        regroup_and_refresh(con, s)
    elif a.cmd == "cluster":
        from . import cluster
        cluster.recluster(con, s)
        cluster.compute_suggestions(con, s)
    elif a.cmd == "suggest":
        from . import cluster
        print(cluster.compute_suggestions(con, s), "suggestion(s)")
    elif a.cmd == "dups":
        from . import dups
        print(dups.find_duplicates(con, s), "duplicate group(s)")
    elif a.cmd == "name":
        from . import actions
        _out({"ok": True, "person": actions.name_cluster(con, a.cluster_id, a.name)})
    elif a.cmd == "merge":
        from . import actions
        _out(actions.merge(con, *a.src, *a.dst))
    elif a.cmd == "split":
        from . import actions
        _out(actions.split(con, *a.group, a.photos))
    elif a.cmd == "unname":
        from . import actions
        _out(actions.remove_name(con, a.person_id))
    elif a.cmd == "rename":
        from . import actions
        _out(actions.rename(con, a.person_id, a.name))
    elif a.cmd == "undo":
        from . import actions
        _out(actions.undo(con))
    elif a.cmd == "search":
        from . import search
        r = search.search(con, a.query)
        _out({"photos": [{"id": i, "path": p, "taken_at": t} for i, p, t in r.photos],
              "unknown": r.unknown, "ambiguous": r.ambiguous})
    elif a.cmd == "xmp":
        from . import xmp
        _out(xmp.write_all(con, 1 if a.embed_jpeg else int(s.xmp_mode)))
    elif a.cmd == "contacts":
        from . import cluster, contacts
        from .faces import FaceEngine
        items = contacts.read_folder(a.folder) if a.folder else contacts.read_macos_contacts()
        if not items:
            sys.exit("No contact photos found." + ("" if a.folder else " Give Terminal Full Disk Access, or export photos and use --folder."))
        n = contacts.add_references(con, items, FaceEngine(), "folder" if a.folder else "contacts")
        _out({"references": n, "suggestions": cluster.compute_suggestions(con, s)})
    elif a.cmd == "import-hints":
        from pathlib import Path
        from . import cluster, xmp
        n = 0
        for pid, path in con.execute("SELECT id, path FROM photos WHERE id IN (SELECT photo_id FROM faces)").fetchall():
            n += xmp.import_hints(con, pid, Path(path))
        con.commit()
        _out({"hints": n, "suggestions": cluster.compute_suggestions(con, s)})
    elif a.cmd == "watch":
        from . import watch as watchmod
        from .faces import FaceEngine
        folders = a.folders or [r[0] for r in con.execute("SELECT path FROM folders")]
        if not folders:
            sys.exit("No folders to watch: run `mukha scan <folder>` first.")
        watchmod.watch(con, folders, FaceEngine)
    elif a.cmd == "set":
        db.save_setting(con, a.key, a.value)


if __name__ == "__main__":
    main()
