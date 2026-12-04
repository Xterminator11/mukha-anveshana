"""Tunable settings, persisted in the DB so the admin panel can change them.

`strictness` is the single user-facing dial (0..1). Higher = ignore more
background / barely visible faces. It maps onto concrete thresholds.
"""
from dataclasses import dataclass

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".cr2", ".cr3", ".nef", ".arw", ".dng", ".raf", ".orf", ".rw2"}
RAW_EXTS = {".cr2", ".cr3", ".nef", ".arw", ".dng", ".raf", ".orf", ".rw2"}


@dataclass
class Settings:
    strictness: float = 0.5          # admin-panel dial, 0..1
    cluster_distance: float = 0.60   # cosine distance threshold for grouping
    auto_assign_distance: float = 0.45  # match to a named person
    suggest_distance: float = 0.60   # "Is this Ravi?" — looser than auto-assign, always needs a confirm
    age_slack_per_year: float = 0.02  # extra tolerance per year between the two photos (same person, older/younger)
    age_slack_max: float = 0.10
    dup_distance: float = 6          # max dHash Hamming distance (of 64 bits) to call photos near-duplicates
    dup_window_s: float = 120        # burst shots are compared only if taken within this many seconds
    xmp_mode: float = 0              # 0 = RAW sidecars only, 1 = also embed names into JPEGs
    auto_watch: float = 0            # 1 = app keeps watching folders and indexes new photos

    @property
    def min_face_ratio(self) -> float:
        """Min face height as a fraction of image height (0.02 .. 0.12)."""
        return 0.02 + 0.10 * self.strictness

    @property
    def min_det_score(self) -> float:
        return 0.50 + 0.35 * self.strictness

    @property
    def min_sharpness(self) -> float:
        """Laplacian variance of the face crop (0 .. 60)."""
        return 60.0 * self.strictness
