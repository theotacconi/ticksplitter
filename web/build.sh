#!/usr/bin/env bash
# The browser simulator's site (web/index.html in Pyodide) into DIR (default _site), the repository's
# layout kept: the page fetches the model, the bench and the example programs from beside it.
#   web/build.sh [DIR] && python3 -m http.server -d DIR      # then http://localhost:8000
set -euo pipefail
cd "$(dirname "$0")/.."
out=${1:-_site}
mkdir -p "$out/web" "$out/sim/model" "$out/test/shared"
cp web/index.html "$out/"
cp web/sim_web.py "$out/web/"
cp sim/model/asm.py sim/model/chip.py sim/model/emu.py sim/model/host.py "$out/sim/model/"
cp test/shared/bench.py "$out/test/shared/"
for f in programs/*/*.asm; do mkdir -p "$out/$(dirname "$f")"; cp "$f" "$out/$f"; done
