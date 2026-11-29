import argparse

from . import cluster, db, scan as scanmod


def main():
    ap = argparse.ArgumentParser(prog="mukha")
    ap.add_argument("--db", default="mukha.db")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scan"); sc.add_argument("folders", nargs="+")
    sub.add_parser("cluster")
    nm = sub.add_parser("name"); nm.add_argument("cluster_id", type=int); nm.add_argument("name")
    st = sub.add_parser("set"); st.add_argument("key"); st.add_argument("value", type=float)
    a = ap.parse_args()
    con = db.connect(a.db)
    if a.cmd == "scan":
        from .faces import FaceEngine
        n = scanmod.scan(con, a.folders, FaceEngine())
        print("Grouping similar faces…")
        cluster.recluster(con, db.load_settings(con))
        print("Grouping done.")
    elif a.cmd == "cluster":
        cluster.recluster(con, db.load_settings(con))
    elif a.cmd == "name":
        cluster.name_cluster(con, a.cluster_id, a.name)
    elif a.cmd == "set":
        db.save_setting(con, a.key, a.value)
