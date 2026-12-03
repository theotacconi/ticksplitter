#!/usr/bin/env bash
# The browser site (web/index.html: write a program, see its pins; web/pipeline.html: the same run
# clock by clock, scripts/timeline.py's page; both run the model in Pyodide) into DIR (default
# _site), the repository's layout kept: the pages fetch the model, the bench, timeline.py and the
# programs from beside them.
#   web/build.sh [DIR] && python3 -m http.server -d DIR      # then http://localhost:8000
set -euo pipefail
cd "$(dirname "$0")/.."
out=${1:-_site}
mkdir -p "$out/web" "$out/sim/model" "$out/test/shared" "$out/scripts"
cp web/index.html web/pipeline.html "$out/"
cp web/sim_web.py "$out/web/"
cp sim/model/asm.py sim/model/chip.py sim/model/emu.py sim/model/host.py "$out/sim/model/"
cp test/shared/bench.py "$out/test/shared/"
cp scripts/timeline.py scripts/runchart.py "$out/scripts/"
for f in programs/*/*.asm; do mkdir -p "$out/$(dirname "$f")"; cp "$f" "$out/$f"; done
ls programs/*/*.asm | python3 -c 'import json, sys; print(json.dumps(sys.stdin.read().split()))' > "$out/programs.json"
