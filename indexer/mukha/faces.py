"""Detection + embedding via InsightFace (local ONNX, CoreML on Apple Silicon)."""
import cv2
import numpy as np


class FaceEngine:
    def __init__(self):
        from insightface.app import FaceAnalysis
        self.app = FaceAnalysis(name="buffalo_l", providers=["CoreMLExecutionProvider", "CPUExecutionProvider"])
        self.app.prepare(ctx_id=0, det_size=(640, 640))

    def analyze(self, rgb: np.ndarray):
        """Yield (bbox_xywh, det_score, sharpness, embedding) for every detected face."""
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        for f in self.app.get(bgr):
            x1, y1, x2, y2 = [int(v) for v in f.bbox]
            x1, y1 = max(x1, 0), max(y1, 0)
            crop = cv2.cvtColor(bgr[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY) if x2 > x1 and y2 > y1 else None
            sharp = float(cv2.Laplacian(crop, cv2.CV_64F).var()) if crop is not None and crop.size else 0.0
            yield (x1, y1, x2 - x1, y2 - y1), float(f.det_score), sharp, f.normed_embedding, _thumb(bgr, x1, y1, x2, y2)


def _thumb(bgr, x1, y1, x2, y2, out=160) -> bytes:
    """Square JPEG crop around the face, saved so the app never has to map coordinates."""
    H, W = bgr.shape[:2]
    cx, cy, side = (x1 + x2) / 2, (y1 + y2) / 2, max(x2 - x1, y2 - y1) * 1.5
    a, b = int(max(cx - side / 2, 0)), int(max(cy - side / 2, 0))
    c, d = int(min(cx + side / 2, W)), int(min(cy + side / 2, H))
    crop = bgr[b:d, a:c]
    if crop.size == 0:
        return b""
    ok, buf = cv2.imencode(".jpg", cv2.resize(crop, (out, out)), [cv2.IMWRITE_JPEG_QUALITY, 88])
    return buf.tobytes() if ok else b""
