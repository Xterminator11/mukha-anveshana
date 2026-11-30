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


## Performance at 400K faces

* `faces` is a lean table; embeddings and thumbnails live in `face_blobs` (read by primary key only).
* `group_summary` holds the per-person/per-cluster photo count and cover face the app's grids show, so opening
  the app or naming a group never scans `faces`. It is rebuilt by `cluster`/`scan` and updated on naming.
* Clustering uses an in-memory HNSW index ([usearch](https://github.com/unum-cloud/usearch)) to build a kNN
  graph, then connected components, instead of an O(n²) distance matrix. Libraries with ≤15K unnamed faces still use
  exact average-linkage. Run `python indexer/bench/synthetic.py` to benchmark.
* Existing databases are migrated automatically the first time the indexer opens them (start `./start.sh` or
  run any `mukha` command before launching the new app build).
