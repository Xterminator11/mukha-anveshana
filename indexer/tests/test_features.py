import json
import sqlite3
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from mukha import actions, cluster, db, dups, search, watch, xmp
from mukha.config import Settings

D = 128
rng = np.random.default_rng(7)
CENTERS = {k: rng.normal(size=D) for k in "abcd"}


def emb(k, noise=0.05):
    return CENTERS[k] + rng.normal(scale=noise, size=D)


def add_photo(con, path=None, taken=None, phash=0, w=100, h=100, size=1000):
    path = path or f"/p/{con.execute('SELECT COUNT(*)+1 FROM photos').fetchone()[0]}.jpg"
    return con.execute("INSERT INTO photos(path,mtime,width,height,taken_at,phash,size) VALUES(?,0,?,?,?,?,?)",
                       (path, w, h, taken, phash, size)).lastrowid


def add_face(con, e, photo=None, person=None, cluster_id=None, taken=None, quality=1.0):
    photo = photo or add_photo(con, taken=taken)
    fid = con.execute("INSERT INTO faces(photo_id,x,y,w,h,person_id,cluster_id,quality) VALUES(?,?,?,?,?,?,?,?)",
                      (photo, .4, .3, .2, .3, person, cluster_id, quality)).lastrowid
    con.execute("INSERT INTO face_blobs(face_id,embedding) VALUES(?,?)", (fid, db.emb_to_blob(e)))
    return fid


@pytest.fixture
def con(tmp_path):
    return db.connect(tmp_path / "t.db")


def people(con):
    return {n: i for i, n in con.execute("SELECT id,name FROM people")}


def groups(con):
    return {tuple(r) for r in con.execute("SELECT kind,key,photo_count FROM group_summary")}


def state(con):
    return con.execute("SELECT id, person_id, cluster_id FROM faces ORDER BY id").fetchall()


# ---------------------------------------------------------------- merge / split / undo
def test_name_then_undo_restores_everything(con):
    for _ in range(3): add_face(con, emb("a"))
    cluster.recluster(con, Settings())
    before = state(con)
    cid = before[0][2]
    actions.name_cluster(con, cid, "Mom")
    assert "Mom" in people(con) and groups(con) == {(1, people(con)["Mom"], 3)}
    assert actions.undo(con)["ok"]
    assert state(con) == before and not people(con)
    assert groups(con) == {(0, cid, 3)}
    assert actions.undo(con)["ok"] is False


def test_merge_clusters_and_persons_and_undo(con):
    for k in "ab":
        for _ in range(2): add_face(con, emb(k))
    cluster.recluster(con, Settings())
    c = sorted({r[2] for r in state(con)})
    base = state(con)
    actions.merge(con, "cluster", c[0], "cluster", c[1])
    assert len({r[2] for r in state(con)}) == 1
    actions.undo(con)
    assert state(con) == base
    p1 = actions.name_cluster(con, c[0], "Mom"); p2 = actions.name_cluster(con, c[1], "Mother")
    named = state(con)
    actions.merge(con, "person", p2, "person", p1)           # Mother -> Mom
    assert list(people(con)) == ["Mom"] and groups(con) == {(1, p1, 4)}
    actions.undo(con)
    assert state(con) == named and set(people(con)) == {"Mom", "Mother"}
    assert groups(con) == {(1, p1, 2), (1, p2, 2)}


def test_cluster_into_person_either_direction(con):
    add_face(con, emb("a"), person=None, cluster_id=1)
    pid = con.execute("INSERT INTO people(name) VALUES('Dad')").lastrowid
    add_face(con, emb("b"), person=pid)
    actions.merge(con, "person", pid, "cluster", 1)          # dragging the person onto the cluster
    assert {r[1] for r in state(con)} == {pid}


def test_split_and_unname_and_rename(con):
    photos = [add_photo(con) for _ in range(4)]
    pid = con.execute("INSERT INTO people(name) VALUES('Bo')").lastrowid
    for p in photos: add_face(con, emb("a"), photo=p, person=pid)
    db.refresh_summary(con)
    r = actions.split(con, "person", pid, photos[:1])
    assert r["ok"] and r["faces"] == 1
    assert groups(con) == {(1, pid, 3), (0, r["cluster"], 1)}
    actions.undo(con)
    assert groups(con) == {(1, pid, 4)}
    assert actions.split(con, "person", pid, [])["ok"] is False
    out = actions.remove_name(con, pid)
    assert not people(con) and groups(con) == {(0, out["cluster"], 4)}
    actions.undo(con)
    assert people(con) == {"Bo": pid} and groups(con) == {(1, pid, 4)}
    actions.rename(con, pid, "Bobby")
    assert people(con) == {"Bobby": pid}
    actions.undo(con)
    assert people(con) == {"Bo": pid}


def test_undo_stack_order(con):
    for k in "ab": add_face(con, emb(k))
    cluster.recluster(con, Settings())
    c = sorted({r[2] for r in state(con)})
    actions.name_cluster(con, c[0], "A"); actions.name_cluster(con, c[1], "B")
    assert actions.last_action(con)["label"].endswith('"B"')
    actions.undo(con)
    assert set(people(con)) == {"A"} and actions.last_action(con)["label"].endswith('"A"')


# ---------------------------------------------------------------- incremental assignment
def test_assign_new_keeps_manual_groups(con):
    for k in "ab":
        for _ in range(3): add_face(con, emb(k))
    s = Settings()
    cluster.recluster(con, s)
    ca, cb = sorted({r[2] for r in state(con)})
    actions.merge(con, "cluster", cb, "cluster", ca)                 # user says: same person
    add_face(con, emb("a")); add_face(con, emb("b")); add_face(con, emb("c")); add_face(con, emb("c"))
    assert cluster.assign_new(con, s) == 4
    cl = [r[2] for r in state(con)]
    assert len(set(cl[:6])) == 1                                     # manual merge survived
    assert cl[6] == cl[7] == cl[0]                                   # new a and b joined the merged group
    assert cl[8] == cl[9] and cl[8] != cl[0]                         # new person c: own group
    assert (0, cl[0], 8) in groups(con) and (0, cl[8], 2) in groups(con)


def test_assign_new_prefers_named_people(con):
    for _ in range(3): add_face(con, emb("a"))
    s = Settings()
    cluster.recluster(con, s)
    pid = actions.name_cluster(con, state(con)[0][2], "Mom")
    add_face(con, emb("a"))
    cluster.assign_new(con, s)
    assert state(con)[-1][1] == pid and groups(con) == {(1, pid, 4)}


# ---------------------------------------------------------------- suggestions / age
def test_suggestion_and_age_slack(con):
    year = 365.25 * 86400
    now = 1_700_000_000
    adult = emb("a")
    for _ in range(3): add_face(con, adult + rng.normal(scale=.02, size=D), taken=now)
    cluster.recluster(con, Settings())
    pid = actions.name_cluster(con, state(con)[0][2], "Ravi")
    # a "child" cluster: embedding drifted so cosine distance ~0.65 — over the base 0.60 threshold
    v = adult / np.linalg.norm(adult)
    r = rng.normal(size=D); r -= r @ v * v; r /= np.linalg.norm(r)
    child = v * 0.35 + r * np.sqrt(1 - 0.35 ** 2)
    for _ in range(3): add_face(con, child + rng.normal(scale=.005, size=D), taken=now - 12 * year)
    s = Settings()
    cluster.assign_new(con, s)
    assert cluster.compute_suggestions(con, s) == 1
    sg = con.execute("SELECT person_id, distance, gap_years FROM suggestions").fetchone()
    assert sg[0] == pid and 0.60 < sg[1] < 0.70 and 11.5 < sg[2] < 12.5
    # same drift without a date gap is NOT suggested
    con.execute("UPDATE photos SET taken_at=?", (now,)); con.commit()
    assert cluster.compute_suggestions(con, s) == 0
    # confirming adds the cluster to Ravi and clears the suggestion
    con.execute("UPDATE photos SET taken_at=?", (now,))
    cl = con.execute("SELECT cluster_id FROM faces WHERE person_id IS NULL").fetchone()[0]
    actions.name_cluster(con, cl, "Ravi")
    assert groups(con) == {(1, pid, 6)} and not con.execute("SELECT * FROM suggestions").fetchall()


def test_dismissed_suggestion_stays_dismissed(con):
    for _ in range(3): add_face(con, emb("a", .01), taken=1)
    s = Settings()
    cluster.recluster(con, s)
    pid = actions.name_cluster(con, state(con)[0][2], "Ravi")
    for _ in range(2): add_face(con, emb("a", .3), taken=1)
    cluster.assign_new(con, Settings(auto_assign_distance=0.0))
    cluster.compute_suggestions(con, s)
    assert con.execute("SELECT person_id FROM suggestions").fetchone()[0] == pid
    con.execute("UPDATE suggestions SET dismissed=1"); con.commit()
    cluster.compute_suggestions(con, s)
    assert con.execute("SELECT dismissed FROM suggestions").fetchone()[0] == 1


# ---------------------------------------------------------------- search
def test_search_and_or_and_resolution(con):
    ids = {}
    for n in ("Mom", "Dad", "Priya", "Mohan"):
        ids[n] = con.execute("INSERT INTO people(name) VALUES(?)", (n,)).lastrowid
    both, mom, dad, priya = (add_photo(con, taken=t) for t in (1, 2, 3, 4))
    for ph, who in ((both, "Mom"), (both, "Dad"), (mom, "Mom"), (dad, "Dad"), (priya, "Priya")):
        add_face(con, emb("a"), photo=ph, person=ids[who])
    ids_of = lambda q: [p[0] for p in search.search(con, q).photos]
    assert ids_of("Mom AND Dad") == [both]
    assert ids_of("mom and dad") == [both] and ids_of("Mom, Dad") == [both] and ids_of("Mom & Dad") == [both]
    assert ids_of("Mom") == [both, mom]
    assert ids_of("Dad or Priya") == [both, dad, priya]
    assert ids_of("Mom and Dad or Priya") == [both, priya]
    assert ids_of("pri") == [priya]                          # unique prefix
    r = search.search(con, "Mo and Dad")                    # Mo: Mom / Mohan
    assert r.ambiguous == {"Mo": ["Mom", "Mohan"]} and r.photos == []
    assert search.search(con, "Nobody and Mom").unknown == ["Nobody"]
    assert search.parse("A and B or C") == [["A", "B"], ["C"]]


# ---------------------------------------------------------------- duplicates
def test_duplicates(con):
    base = 0x0F0F_1234_ABCD_5678
    sgn = lambda v: v - (1 << 64) if v >= 1 << 63 else v
    a = add_photo(con, "/x/a.jpg", taken=1000, phash=sgn(base), w=4000, h=3000, size=5)
    b = add_photo(con, "/x/b.jpg", taken=1001, phash=sgn(base ^ 0b101), w=2000, h=1500, size=3)      # burst neighbour, 2 bits
    c = add_photo(con, "/y/c.jpg", taken=1002, phash=sgn(base ^ (0xFF << 20)), w=4000, h=3000)       # 8 bits: different
    d = add_photo(con, "/x/d.jpg", taken=9000, phash=sgn(base), w=10, h=10)                           # same hash, hours later
    e = add_photo(con, "/x/e.cr3", taken=1003, phash=sgn(base), w=4000, h=3000)                      # RAW...
    f = add_photo(con, "/x/e.jpg", taken=1003, phash=sgn(base), w=4000, h=3000)                      # ...and its JPEG: not a dup of each other
    assert dups.find_duplicates(con, Settings()) == 1
    rows = {r[0]: r[1:] for r in con.execute("SELECT photo_id, group_id, is_best, dist FROM dup_groups")}
    assert set(rows) == {a, b, e, f}          # e/f are linked through a/b, but c and d are not
    assert rows[a][1] == 0 or rows[a][1] == 1
    best = [p for p, r in rows.items() if r[1] == 1]
    assert len(best) == 1 and best[0] in (a, e, f) and rows[b][1] == 0


# ---------------------------------------------------------------- XMP
def make_jpeg(path, size=(64, 48)):
    Image.new("RGB", size, (120, 80, 40)).save(path, "JPEG")


def seed_named(con, path, names=("Mom", "Dad")):
    ph = add_photo(con, str(path), w=64, h=48)
    for n in names:
        pid = people(con).get(n) or con.execute("INSERT INTO people(name) VALUES(?)", (n,)).lastrowid
        add_face(con, emb("a"), photo=ph, person=pid)
    return ph


def test_xmp_raw_sidecar_merges_existing(con, tmp_path):
    raw = tmp_path / "IMG_1.cr3"; raw.write_bytes(b"not really raw")
    sc = tmp_path / "IMG_1.xmp"
    sc.write_bytes(b'''<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/" xmp:Rating="4">
<dc:subject><rdf:Bag><rdf:li>holiday</rdf:li></rdf:Bag></dc:subject></rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>''')
    seed_named(con, raw)
    st = xmp.write_all(con, 0)
    assert st["written"] == 1
    t = sc.read_text()
    assert 'xmp:Rating="4"' in t and "holiday" in t                   # Lightroom's data survived
    assert "Mom" in t and "Dad" in t and "mwg-rs:Regions" in t and "PersonInImage" in t
    assert xmp.write_all(con, 0)["written"] == 0                       # nothing changed: nothing rewritten
    # un-naming Dad removes only what we wrote
    dad = people(con)["Dad"]
    actions.remove_name(con, dad)
    assert xmp.write_all(con, 0)["written"] == 1
    t = sc.read_text()
    assert "Dad" not in t and "Mom" in t and "holiday" in t and 'xmp:Rating="4"' in t


def test_xmp_jpeg_only_when_enabled_and_image_still_valid(con, tmp_path):
    jp = tmp_path / "a.jpg"; make_jpeg(jp)
    orig = jp.read_bytes()
    seed_named(con, jp)
    assert xmp.write_all(con, 0) == {"written": 0, "skipped_jpeg": 1, "missing": 0, "failed": 0}
    assert jp.read_bytes() == orig and not list(tmp_path.glob("*.xmp"))
    assert xmp.write_all(con, 1)["written"] == 1
    data = jp.read_bytes()
    assert b"<rdf:li>Mom</rdf:li>" in xmp.jpeg_read_xmp(data) and b"mwg-rs:Name" in xmp.jpeg_read_xmp(data)
    with Image.open(jp) as im:
        assert im.size == (64, 48)
        im.load()
    assert not list(tmp_path.glob("*.mukha-tmp"))
    # DB mtime follows the file so the next scan does not treat it as changed
    assert con.execute("SELECT mtime FROM photos").fetchone()[0] == jp.stat().st_mtime
    xmp.write_all(con, 1)
    ph = con.execute("SELECT id FROM photos").fetchone()[0]
    con.execute("DELETE FROM faces WHERE photo_id=?", (ph,)); con.commit()
    assert xmp.write_all(con, 1)["written"] == 1                       # names removed again
    assert b"Mom" not in jp.read_bytes()


# ---------------------------------------------------------------- watching
def test_pending_debounces_and_filters(tmp_path):
    f = tmp_path / "a.jpg"; f.write_bytes(b"1")
    p = watch.Pending(settle=3)
    p.event("created", str(f), False, now=100); p.event("created", str(tmp_path / "notes.txt"), False, now=100)
    p.event("created", str(tmp_path / ".hidden.jpg"), False, now=100)
    assert p.ready(now=101)[0] == []                       # too fresh
    f.write_bytes(b"12345")                                # still being written
    assert p.ready(now=104)[0] == []
    assert p.ready(now=108)[0] == [f]
    p.event("created", str(f), False, now=200); p.event("deleted", str(f), False, now=201)
    changed, gone, *_ = p.ready(now=300)
    assert changed == [] and gone == {str(f)}


class FakeEngine:
    """Colour of the photo decides who is in it."""
    COLOURS = {"a": (250, 10, 10), "b": (10, 250, 10)}

    def analyze(self, rgb):
        m = rgb.reshape(-1, 3).mean(0)
        for k, c in self.COLOURS.items():
            if np.abs(m - c).max() < 20:
                yield (10, 10, 40, 40), 0.99, 99.0, CENTERS[k] / np.linalg.norm(CENTERS[k]) + rng.normal(scale=.01, size=D), b""


def test_watch_batch_end_to_end(con, tmp_path):
    from mukha.scan import index_paths
    eng = FakeEngine()
    s = Settings(strictness=0.0)
    con.execute("INSERT INTO settings VALUES('strictness',0)"); con.commit()

    def shot(name, colour):
        p = tmp_path / name
        Image.new("RGB", (200, 200), colour).save(p, "JPEG", quality=95)
        return p
    first = [shot(f"a{i}.jpg", FakeEngine.COLOURS["a"]) for i in range(3)]
    index_paths(con, first, eng, log=lambda *_: None)
    cluster.recluster(con, s)
    actions.name_cluster(con, state(con)[0][2], "Mom")
    con.execute("INSERT INTO folders VALUES(?)", (str(tmp_path),)); con.commit()

    new = [shot("new_a.jpg", FakeEngine.COLOURS["a"]), shot("new_b.jpg", FakeEngine.COLOURS["b"])]
    stats = watch.process_batch(con, eng, new, log=lambda *_: None)
    assert stats["indexed"] == 2 and stats["faces"] == 2
    mom = people(con)["Mom"]
    assert con.execute("SELECT COUNT(*) FROM faces WHERE person_id=?", (mom,)).fetchone()[0] == 4   # recognised automatically
    assert (0, con.execute("SELECT cluster_id FROM faces WHERE person_id IS NULL").fetchone()[0], 1) in groups(con)
    assert con.execute("SELECT taken_at, phash FROM photos WHERE path LIKE '%new_a%'").fetchone()[1] is not None
    # a deleted file disappears from the index and from the group counts
    new[0].unlink()
    stats = watch.process_batch(con, eng, [], gone=[str(new[0])], log=lambda *_: None)
    assert stats["removed"] == 1 and (1, mom, 3) in groups(con)
    # re-indexing an unchanged file does nothing
    assert watch.process_batch(con, eng, first, log=lambda *_: None)["faces"] == 0


def test_v2_database_upgrades_in_place(tmp_path):
    p = tmp_path / "v2.db"
    c = db.connect(p)
    c.execute("DROP TABLE dup_groups"); c.execute("DROP TABLE actions")
    c.execute("DROP INDEX photos_taken")
    c.execute("ALTER TABLE photos DROP COLUMN phash"); c.execute("ALTER TABLE photos DROP COLUMN taken_at"); c.execute("ALTER TABLE photos DROP COLUMN size")
    c.commit(); c.close()
    c = db.connect(p)
    cols = {r[1] for r in c.execute("PRAGMA table_info(photos)")}
    assert {"taken_at", "phash", "size"} <= cols
    assert c.execute("SELECT COUNT(*) FROM actions").fetchone()[0] == 0


# ---------------------------------------------------------------- suggestions from metadata and contacts
LR_SIDECAR = b'''<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:mwg-rs="http://www.metadataworkinggroup.com/schemas/regions/"
 xmlns:stArea="http://ns.adobe.com/xmp/sType/Area#" xmlns:stDim="http://ns.adobe.com/xap/1.0/sType/Dimensions#">
<mwg-rs:Regions rdf:parseType="Resource"><mwg-rs:AppliedToDimensions stDim:w="200" stDim:h="200" stDim:unit="pixel"/>
<mwg-rs:RegionList><rdf:Bag>
<rdf:li><rdf:Description mwg-rs:Name="Asha" mwg-rs:Type="Face"><mwg-rs:Area stArea:x="0.5" stArea:y="0.5" stArea:w="0.4" stArea:h="0.4" stArea:unit="normalized"/></rdf:Description></rdf:li>
<rdf:li><rdf:Description mwg-rs:Name="A pet" mwg-rs:Type="Pet"><mwg-rs:Area stArea:x="0.1" stArea:y="0.1" stArea:w="0.1" stArea:h="0.1" stArea:unit="normalized"/></rdf:Description></rdf:li>
</rdf:Bag></mwg-rs:RegionList></mwg-rs:Regions></rdf:Description></rdf:RDF></x:xmpmeta>'''


def test_read_regions_lightroom_and_our_own_output(tmp_path):
    img = tmp_path / "a.cr3"; img.write_bytes(b"x")
    (tmp_path / "a.xmp").write_bytes(LR_SIDECAR)
    assert xmp.read_regions(img) == [{"name": "Asha", "cx": .5, "cy": .5, "w": .4, "h": .4}]   # pets ignored
    mine = tmp_path / "b.cr3"; mine.write_bytes(b"x")
    (tmp_path / "b.xmp").write_bytes(xmp.merge_xmp(None, ["Mom"], [{"name": "Mom", "cx": .3, "cy": .4, "w": .1, "h": .2}], (10, 10), []))
    assert xmp.read_regions(mine)[0]["name"] == "Mom"


def test_metadata_names_become_suggestions_even_for_unknown_people(con, tmp_path):
    from mukha.scan import index_paths
    con.execute("INSERT INTO settings VALUES('strictness',0)"); con.commit()
    paths = []
    for i in range(3):
        p = tmp_path / f"a{i}.jpg"
        Image.new("RGB", (200, 200), FakeEngine.COLOURS["a"]).save(p, "JPEG", quality=95)
        (tmp_path / f"a{i}.xmp").write_bytes(LR_SIDECAR) if i < 2 else None     # two of three photos already labelled in Lightroom
        paths.append(p)
    index_paths(con, paths, FakeEngine(), log=lambda *_: None)
    assert con.execute("SELECT COUNT(*) FROM face_hints").fetchone()[0] == 0     # FakeEngine face box (10..50px) is outside Asha's region
    # move the detected face under Asha's region and re-import
    con.execute("UPDATE faces SET x=.4, y=.4, w=.2, h=.2")
    for pid, path in con.execute("SELECT id, path FROM photos").fetchall():
        xmp.import_hints(con, pid, Path(path))
    assert con.execute("SELECT COUNT(*) FROM face_hints").fetchone()[0] == 2
    cluster.recluster(con, Settings())
    assert cluster.compute_suggestions(con, Settings()) == 1
    row = con.execute("SELECT name, person_id, source FROM suggestions").fetchone()
    assert row == ("Asha", None, "xmp")                                           # nobody named Asha yet: still offered


def test_contact_photo_suggestion_and_folder_reader(con, tmp_path):
    from mukha import contacts
    ref = tmp_path / "refs"; ref.mkdir()
    Image.new("RGB", (80, 80), FakeEngine.COLOURS["b"]).save(ref / "Ravi_Kumar 2.jpg")
    Image.new("RGB", (80, 80), (1, 2, 3)).save(ref / "Nobody.jpg")          # no face found: ignored
    items = contacts.read_folder(str(ref))
    assert [n for n, _ in items] == ["Nobody", "Ravi Kumar"]
    assert contacts.add_references(con, items, FakeEngine(), "folder", log=lambda *_: None) == 1
    for _ in range(3): add_face(con, CENTERS["b"] / np.linalg.norm(CENTERS["b"]) + rng.normal(scale=.01, size=D))
    cluster.recluster(con, Settings())
    assert cluster.compute_suggestions(con, Settings()) == 1
    assert con.execute("SELECT name, source FROM suggestions").fetchone() == ("Ravi Kumar", "contacts")
    # once a person called Ravi Kumar exists the suggestion points at them
    pid = con.execute("INSERT INTO people(name) VALUES('ravi kumar')").lastrowid; con.commit()
    cluster.compute_suggestions(con, Settings())
    assert con.execute("SELECT person_id FROM suggestions").fetchone()[0] == pid


def test_macos_contacts_reader_on_synthetic_db(tmp_path):
    from mukha import contacts
    d = tmp_path / "Sources" / "X"; d.mkdir(parents=True)
    c = sqlite3.connect(d / "AddressBook-v22.abcddb")
    c.execute("CREATE TABLE ZABCDRECORD(ZFIRSTNAME TEXT, ZLASTNAME TEXT, ZUNIQUEID TEXT, ZIMAGEDATA BLOB, ZTHUMBNAILIMAGEDATA BLOB)")
    import io
    buf = io.BytesIO(); Image.new("RGB", (8, 8)).save(buf, "JPEG")
    c.execute("INSERT INTO ZABCDRECORD VALUES('Ravi','K','U1:ABPerson',NULL,?)", (b"\x01" + buf.getvalue(),))
    c.execute("INSERT INTO ZABCDRECORD VALUES('No','Photo','U2:ABPerson',NULL,NULL)")
    c.commit(); c.close()
    got = contacts.read_macos_contacts(str(tmp_path))
    assert [n for n, _ in got] == ["Ravi K"] and got[0][1][:3] == b"\xff\xd8\xff"
