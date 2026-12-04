#!/usr/bin/env bash
# The browser site into DIR (default _site): web/index.html, the editor (no Python), and
# web/pipeline.html, the zoomable run, which runs the model in Pyodide; 404.html and assets/ (the
# icons, the social card: docs/logo/logo.py). The repository's layout is
# kept: the viewer fetches the model, the bench, timeline.py, runchart.py and the programs from
# beside it; index.html reads examples.json and programs.json.
#   web/build.sh [DIR] && python3 -m http.server -d DIR      # then http://localhost:8000
set -euo pipefail
cd "$(dirname "$0")/.."
out=${1:-_site}
mkdir -p "$out/web" "$out/sim/model" "$out/test/shared" "$out/scripts"
cp web/index.html web/pipeline.html web/404.html "$out/"
cp -r web/assets "$out/"
cp web/sim_web.py "$out/web/"
cp sim/model/asm.py sim/model/chip.py sim/model/emu.py sim/model/host.py "$out/sim/model/"
cp test/shared/bench.py "$out/test/shared/"
cp scripts/timeline.py scripts/runchart.py "$out/scripts/"
for f in programs/*/*.asm; do mkdir -p "$out/$(dirname "$f")"; cp "$f" "$out/$f"; done
ls programs/*/*.asm | python3 -c 'import json, sys; print(json.dumps(sys.stdin.read().split()))' > "$out/programs.json"
python3 -c 'import json, sys; sys.path.insert(0, "web"); import sim_web; print(json.dumps(sim_web.EXAMPLES))' > "$out/examples.json"
