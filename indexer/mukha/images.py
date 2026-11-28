import numpy as np
from pathlib import Path

from .config import IMAGE_EXTS, RAW_EXTS


def iter_images(roots):
    for r in roots:
        for p in Path(r).expanduser().rglob("*"):
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS and not p.name.startswith("."):
                yield p


def load_rgb(path: Path, max_side: int = 2048) -> np.ndarray:
    """Load JPEG or RAW as RGB uint8, downscaled for speed. RAW uses embedded preview when possible."""
    from PIL import Image
    if path.suffix.lower() in RAW_EXTS:
        import rawpy, io
        with rawpy.imread(str(path)) as raw:
            try:
                t = raw.extract_thumb()
                if t.format == rawpy.ThumbFormat.JPEG:
                    img = Image.open(io.BytesIO(t.data))
                else:
                    img = Image.fromarray(t.data)
            except Exception:
                img = Image.fromarray(raw.postprocess(use_camera_wb=True, half_size=True))
    else:
        from PIL import ImageOps
        img = ImageOps.exif_transpose(Image.open(path))
    img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    return np.asarray(img)
