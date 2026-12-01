#!/usr/bin/env python3
"""run_round.py - the learner's blind round's run and score (PREREG.md, Run and Score): learn.py
once on each drawn recording, in the key's family and on the key's channels, at a 50 MHz clock;
each result against the key (round1/KEY.md, transcribed below with its numbers converted to
clocks). No retries, no changes to learn.py.

    python3 flex/learn/run_round.py <sigrok-dumps> > flex/learn/round1/results.md
"""
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "learn"))
import learn                                    # noqa: E402

HZ = 50e6
US = HZ / 1e6                                   # clocks a microsecond

# path: (family, channels, the key's parameters); times in clocks
KEY = {
    "caliper/caliper100mm.sr": ("clocked", ["CLK", "DATA"], dict(clock="CLK", data="DATA", cpol=1, cpha=1, select=None)),
    "caliper/caliper-123.45mm.sr": ("clocked", ["CLK", "DATA"], dict(clock="CLK", data="DATA", cpol=1, cpha=1, select=None)),
    "dcc/easycontrol/decoder_140.sr": ("pulses", ["Data"], dict(carrier=("mark", "space"), widths=(58 * US, 100 * US), one=0)),
    "dcc/easycontrol/decoder_45_light.sr": ("pulses", ["Data"], dict(carrier=("mark", "space"), widths=(58 * US, 100 * US), one=0)),
    "am230x/am2322/am2322_1mhz.sr": ("pulses", ["SDA"], dict(carrier=("space",), widths=(26 * US, 74 * US), one=1)),
    "am230x/am2302/tests/am2302_1mhz_delay2000us_1ms_low.sr": ("pulses", ["SDA"], dict(carrier=("space",), widths=(26 * US, 73 * US), one=1)),
    "dcf77/pollin_dcf1_module/dcf77_480s_interrupted.sr": ("pulses", ["DATA"], dict(carrier=("mark",), widths=(0.1e6 * US, 0.2e6 * US), one=1)),
    "flexray/arbitrary_traffic/flexray_2s16_1d2_one_cycle.sr": ("async", ["A"], dict(bit=0.1 * US, idle=1, data_bits=8, parity=None, stop_bits=1)),
    "usb_power_delivery/pixel_2015/power_supply_20V.sr": ("frames", ["CC1"], dict(code="biphase mark", half=1.709 * US, idle=0, stuff=None)),
    "wiegand/36bit/wiegand-8a640910.sr": (None, ["0", "1"], None),
}


def near(a, b, tol):
    return abs(a - b) <= tol * b


def run(path: Path, family: str, chans: list[str]):
    caps = learn.Capture.from_sigrok(path, HZ)
    if family == "async":
        return learn.infer_async(caps[chans[0]], breaks=True)
    if family == "frames":
        return learn.infer_frames(caps[chans[0]])
    if family == "pulses":
        return learn.infer_pulses(caps[chans[0]])
    return learn.infer_clocked({i: caps[c] for i, c in enumerate(chans)})


def score(family: str, chans: list[str], key: dict, r) -> list[str]:
    """The parameters that differ from the key (empty: learned)."""
    bad = []
    if family == "async":
        if not near(r.bit, key["bit"], 0.03): bad.append(f"bit {r.bit:.2f} clocks, key {key['bit']:.2f}")
        for k in ("idle", "data_bits", "parity", "stop_bits"):
            if getattr(r, k) != key[k]: bad.append(f"{k} {getattr(r, k)}, key {key[k]}")
    elif family == "frames":
        if r.code != "bmc": bad.append(f"code {r.code}, key biphase mark (bmc)")
        if not near(r.half, key["half"], 0.03): bad.append(f"half {r.half:.2f}, key {key['half']:.2f}")
        # idle level: a biphase code reads the same either way up; learn.py reports no level
        if r.stuff != key["stuff"]: bad.append(f"stuffing {r.stuff}, key none")
    elif family == "pulses":
        if r.carrier not in key["carrier"]: bad.append(f"carrier {r.carrier}, key {'/'.join(key['carrier'])}")
        s, l = key["widths"]
        if not near(r.short, s, 0.10) or not near(r.long, l, 0.10):
            bad.append(f"widths {r.short:.0f} / {r.long:.0f} clocks, key {s:.0f} / {l:.0f}")
        if r.one != key["one"]: bad.append(f"a {('short', 'long')[r.one]} pulse is a 1, key {('short', 'long')[key['one']]}")
    else:
        found = r[0] if r else None
        if found is None: return ["no data pin"]
        if chans[found.clock] != key["clock"] or chans[found.data] != key["data"]:
            bad.append(f"clock {chans[found.clock]}, data {chans[found.data]}")
        if (found.cpol, found.cpha) != (key["cpol"], key["cpha"]):
            bad.append(f"CPOL {found.cpol} CPHA {found.cpha}, key {key['cpol']} {key['cpha']}")
        if found.select is not None: bad.append(f"select {found.select}, key none")
    return bad


def main() -> None:
    dumps = Path(sys.argv[1])
    learned = scored = 0
    print("| recording | family (key) | learn.py's result | verdict |\n|---|---|---|---|")
    for rel, (family, chans, key) in KEY.items():
        if family is None:
            print(f"| `{rel}` | none of the four | not run | not scored |")
            continue
        scored += 1
        try:
            r = run(dumps / rel, family, chans)
            text = "; ".join(str(x) for x in r) if isinstance(r, list) else str(r)
            bad = score(family, chans, key, r)
        except Exception as e:                  # noqa: BLE001 - every failure is a result
            text, bad = f"{type(e).__name__}: {e}", ["no result"]
            traceback.print_exc(file=sys.stderr)
        learned += not bad
        verdict = "learned" if not bad else "failed: " + "; ".join(bad)
        print(f"| `{rel}` | {family} | {text.replace('|', '/')} | {verdict} |")
    print(f"\n{learned} / {scored} learned (prediction: 5 of 10, 3 to 7 at 80 %); 1 outside the four families.")


if __name__ == "__main__":
    main()
