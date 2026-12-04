#!/usr/bin/env bash
# One-shot starter: set up Python env, index photo folders, launch the app.
#   ./start.sh ~/Pictures/2024 ~/Pictures/Trips     index these folders, then open the app
#   ./start.sh                                      asks which folder(s) to index
#   ./start.sh --app-only                           just open the app
#   ./start.sh --regroup                            re-group faces after you named some, then open the app
#   ./start.sh --reset ~/Pictures                   delete the existing index first
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
DB_DIR="$HOME/Library/Application Support/Mukha"
DB="$DB_DIR/mukha.db"
APP_ONLY=0; RESET=0; REGROUP=0; FOLDERS=()
for a in "$@"; do
  case "$a" in
    --app-only) APP_ONLY=1 ;;
    --reset) RESET=1 ;;
    --regroup) REGROUP=1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) a="${a//\\ / }"; a="${a/#\~/$HOME}"; FOLDERS+=("${a%/}") ;;
  esac
done
mkdir -p "$DB_DIR"

if [ "$REGROUP" -eq 1 ]; then
  source "$ROOT/indexer/.venv/bin/activate"
  echo "Re-grouping faces…"; mukha --db "$DB" cluster
elif [ "$APP_ONLY" -eq 0 ]; then
  if [ ${#FOLDERS[@]} -eq 0 ]; then
    read -r -p "Folder to index (drag it here or type the path): " f
    f="${f%\"}"; f="${f#\"}"; f="${f//\\ / }"; f="${f/#\~/$HOME}"
    FOLDERS+=("$f")
  fi
  for f in "${FOLDERS[@]}"; do [ -d "$f" ] || { echo "Not a folder: $f" >&2; exit 1; }; done

  PY=""
  for c in python3.12 python3.11 python3.13 python3; do
    p=$(command -v "$c" || true)
    if [ -n "$p" ] && "$p" -c 'import sys; sys.exit(0 if (3,11) <= sys.version_info < (3,14) else 1)'; then PY="$p"; break; fi
  done
  if [ -z "$PY" ]; then
    echo "Need Python 3.11-3.13 (macOS default is too old). Run: brew install python@3.12" >&2; exit 1
  fi
  echo "Using $PY"
  if [ ! -x "$ROOT/indexer/.venv/bin/python" ]; then
    echo "Setting up Python environment (first run only)…"
    "$PY" -m venv "$ROOT/indexer/.venv"
  fi
  # shellcheck disable=SC1091
  source "$ROOT/indexer/.venv/bin/activate"
  pip install -q -e "$ROOT/indexer"

  if [ "$RESET" -eq 1 ] && [ -f "$DB" ]; then echo "Removing existing index."; rm -f "$DB"; fi
  echo "Indexing: ${FOLDERS[*]}"
  mukha --db "$DB" scan "${FOLDERS[@]}"
fi

echo "Launching app…"
cd "$ROOT/app"
# the app calls the indexer for edits (merge, undo…), search and folder watching
[ -x "$ROOT/indexer/.venv/bin/mukha" ] && export MUKHA_BIN="$ROOT/indexer/.venv/bin/mukha"
MUKHA_DB="$DB" exec swift run
