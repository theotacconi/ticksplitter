"""vsim.py - an RTL top of src/ compiled by Verilator into a shared library and stepped from
Python (ctypes), a clock at a time: the lockstep benches run the RTL beside the model with it.

    sim = VSim(["pau.v", "ts_sm.v", "fifo.v", "ticksplitter.v"], "ticksplitter", {"N_SM": 2})
    sim["rst_n"] = 0; sim.tick()
    sim["h_op"] = 3; sim.eval(); sim["h_rdata"]

Ports are read and written by name (any width). eval() settles the logic after inputs
change; tick() is one rising clock edge. The library is built once per source hash in
test/lockstep/obj_dir/ (git-ignored). Verilator: $VERILATOR, else `verilator` (the dev
container, scripts/dev.sh).

With $TS_COVERAGE set to a directory, the RTL is built with Verilator's line (and branch)
and toggle coverage, and each process writes its counts there when it exits (coverage.py
reports them).
"""
from __future__ import annotations

import atexit
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = Path(os.environ.get("TS_SRC", ROOT / "src"))
BUILD = Path(__file__).resolve().parent / "obj_dir"
COVERAGE = os.environ.get("TS_COVERAGE")
COV_FLAGS = ["--coverage-line", "--coverage-toggle"] if COVERAGE else []

PORT = re.compile(r"VL_(IN|OUT|INOUT)(8|16|64|W|)\(&(\w+),(\d+),(\d+)(?:,\d+)?\);")


def _build(sources: list[str], top: str, params: dict) -> tuple[Path, list[dict]]:
    h = hashlib.sha256(json.dumps([top, sorted(params.items()), COV_FLAGS]).encode())
    for f in sources:
        h.update((SRC / f).read_bytes())
    out = BUILD / f"{top}_{h.hexdigest()[:12]}"
    lib, meta = out / "libsim.so", out / "ports.json"
    if lib.exists() and meta.exists():
        return lib, json.loads(meta.read_text())
    final, out = out, out.with_name(f"{out.name}.tmp{os.getpid()}")   # built aside: processes
    if out.exists():                                                  # may race for one hash
        shutil.rmtree(out)
    out.mkdir(parents=True)
    verilator = os.environ.get("VERILATOR", "verilator")
    args = [verilator, "--cc", "-O3", "-Wno-fatal", "--no-timing", "--x-assign", "0", "--x-initial", "0", *COV_FLAGS,
            "--top-module", top,
            "--Mdir", str(out), *(f"-G{k}={v}" for k, v in params.items()),
            *(str(SRC / f) for f in sources)]
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL)
    ports = [{"name": m[3], "dir": m[1], "bits": int(m[4]) + 1}
             for m in PORT.finditer((out / f"V{top}.h").read_text())]
    def word(p: dict) -> str:            # 32-bit word w of a port (wide ports are word arrays)
        return f"t->{p['name']}[w]" if p["bits"] > 64 else f"t->{p['name']} >> (32 * w)"
    cases_get = "\n".join(f"    case {i}: return (uint32_t)({word(p)});" for i, p in enumerate(ports))
    cases_set = "\n".join(
        f"    case {i}: " + (f"t->{p['name']}[w] = v; break;" if p["bits"] > 64 else
                             f"t->{p['name']} = (t->{p['name']} & ~(0xFFFFFFFFull << (32 * w)))"
                             f" | ((uint64_t)v << (32 * w)); break;")
        for i, p in enumerate(ports) if p["dir"] != "OUT")
    cov = ('#include "verilated_cov.h"\n' if COVERAGE else "")
    cov_write = ("void sim_cov_write(const char* f) { Verilated::threadContextp()->coveragep()->write(f); }"
                 if COVERAGE else "")
    (out / "shim.cpp").write_text(f"""#include "V{top}.h"
#include "verilated.h"
{cov}#include <cstdint>
double sc_time_stamp() {{ return 0; }}
extern "C" {{
{cov_write}
void* sim_new() {{ return new V{top}; }}
void sim_eval(void* p) {{ static_cast<V{top}*>(p)->eval(); }}
uint32_t sim_get(void* p, int id, int w) {{
    V{top}* t = static_cast<V{top}*>(p);
    switch (id) {{
{cases_get}
    }}
    return 0;
}}
void sim_set(void* p, int id, int w, uint32_t v) {{
    V{top}* t = static_cast<V{top}*>(p);
    switch (id) {{
{cases_set}
    }}
}}
}}
""")
    subprocess.run([verilator, "--cc", "--build", "-O3", "-Wno-fatal", "--no-timing", "--x-assign", "0", "--x-initial", "0",
                    *COV_FLAGS,
                    "--top-module", top, "--Mdir", str(out), *(f"-G{k}={v}" for k, v in params.items()),
                    "-CFLAGS", "-fPIC -O2", "-LDFLAGS", "-shared", "--exe", str(out / "shim.cpp"),
                    "-o", "libsim.so", *(str(SRC / f) for f in sources)],
                   check=True, stdout=subprocess.DEVNULL)
    (out / "ports.json").write_text(json.dumps(ports))
    try:
        out.rename(final)
    except OSError:                      # another process got there first: use its build
        shutil.rmtree(out)
    return lib, ports


_COUNTED: set[str] = set()


def _count_at_exit(lib: ctypes.CDLL, path: Path, top: str) -> None:
    """The library's coverage counts written to $TS_COVERAGE when the process exits."""
    if str(path) in _COUNTED:
        return
    _COUNTED.add(str(path))
    Path(COVERAGE).mkdir(parents=True, exist_ok=True)
    # the pid alone repeats from one container to the next (each starts near 1): no overwrites
    out = Path(COVERAGE) / f"{top}-{os.getpid()}-{len(_COUNTED)}-{os.urandom(4).hex()}.dat"
    lib.sim_cov_write.argtypes = [ctypes.c_char_p]
    atexit.register(lambda: lib.sim_cov_write(str(out).encode()))


class VSim:
    """A Verilator model of `top`: ports by name, eval() and tick()."""

    def __init__(self, sources: list[str], top: str, params: dict | None = None) -> None:
        path, ports = _build(sources, top, params or {})
        self.lib = ctypes.CDLL(str(path))
        self.lib.sim_new.restype = ctypes.c_void_p
        self.lib.sim_eval.argtypes = [ctypes.c_void_p]
        self.lib.sim_get.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        self.lib.sim_get.restype = ctypes.c_uint32
        self.lib.sim_set.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint32]
        self.ids = {p["name"]: i for i, p in enumerate(ports)}
        self.mask = {p["name"]: (1 << p["bits"]) - 1 for p in ports}
        self.words = {p["name"]: (p["bits"] + 31) // 32 for p in ports}
        self.h = self.lib.sim_new()
        if COVERAGE:
            _count_at_exit(self.lib, path, top)
        self["clk"] = 0
        self.eval()

    def __setitem__(self, name: str, value: int) -> None:
        v, i = int(value) & self.mask[name], self.ids[name]
        for w in range(self.words[name]):
            self.lib.sim_set(self.h, i, w, v >> 32 * w & 0xFFFFFFFF)

    def __getitem__(self, name: str) -> int:
        i = self.ids[name]
        v = sum(self.lib.sim_get(self.h, i, w) << 32 * w for w in range(self.words[name]))
        return v & self.mask[name]

    def eval(self) -> None:
        self.lib.sim_eval(self.h)

    def tick(self) -> None:
        """One rising edge of clk, the logic settled before and after it."""
        self.eval()
        self["clk"] = 1
        self.eval()
        self["clk"] = 0
        self.eval()
