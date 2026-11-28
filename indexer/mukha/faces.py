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
            yield (x1, y1, x2 - x1, y2 - y1), float(f.det_score), sharp, f.normed_embedding
