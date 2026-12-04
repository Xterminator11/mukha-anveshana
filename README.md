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


## Features added in this round

| Feature | Where |
|---|---|
| **Multi-person search** — `Mom and Dad`, `Mom, Dad`, `Anya or Ravi`, `Mom & Dad or Priya`; autocompletes the name being typed; Return opens results | search bar · `mukha search "Mom and Dad"` |
| **Merge / split / undo** — drag a group onto another to merge (unnamed→unnamed, unnamed→person, person→person); select photos on a person's page and press *Not <name>* to split them out; *Remove Name* and *Rename…* in the right-click menu; every edit has an **Undo** in the toast and under Edit (⌥⌘Z) | `mukha merge/split/unname/rename/undo` |
| **Name suggestions** ("Is this Ravi?") for unnamed groups, all on-device: from people you already named (looser across years, see below), from **Contacts photos**, and from names already in your photos' metadata (Lightroom / MWG face regions in `.xmp` sidecars or embedded in JPEGs). Nothing is applied until you press *Yes*. | Name Faces page · `mukha contacts [--folder DIR]`, `mukha import-hints` |
| **Same person across ages** — the distance allowed for a suggestion grows with the date gap between two photos (capped, setting *Match across ages*), so a childhood group is offered as the adult you named; confirming it adds stepping stones for the next age | Name Faces page |
| **Timeline** — a person's (or any search's) photos year by year with year chips | *Timeline* switch on a person page |
| **Show in Finder** | toolbar button, right-click menu, duplicate rows |
| **Names → XMP** — RAW get `IMG.xmp` sidecars; JPEGs only if *Also write names into JPEG files* is on (spliced in without re-encoding, atomic swap). Merges with existing XMP; writes `dc:subject`, `PersonInImage` and MWG face regions | Settings · `mukha xmp [--embed-jpeg]` |
| **Duplicates / bursts** — perceptual hash, compared among photos taken within 2 minutes; RAW+JPEG pairs of one shot are not counted. Nothing is deleted | *Duplicates* in the sidebar · `mukha dups` |
| **Watch folders** — new photos are indexed as they arrive and join named people; deleted files leave the index | Settings · `mukha watch` |

Notes
* Your merges and splits of *unnamed* groups survive later scans: new faces are placed incrementally. `mukha cluster` (or `./start.sh --regroup`) re-groups everything from scratch and clears the undo history.
* Contacts photos are read from the local Contacts database; the terminal needs *Full Disk Access*. Or export portraits as `Name.jpg` into a folder and run `mukha contacts --folder DIR`.
* Existing databases upgrade in place (schema v3); older photos get capture time and hash filled in on the next scan.
* The app calls the `mukha` CLI for every edit, so start the app with `./start.sh` (it exports `MUKHA_BIN`).
