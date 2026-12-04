"""Keep the index current: watch the chosen folders and index photos as they arrive.

New files are debounced (a big RAW copy emits many events) and only processed once their size has stopped
changing. Each batch indexes new/changed images, forgets deleted ones, places the new faces in existing
groups (never disturbing your merges/splits), refreshes name suggestions and duplicate groups, and
updates XMP for people that were recognised automatically.
"""
import os
import time
from pathlib import Path

from . import cluster, dups, xmp
from .config import IMAGE_EXTS
from .db import load_settings, refresh_summary
from .images import iter_images
from .scan import index_paths


def _is_image(p: str) -> bool:
    n = os.path.basename(p)
    return Path(p).suffix.lower() in IMAGE_EXTS and not n.startswith(".")


class Pending:
    """Collects raw file-system events and releases paths that have settled."""

    def __init__(self, settle: float = 3.0):
        self.settle = settle
        self.changed: dict[str, tuple[float, int]] = {}   # path -> (last event time, last size seen)
        self.deleted: set[str] = set()
        self.dirs_added: set[str] = set()
        self.dirs_removed: set[str] = set()

    def event(self, kind: str, path: str, is_dir: bool, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        if is_dir:
            (self.dirs_added if kind in ("created", "moved_to") else self.dirs_removed if kind in ("deleted", "moved_from") else set()).add(path)
            return
        if not _is_image(path):
            return
        if kind in ("deleted", "moved_from"):
            self.changed.pop(path, None)
            self.deleted.add(path)
        else:
            self.deleted.discard(path)
            self.changed[path] = (now, -1)

    def ready(self, now: float | None = None):
        """-> (paths to index, paths to forget, dirs added, dirs removed); keeps unsettled files pending."""
        now = now if now is not None else time.time()
        out = []
        for p, (t, size) in list(self.changed.items()):
            try:
                cur = os.stat(p).st_size
            except OSError:
                del self.changed[p]
                continue
            if now - t >= self.settle and cur == size:
                out.append(Path(p)); del self.changed[p]
            else:
                self.changed[p] = (t if cur == size else now, cur)
        gone, da, dr = self.deleted, self.dirs_added, self.dirs_removed
        self.deleted, self.dirs_added, self.dirs_removed = set(), set(), set()
        return out, gone, da, dr


def forget(con, paths=(), dirs=()) -> int:
    """Remove deleted/moved photos from the index and refresh the groups they were in."""
    ids = []
    for p in paths:
        ids += [r[0] for r in con.execute("SELECT id FROM photos WHERE path=?", (str(p),))]
    for d in dirs:
        pre = str(d).rstrip("/") + "/"
        ids += [r[0] for r in con.execute("SELECT id FROM photos WHERE substr(path,1,?)=?", (len(pre), pre))]
    if not ids:
        return 0
    marks = ",".join("?" * len(ids))
    clusters = [r[0] for r in con.execute(f"SELECT DISTINCT cluster_id FROM faces WHERE photo_id IN ({marks}) AND cluster_id IS NOT NULL", ids)]
    persons = [r[0] for r in con.execute(f"SELECT DISTINCT person_id FROM faces WHERE photo_id IN ({marks}) AND person_id IS NOT NULL", ids)]
    con.execute(f"DELETE FROM photos WHERE id IN ({marks})", ids)
    con.commit()
    refresh_summary(con, clusters=clusters, persons=persons)
    return len(ids)


def process_batch(con, engine, changed, gone=(), dirs_added=(), dirs_removed=(), log=print) -> dict:
    """Bring the index up to date for one settled batch of file-system changes."""
    s = load_settings(con)
    paths = list(changed)
    for d in dirs_added:
        paths += list(iter_images([d]))
    removed = forget(con, gone, dirs_removed)
    before = con.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    faces = index_paths(con, paths, engine, log=lambda *_: None) if paths else 0
    after = con.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    placed = cluster.assign_new(con, s) if faces else 0
    if placed:
        cluster.compute_suggestions(con, s)
    if paths or removed:
        dups.find_duplicates(con, s)
    wrote = xmp.write_all(con, int(s.xmp_mode), log)["written"] if (placed or removed) else 0
    stats = {"indexed": max(after - before, 0) if paths else 0, "faces": faces, "removed": removed, "xmp": wrote}
    if any(stats.values()):
        log(f"watch: +{stats['indexed']} photos, {faces} faces, -{removed} removed, {wrote} xmp updated")
    return stats


def watch(con, folders, engine_factory, log=print, poll: float = 1.0, stop=lambda: False) -> None:
    """Block, indexing new photos until `stop()` is true. The face model loads on first use."""
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    pend = Pending()

    class H(FileSystemEventHandler):
        def on_any_event(self, e):
            kind = e.event_type
            if kind == "moved":
                pend.event("moved_from", e.src_path, e.is_directory)
                pend.event("moved_to", e.dest_path, e.is_directory)
            elif kind in ("created", "modified", "deleted"):
                pend.event(kind, e.src_path, e.is_directory)

    obs = Observer()
    for f in folders:
        obs.schedule(H(), str(f), recursive=True)
    obs.start()
    engine = None
    log(f"Watching {len(folders)} folder(s) for new photos…")
    try:
        # catch up on anything that arrived while the app was closed
        existing = list(iter_images(folders))
        if existing:
            engine = engine_factory()
            process_batch(con, engine, existing, log=log)
        while not stop():
            time.sleep(poll)
            changed, gone, da, dr = pend.ready()
            if changed or gone or da or dr:
                if (changed or da) and engine is None:
                    engine = engine_factory()
                process_batch(con, engine, changed, gone, da, dr, log=log)
    finally:
        obs.stop()
        obs.join()
