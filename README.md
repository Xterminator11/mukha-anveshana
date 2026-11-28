# Mukha Anveshana

Private, on-device face search for a large JPEG + RAW library (Apple Silicon only).

- `indexer/` — Python: scan folders, detect faces (InsightFace, local), filter background/blurry faces, embed, cluster, store in SQLite.
- `app/` — (planned) native SwiftUI Mac app: search bar with name suggestions, people sidebar, circular-avatar labeling page, admin panel.

## Indexer quick start
    cd indexer && python -m venv .venv && source .venv/bin/activate && pip install -e '.[dev]'
    mukha scan ~/Pictures        # index + group faces
    mukha name 3 "Alice"         # name a whole cluster at once
    mukha set strictness 0.7     # admin dial: higher ignores more background faces

All processing is local; no network calls after the model weights are downloaded once.
