import numpy as np
from pathlib import Path

from .config import IMAGE_EXTS, RAW_EXTS


def iter_images(roots):
    for r in roots:
        for p in Path(r).expanduser().rglob("*"):
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS and not p.name.startswith("."):
                yield p


def _exif_time(img) -> float | None:
    """EXIF capture time as epoch seconds (camera-local clock treated as local time)."""
    import datetime as dt
    try:
        ex = img.getexif()
        raw = ex.get_ifd(0x8769).get(36867) or ex.get_ifd(0x8769).get(36868) or ex.get(306)
        return dt.datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S").timestamp() if raw else None
    except Exception:
        return None


def load_rgb_dated(path: Path, max_side: int = 2048) -> tuple[np.ndarray, float | None]:
    """Load JPEG or RAW as RGB uint8 (downscaled for speed) plus its EXIF capture time (None if absent).
    RAW uses the embedded preview when possible."""
    from PIL import Image, ImageOps
    taken = None
    if path.suffix.lower() in RAW_EXTS:
        import rawpy, io
        with rawpy.imread(str(path)) as raw:
            try:
                t = raw.extract_thumb()
                if t.format == rawpy.ThumbFormat.JPEG:
                    img = Image.open(io.BytesIO(t.data))
                    taken = _exif_time(img)
                    had_exif = img.getexif().get(274, 1) != 1
                    img = ImageOps.exif_transpose(img)
                else:
                    img = Image.fromarray(t.data)
                    had_exif = False
                if not had_exif:  # embedded previews often lack orientation: use the RAW's own flag
                    img = {3: img.rotate(180), 5: img.rotate(90, expand=True),
                           6: img.rotate(-90, expand=True)}.get(raw.sizes.flip, img)
            except Exception:
                img = Image.fromarray(raw.postprocess(use_camera_wb=True, half_size=True))
    else:
        im = Image.open(path)
        taken = _exif_time(im)
        img = ImageOps.exif_transpose(im)
    img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    return np.asarray(img), taken


def load_rgb(path: Path, max_side: int = 2048) -> np.ndarray:
    return load_rgb_dated(path, max_side)[0]


def dhash(rgb: np.ndarray) -> int:
    """64-bit difference hash (as a signed int so SQLite can store it). Near-identical images differ in few bits."""
    from PIL import Image
    im = Image.fromarray(rgb)
    im.thumbnail((256, 256))
    g = np.asarray(im.convert("L").resize((9, 8), Image.BOX), dtype=np.int16)
    bits = (g[:, 1:] > g[:, :-1]).flatten()
    v = int("".join("1" if b else "0" for b in bits), 2)
    return v - (1 << 64) if v >= 1 << 63 else v
