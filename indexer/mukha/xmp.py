"""Write people's names into photo metadata (XMP) so Lightroom, Photos, Bridge… can read them.

* RAW (and other non-JPEG) files get a sidecar `IMG_0001.xmp` next to them; the original is never touched.
* JPEGs are only modified if the admin setting `xmp_mode` is 1: the XMP packet is spliced into the file
  without re-encoding the image, written to a temp file and swapped in atomically.
* Existing XMP (Lightroom develop settings, ratings, other keywords, other people's face regions) is
  merged, not replaced: only the names this app wrote earlier are updated or removed.

Names go to `dc:subject` (keywords), `Iptc4xmpExt:PersonInImage`, and MWG face regions (`mwg-rs:Regions`).
"""
import json
import os
import xml.etree.ElementTree as ET
from pathlib import Path

NS = {
    "x": "adobe:ns:meta/", "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "dc": "http://purl.org/dc/elements/1.1/", "Iptc4xmpExt": "http://iptc.org/std/Iptc4xmpExt/2008-02-29/",
    "mwg-rs": "http://www.metadataworkinggroup.com/schemas/regions/",
    "stArea": "http://ns.adobe.com/xmp/sType/Area#", "stDim": "http://ns.adobe.com/xap/1.0/sType/Dimensions#",
}
for _p, _u in NS.items():
    ET.register_namespace(_p, _u)
XMP_ID = b"http://ns.adobe.com/xap/1.0/\x00"


def q(tag: str) -> str:
    p, n = tag.split(":")
    return "{%s}%s" % (NS[p], n)


def _bag(desc, tag, kind="Bag"):
    el = desc.find(q(tag))
    if el is None:
        el = ET.SubElement(desc, q(tag))
    for old in list(el):
        if old.tag != q("rdf:" + kind):          # e.g. an rdf:Seq or Alt: normalise to a Bag
            items = [li.text for li in old.iter(q("rdf:li"))]
            el.remove(old)
            b = ET.SubElement(el, q("rdf:Bag"))
            for t in items:
                ET.SubElement(b, q("rdf:li")).text = t
    b = el.find(q("rdf:Bag"))
    if b is None:
        b = ET.SubElement(el, q("rdf:Bag"))
    return el, b


def _set_bag(desc, tag, names: list[str], prev: list[str]) -> None:
    el, bag = _bag(desc, tag)
    have = {li.text for li in bag.findall(q("rdf:li"))}
    for li in list(bag):
        if li.text in prev and li.text not in names:
            bag.remove(li)
    for n in names:
        if n not in have:
            ET.SubElement(bag, q("rdf:li")).text = n
    if len(bag) == 0:
        desc.remove(el)


def merge_xmp(existing: bytes | None, names: list[str], regions: list[dict], dims: tuple[int, int], prev: list[str]) -> bytes:
    """Return a new XMP packet: `existing` with our people data replaced. `prev` = names we wrote before."""
    if existing:
        root = _parse_keeping_prefixes(_strip_xpacket(existing))
    else:
        root = ET.Element(q("x:xmpmeta"))
    rdf = root.find(q("rdf:RDF"))
    if rdf is None:
        rdf = ET.SubElement(root, q("rdf:RDF"))
    desc = rdf.find(q("rdf:Description"))
    if desc is None:
        desc = ET.SubElement(rdf, q("rdf:Description"), {q("rdf:about"): ""})
    _set_bag(desc, "dc:subject", names, prev)
    _set_bag(desc, "Iptc4xmpExt:PersonInImage", names, prev)
    # face regions: drop ours (by name), keep anybody else's, append current ones
    old = desc.find(q("mwg-rs:Regions"))
    foreign = []
    if old is not None:
        for li in old.iter(q("rdf:li")):
            nm = li.find(q("mwg-rs:Name"))
            if nm is not None and nm.text in set(prev) | set(names):
                continue
            foreign.append(li)
        desc.remove(old)
    if regions or foreign:
        r = ET.SubElement(desc, q("mwg-rs:Regions"), {q("rdf:parseType"): "Resource"})
        ET.SubElement(r, q("mwg-rs:AppliedToDimensions"),
                      {q("stDim:w"): str(dims[0]), q("stDim:h"): str(dims[1]), q("stDim:unit"): "pixel"})
        lst = ET.SubElement(ET.SubElement(r, q("mwg-rs:RegionList")), q("rdf:Bag"))
        for li in foreign:
            lst.append(li)
        for g in regions:
            li = ET.SubElement(lst, q("rdf:li"), {q("rdf:parseType"): "Resource"})
            ET.SubElement(li, q("mwg-rs:Name")).text = g["name"]
            ET.SubElement(li, q("mwg-rs:Type")).text = "Face"
            ET.SubElement(li, q("mwg-rs:Area"), {q("stArea:x"): "%.5f" % g["cx"], q("stArea:y"): "%.5f" % g["cy"],
                                                 q("stArea:w"): "%.5f" % g["w"], q("stArea:h"): "%.5f" % g["h"],
                                                 q("stArea:unit"): "normalized"})
    body = ET.tostring(root, encoding="utf-8")
    return b'<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>\n' + body + b'\n<?xpacket end="w"?>'


def _parse_keeping_prefixes(xml: bytes):
    """Parse while registering the file's own namespace prefixes (xmp:, crs:, exif:…) so they survive the rewrite."""
    import io
    root = None
    for ev, val in ET.iterparse(io.BytesIO(xml), events=("start-ns", "start")):
        if ev == "start-ns":
            prefix, uri = val
            if prefix and not prefix.startswith("ns"):
                ET.register_namespace(prefix, uri)
        elif root is None:
            root = val
    return root


def _strip_xpacket(data: bytes) -> bytes:
    """ElementTree can't parse the <?xpacket?> processing instructions' padding reliably: cut to the xmpmeta element."""
    a = data.find(b"<x:xmpmeta")
    b = data.rfind(b"</x:xmpmeta>")
    return data[a:b + len(b"</x:xmpmeta>")] if a >= 0 and b >= 0 else data


# ---------------------------------------------------------------- JPEG segment splice
def jpeg_read_xmp(data: bytes) -> bytes | None:
    r = _jpeg_find(data)
    return data[r[0] + 4 + len(XMP_ID):r[1]] if r and r[2] else None


def _jpeg_find(data: bytes):
    """(start, end, found_existing_xmp). If not found, start=end=where a new APP1 should go."""
    if data[:2] != b"\xff\xd8":
        return None
    pos, insert_at = 2, 2
    while pos + 4 <= len(data) and data[pos] == 0xFF:
        m = data[pos + 1]
        if m in (0xDA, 0xD9):
            break
        if m == 0x01 or 0xD0 <= m <= 0xD8:
            pos += 2
            continue
        ln = int.from_bytes(data[pos + 2:pos + 4], "big")
        if m == 0xE1 and data[pos + 4:pos + 4 + len(XMP_ID)] == XMP_ID:
            return pos, pos + 2 + ln, True
        if m in (0xE0, 0xE1):
            insert_at = pos + 2 + ln
        pos += 2 + ln
    return insert_at, insert_at, False


def jpeg_write_xmp(data: bytes, xml: bytes) -> bytes | None:
    r = _jpeg_find(data)
    seg_len = 2 + len(XMP_ID) + len(xml)
    if r is None or seg_len > 0xFFFF:
        return None
    seg = b"\xff\xe1" + seg_len.to_bytes(2, "big") + XMP_ID + xml
    return data[:r[0]] + seg + data[r[1]:]


# ---------------------------------------------------------------- driver
def _people_by_photo(con):
    out: dict[int, list] = {}
    for pid, name, x, y, w, h in con.execute(
            "SELECT f.photo_id, p.name, f.x, f.y, f.w, f.h FROM faces f JOIN people p ON p.id=f.person_id "
            "WHERE p.name IS NOT NULL ORDER BY f.photo_id"):
        out.setdefault(pid, []).append({"name": name, "cx": x + w / 2, "cy": y + h / 2, "w": w, "h": h})
    return out


def write_all(con, mode: int = 0, log=print) -> dict:
    """Bring every photo's XMP in line with the current names. Only touches photos whose names changed."""
    from .config import RAW_EXTS
    by_photo = _people_by_photo(con)
    state = {r[0]: json.loads(r[1]) for r in con.execute("SELECT photo_id, names FROM xmp_state")}
    stats = {"written": 0, "skipped_jpeg": 0, "missing": 0, "failed": 0}
    todo = set(by_photo) | {p for p, n in state.items() if n}
    for pid in sorted(todo):
        regions = by_photo.get(pid, [])
        names = sorted({g["name"] for g in regions})
        prev = state.get(pid, [])
        if names == prev:
            continue
        row = con.execute("SELECT path, width, height FROM photos WHERE id=?", (pid,)).fetchone()
        if not row:
            continue
        path, w, h = Path(row[0]), row[1] or 0, row[2] or 0
        if not path.exists():
            stats["missing"] += 1
            continue
        is_jpeg = path.suffix.lower() in (".jpg", ".jpeg")
        try:
            if is_jpeg and not mode:
                stats["skipped_jpeg"] += 1
                continue
            if is_jpeg:
                if not _write_jpeg(con, pid, path, names, regions, prev):
                    stats["failed"] += 1
                    continue
            else:
                side = path.with_suffix(".xmp")
                old = side.read_bytes() if side.exists() else None
                side.write_bytes(merge_xmp(old, names, regions, (w, h), prev))
            con.execute("INSERT INTO xmp_state(photo_id,names) VALUES(?,?) ON CONFLICT(photo_id) DO UPDATE SET names=excluded.names",
                        (pid, json.dumps(names)))
            stats["written"] += 1
        except Exception as e:      # one bad file must not stop the run
            log(f"xmp: {path}: {e}")
            stats["failed"] += 1
        if stats["written"] % 200 == 0:
            con.commit()
    con.commit()
    return stats


def _write_jpeg(con, pid, path: Path, names, regions, prev) -> bool:
    data = path.read_bytes()
    xml = merge_xmp(jpeg_read_xmp(data), names, regions, _jpeg_size(path), prev)
    new = jpeg_write_xmp(data, xml)
    if new is None:
        return False
    tmp = path.with_name(path.name + ".mukha-tmp")
    try:
        tmp.write_bytes(new)
        from PIL import Image
        with Image.open(tmp) as im:       # the result must still decode
            im.verify()
        st = path.stat()
        os.chmod(tmp, st.st_mode)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    # the file's mtime moved because of us: tell the index so it is not re-scanned as a changed photo
    con.execute("UPDATE photos SET mtime=?, size=? WHERE id=?", (path.stat().st_mtime, path.stat().st_size, pid))
    return True


def _jpeg_size(path: Path) -> tuple[int, int]:
    from PIL import Image
    with Image.open(path) as im:
        return im.size


# ---------------------------------------------------------------- reading existing face regions
def read_regions(path: Path) -> list[dict]:
    """Named face regions already in the photo's metadata (Lightroom, digiKam, Photos exports…): MWG
    `mwg-rs:Regions` in a sidecar (`IMG.xmp` or `IMG.jpg.xmp`) or embedded in a JPEG. Normalised, centre-based."""
    blobs = []
    for side in (path.with_suffix(".xmp"), path.with_name(path.name + ".xmp")):
        if side.exists():
            blobs.append(side.read_bytes())
    if path.suffix.lower() in (".jpg", ".jpeg"):
        with open(path, "rb") as f:
            head = f.read(1 << 20)           # XMP sits in the first segments
        x = jpeg_read_xmp(head)
        if x:
            blobs.append(x)
    out = []
    for blob in blobs:
        try:
            root = _parse_keeping_prefixes(_strip_xpacket(blob))
        except ET.ParseError:
            continue
        for holder in root.iter():
            area = holder.find(q("mwg-rs:Area"))
            if area is None:
                continue
            nm = holder.get(q("mwg-rs:Name")) or (holder.find(q("mwg-rs:Name")).text if holder.find(q("mwg-rs:Name")) is not None else None)
            ty = holder.get(q("mwg-rs:Type")) or (holder.find(q("mwg-rs:Type")).text if holder.find(q("mwg-rs:Type")) is not None else "Face")
            try:
                g = lambda k: float(area.get(q("stArea:" + k)))
                if nm and nm.strip() and ty == "Face":
                    out.append({"name": nm.strip(), "cx": g("x"), "cy": g("y"), "w": g("w"), "h": g("h")})
            except (TypeError, ValueError):
                continue
    return out


def import_hints(con, photo_id: int, path: Path) -> int:
    """Attach region names to the detected faces of one photo (a face takes the region its centre falls in)."""
    try:
        regions = read_regions(path)
    except Exception:
        return 0
    if not regions:
        return 0
    n = 0
    for fid, x, y, w, h in con.execute("SELECT id,x,y,w,h FROM faces WHERE photo_id=?", (photo_id,)).fetchall():
        cx, cy = x + w / 2, y + h / 2
        inside = [r for r in regions if abs(cx - r["cx"]) <= r["w"] / 2 and abs(cy - r["cy"]) <= r["h"] / 2]
        if inside:
            r = min(inside, key=lambda r: (cx - r["cx"]) ** 2 + (cy - r["cy"]) ** 2)
            con.execute("INSERT OR REPLACE INTO face_hints(face_id,name) VALUES(?,?)", (fid, r["name"]))
            n += 1
    return n
