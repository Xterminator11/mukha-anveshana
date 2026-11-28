from .config import Settings


def keep_face(face_h: float, img_h: float, det_score: float, sharpness: float, s: Settings) -> bool:
    """Drop small, low-confidence, or blurry (background) faces."""
    if img_h <= 0:
        return False
    return (
        face_h / img_h >= s.min_face_ratio
        and det_score >= s.min_det_score
        and sharpness >= s.min_sharpness
    )
