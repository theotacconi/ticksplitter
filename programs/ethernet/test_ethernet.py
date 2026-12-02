#!/usr/bin/env python3
"""10BASE-T at 50 MHz (H = 640 ticks = 2.5 clocks, 0 ppm) and reference clock rates. Transmitter
judged by tick-exact Manchester checks (every half-bit edge and 250 ns TP_IDL on the tick grid,
TD- the exact complement of TD+) and by a reference Manchester receiver: preamble and SFD, frame
bits, FCS against zlib.crc32; 500-byte frame preloaded in the 253-word TX FIFO (FIFO_SPLIT 31)
and 1518-byte frame streamed by an SPI-speed host at 50 MHz and 60 MHz. Receiver at 50 MHz
(EdgeScript sub-clock edges) and 60 MHz (reference ManchesterTx): frames of 64 to 1518 bytes with
FCS verdicts, a corrupted frame, a 1518-byte frame drained by an SPI-speed host through the
253-word RX FIFO (FIFO_SPLIT 1), +-100 ppm rate error with +-0.45 clock jitter, random sweep,
a glitch or link pulse before each frame, and the chip receiving its own transmitter at 50 MHz.
Idle, the transmitter sends 10BASE-T link test pulses (100 ns, every 15.7 ms), the pulses a
10BASE-T receiver needs to bring a link up; checked against the standard's timing here, and on the
board at 27 MHz a PC's port (Realtek RTL8111) brought its link up on them, 10 Mbit/s half duplex, and
dropped it when they stopped (board/ethernet_link.py)."""
import sys
import unittest
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench, EdgeScript                          # noqa: E402
from chip import IRQ, IRQ_MASK                               # noqa: E402
from devices import ManchesterRx, ManchesterTx, bits_to_bytes  # noqa: E402
from seeds import seeded                                     # noqa: E402

TDP, TDN, RDP = 0, 1, 0
SPI_WORD = 98             # clocks a host word takes: SCLK = clock / 6, bursts of 64 (97.5)
HALF_50 = 640             # 10BASE-T half-bit at 50 MHz: 50 ns = 2.5 clocks = 640 ticks (0 ppm)


def frame_words(f):
    return [len(f) // 2] + [f[i] | f[i + 1] << 8 for i in range(0, len(f), 2)]


def line_bits(f):
    """Preamble, SFD, the frame and its FCS as sent, LSB first."""
    data = [0x55] * 7 + [0xD5] + list(f) + list(zlib.crc32(f).to_bytes(4, "little"))
    return [b >> k & 1 for b in data for k in range(8)]


def frames(rng, sizes):
    return [bytes(rng.randrange(256) for _ in range(n)) for n in sizes]


def manchester_edge_script(pin, bit_ticks, bit_lists, start_ticks=5120, gap_bits=12,
                           tp_idl_bits=2, jitter_ticks=0.0, seed=0, pulse=None):
    """Exact tick-level IEEE 802.3 Manchester waveform (EdgeScript) with optional sub-clock
    jitter and pre-frame glitch/link pulse."""
    rng = seeded(seed) if isinstance(seed, int) else seed
    steps = [(0, {pin: 0})]
    t, level = float(start_ticks), 0

    def put(at, lv):
        nonlocal level
        if lv != level:
            j = rng.uniform(-jitter_ticks, jitter_ticks) if jitter_ticks else 0.0
            steps.append((round(at + j), {pin: lv}))
            level = lv

    for bits in bit_lists:
        if pulse is not None:
            width, lead = pulse
            put(t - lead * bit_ticks, 1)
            put(t - (lead - width) * bit_ticks, 0)
        for b in bits:
            put(t, 1 - b)
            put(t + bit_ticks / 2, b)
            t += bit_ticks
        put(t, 1)
        t += tp_idl_bits * bit_ticks
        put(t, 0)
        t += gap_bits * bit_ticks
    end_clocks = round(t / 256)
    return EdgeScript(steps), end_clocks


def check_tx_ticks(tc, bench, fs, half_ticks=HALF_50, tp_idl_ticks=3200):
    """Verify every TD+/TD- transition of every frame falls on the exact half-bit tick grid
    (0 ticks error), TD- is the exact complement of TD+ during transmission, and TP_IDL lasts
    exactly `tp_idl_ticks` ticks."""
    p_edges = bench.ticks(TDP)
    n_edges = bench.ticks(TDN)
    # Build combined timeline of (instant, tdp, tdn)
    events = {}
    for t, lv in p_edges:
        events.setdefault(t, {})[TDP] = lv
    for t, lv in n_edges:
        events.setdefault(t, {})[TDN] = lv
    p, n = 0, 0
    changes = []
    for t in sorted(events):
        p = events[t].get(TDP, p)
        n = events[t].get(TDN, n)
        tc.assertTrue(n != p or p == 0, f"t={t}: TD- not complement of TD+ (p={p}, n={n})")
        changes.append((t, p, n))

    # Segment into frames by idle (0, 0)
    segs, cur = [], []
    for item in changes:
        if item[1] == 0 and item[2] == 0:
            if cur:
                cur.append(item)
                segs.append(cur)
                cur = []
        else:
            cur.append(item)
    tc.assertEqual(len(segs), len(fs))
    for f, seg in zip(fs, segs):
        bits = line_bits(f)
        # Expected half-bit levels on TD+: bit b -> (1-b, b), then TP_IDL (1), then idle (0)
        halves = [x for b in bits for x in (1 - b, b)]
        # Build expected transitions on (tdp, tdn) from initial (0, 0)
        # Frame starts at first bit's first half (1 - bits[0] = 0 -> (0, 1) at t0!)
        want = []
        prev = (0, 0)
        for k, lv in enumerate(halves):
            st = (lv, 1 - lv)
            if st != prev:
                want.append((k * half_ticks, st))
                prev = st
        # TP_IDL starts at len(halves) * half_ticks with (1, 0)
        tp_start = len(halves) * half_ticks
        if prev != (1, 0):
            want.append((tp_start, (1, 0)))
        # Idle (0, 0) at tp_start + tp_idl_ticks
        want.append((tp_start + tp_idl_ticks, (0, 0)))
        tc.assertEqual(len(seg), len(want))
        # seg[0] is TX enable (0, 1) one clock (256 ticks) before bit 0 starts;
        # seg[1] is the first rising edge of TD+ (mid-bit 0 at t0 + half_ticks).
        t0 = seg[1][0] - half_ticks
        tc.assertEqual(seg[0], (t0 - 256, 0, 1))
        for (dt, st), (inst, gp, gn) in zip(want[1:], seg[1:]):
            tc.assertEqual((gp, gn), st)
            tc.assertEqual(inst - t0, dt, f"edge at +{dt} ticks on the tick grid")


# ---------------------------------------------------------------------------------- transmitter

def tx_setup(pau_half=HALF_50, host_word_clocks=0, with_rx=False):
    bench = Bench(host_word_clocks=host_word_clocks)
    prog = bench.load(0, (HERE / "eth_tx.asm").read_text(), pau_half=pau_half)
    bench.write(0, IRQ_MASK, 1 << 1)              # HOST_IRQ only for "frame sent"
    rx = bench.add(ManchesterRx(TDP, pau_half // 128)) if with_rx else None
    bench.start(1)
    return bench, rx, prog


def send(bench, f, bit_clocks=5):
    """Host: load the frame (as much as the TX FIFO holds), set flag 0, wait for flag 1; the
    rest of the frame follows while it is sent."""
    sm = bench.chip.sms[0]
    bench.send(0, frame_words(f))
    bench.run(200 * len(f), until=lambda: not bench.to_send[0] or sm.tx_level == sm.tx_capacity)
    bench.write(0, IRQ, 1 << 8)
    bench.run((len(f) + 20) * 8 * bit_clocks + 200, until=lambda: bench.chip.host_irq)
    bench.write(0, IRQ, 1 << 1)


class EthernetTx(unittest.TestCase):

    def check(self, f, bits):
        data = bits_to_bytes(bits)
        self.assertEqual(data[:8], [0x55] * 7 + [0xD5], "preamble, SFD")
        self.assertEqual(bytes(data[8:-4]), f)
        self.assertEqual(bytes(data[-4:]), zlib.crc32(f).to_bytes(4, "little"), "FCS")

    def test_frames_50mhz_exact(self):
        """Default 50 MHz 10BASE-T (H = 640 ticks, 0 ppm): every edge and TP_IDL on the tick grid."""
        fs = frames(seeded(4), (60, 64, 100))
        bench, _, prog = tx_setup()
        self.assertEqual(prog.config()["pau_half"], HALF_50, "10 Mbit/s at 50 MHz is 0 ppm")
        for f in fs:
            send(bench, f, bit_clocks=5)
        bench.run(50)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        check_tx_ticks(self, bench, fs, half_ticks=HALF_50, tp_idl_ticks=3200)

    def test_interpacket_gap(self):
        """The host sets flag 0 for the next frame as soon as flag 1 comes: the frame still
        starts 96 bit times (9.6 us) or more after the FCS ends, TP_IDL included."""
        fs = frames(seeded(6), (60, 60))
        bench, _, _ = tx_setup()
        for f in fs:
            send(bench, f, bit_clocks=5)
        bench.run(50)
        self.assertEqual(bench.errors(), [])
        edges = [t for t, _ in bench.ticks(TDP)]
        gaps = [(b - a, a, b) for a, b in zip(edges, edges[1:]) if b - a > 20 * 256]
        self.assertEqual(len(gaps), 1, "one gap, between the frames")
        _, tp_idl_end, first = gaps[0]
        fcs_end = tp_idl_end - 3200                      # TP_IDL: 250 ns
        bit0 = first - HALF_50                           # the first edge is bit 0's middle
        self.assertGreaterEqual(bit0 - fcs_end, 9600 * 256 // 20, "96 bit times")

    def test_frames_ref_rx(self):
        """40 MHz equivalent (H = 512 ticks, 4 clocks/bit): judged by reference ManchesterRx."""
        fs = frames(seeded(4), (60, 64, 100))
        bench, rx, _ = tx_setup(pau_half=512, with_rx=True)
        for f in fs:
            send(bench, f, bit_clocks=4)
        bench.run(50)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertEqual(len(rx.frames), len(fs))
        for f, bits in zip(fs, rx.frames):
            self.check(f, bits)
        tdp, tdn = bench.wave(TDP), bench.wave(TDN)
        self.assertTrue(all(n != p or p == "0" for p, n in zip(tdp, tdn)), "TD- = not TD+, or idle")
        self.assertIn("1" * 8 + "0", tdp, "TP_IDL: high for >= 2 bit times, then idle")

    def test_frame_from_a_slow_host(self):
        """An SPI host gives a word every ~98 clocks, the line at 40 MHz takes one every 64: a
        500-byte frame waits in the 253-word TX FIFO until the host sets flag 0."""
        f = frames(seeded(5), (500,))[0]
        bench, rx, _ = tx_setup(pau_half=512, host_word_clocks=SPI_WORD, with_rx=True)
        send(bench, f, bit_clocks=4)
        self.assertFalse(bench.to_send[0], "the whole frame was in the FIFO")
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.check(f, rx.frames[0])

    def test_longest_frame_streamed_at_50_mhz(self):
        """At 50 MHz (H = 640, 80 clocks/word) a 1518-byte frame starts with the 253-word FIFO
        full and the rest streams from the SPI host (98 clocks/word) while transmitting."""
        f = frames(seeded(6), (1518,))[0]
        bench, _, _ = tx_setup(pau_half=HALF_50, host_word_clocks=SPI_WORD)
        send(bench, f, bit_clocks=5)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        check_tx_ticks(self, bench, [f], half_ticks=HALF_50, tp_idl_ticks=3200)

    def test_longest_frame_streamed_at_60_mhz(self):
        """At 60 MHz (H = 768, 96 clocks/word) a 1518-byte frame streams from the SPI host,
        judged by reference ManchesterRx."""
        f = frames(seeded(6), (1518,))[0]
        bench, rx, _ = tx_setup(pau_half=768, host_word_clocks=SPI_WORD, with_rx=True)
        send(bench, f, bit_clocks=6)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.check(f, rx.frames[0])

    def test_link_pulses(self):
        """Idle, the transmitter sends a link test pulse every 15.7 ms (10BASE-T: 16 +- 8 ms):
        TD+ high and TD- low for 100 ns, both exact to the tick; a frame the host loads in
        between goes out at once, and the pulses resume 15.7 ms after its TP_IDL."""
        period = 24 * 0xFFFF << 7                        # ticks: 15.73 ms at 50 MHz
        bench, rx, _ = tx_setup(with_rx=True, pau_half=512)  # the reference: whole clocks a half-bit
        bench.run(2 * period // 256 + 2000)
        pulses = [(t, lv) for t, lv in bench.ticks(TDP)]
        self.assertEqual([lv for _, lv in pulses], [1, 0, 1, 0])
        self.assertEqual(bench.ticks(TDN), [], "TD- stays low")
        (r1, _), (f1, _), (r2, _), (f2, _) = pulses
        self.assertEqual((f1 - r1, f2 - r2), (1280, 1280), "100 ns, exact to the tick")
        self.assertGreaterEqual(r2 - f1, period)
        self.assertLess(r2 - f1, period + 16 * 256)         # the wake-up, then 6 clocks ahead
        self.assertTrue(8e-3 <= (r2 - r1) / 256 / 50e6 <= 24e-3, "16 +- 8 ms")
        f = frames(seeded(12), (64,))[0]
        start = bench.t
        send(bench, f, bit_clocks=4)
        first = bench.ticks(TDN)[0][0] / 256                 # TD- moves only in frames
        self.assertLess(first - start, 300, "the frame did not wait for the next pulse")
        self.assertEqual(rx.link_pulses, 2, "the reference receiver takes them as link pulses")
        self.assertEqual(len(rx.frames), 1)
        self.check(f, rx.frames[0])
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)


# ---------------------------------------------------------------------------------- receiver

def rx_frames(words):
    """[(bits, verdict)] from the receiver's RX words."""
    out, bits, k = [], [], 0
    while k < len(words):
        w = words[k]
        if w & 1:                                    # the end word, then the verdict
            top = max(i for i in range(1, 16) if w >> i & 1)
            bits += [w >> i & 1 for i in range(1, top)]
            if k + 1 >= len(words):
                break
            out.append((bits, words[k + 1]))
            bits, k = [], k + 2
        else:
            bits += [w >> i & 1 for i in range(1, 16)]
            k += 1
    return out


class EthernetRx(unittest.TestCase):

    def receive(self, fs, bit=5.0, pau_half=HALF_50, jitter=0.0, host_word_clocks=0,
                seed=0, bad=(), pulse=None, use_ref_tx=False):
        """Receive `fs` with eth_rx at `pau_half`. Frames in `bad` have one data bit flipped
        after the FCS. Uses EdgeScript (exact sub-clock ticks) at 50 MHz or reference
        ManchesterTx at integer-half-bit rates."""
        bench = Bench(host_word_clocks=host_word_clocks)
        bench.load(0, (HERE / "eth_rx.asm").read_text(), pau_half=pau_half)
        sent = []
        for i, f in enumerate(fs):
            bits = line_bits(f)
            if i in bad:
                bits[64 + 8 * (len(f) // 2) + 3] ^= 1
            sent.append(bits)
        if use_ref_tx:
            start = 20 if pulse is None else 20 + 12 * bit
            tx = bench.add(ManchesterTx(RDP, bit, sent, start=start, jitter=jitter, seed=seed))
            if pulse is not None:
                width, lead = pulse
                for bits in sent:
                    tx.schedule += [(round(start - lead * bit), 1), (round(start - (lead - width) * bit), 0)]
                    start += (len(bits) + 2 + 12) * bit
                tx.schedule.sort()
            end_clocks = tx.end
        else:
            start_ticks = round((20 if pulse is None else 20 + 12 * bit) * 256)
            dev, end_clocks = manchester_edge_script(
                RDP, bit * 256, sent, start_ticks=start_ticks,
                jitter_ticks=jitter * 256, seed=seed, pulse=pulse)
            bench.add(dev)
        bench.start(1)
        drain = 260 * max(host_word_clocks, 1)
        bench.run(end_clocks + 2000 + drain,
                  until=lambda: len(rx_frames(bench.received[0])) == len(fs))
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].overrun)
        got = rx_frames(bench.received[0])
        self.assertEqual(len(got), len(fs))
        for i, (f, (bits, verdict)) in enumerate(zip(fs, got)):
            n = 8 * (len(f) + 4)
            self.assertIn(len(bits) - n, (0, 1), "the frame, then at most a bit of TP_IDL")
            data = bytes(bits_to_bytes(bits[:n]))
            self.assertEqual(data[:-4], f if i not in bad else data[:-4])
            self.assertEqual(data[-4:], zlib.crc32(f).to_bytes(4, "little"), "FCS")
            self.assertEqual(verdict, 0 if i in bad else 1, f"frame {i}: the FCS verdict")
        return bench

    def test_frames(self):
        self.receive(frames(seeded(7), (64, 100, 64, 333, 64)))
        self.receive(frames(seeded(7), (64, 100, 64)), bit=6, pau_half=768, use_ref_tx=True)

    def test_corrupted_frame(self):
        self.receive(frames(seeded(8), (64, 200, 64)), bad=(1,))

    def test_longest_frame_to_a_slow_host(self):
        """At 50 MHz the line gives a word every 75 clocks, the SPI host takes one every 98: a
        1518-byte frame (812 words) leaves ~191 in the 253-word RX FIFO."""
        self.receive(frames(seeded(9), (1518, 64)), host_word_clocks=SPI_WORD)

    def test_pulse_before_each_frame(self):
        """A glitch (half a bit wide: it decodes as a lone 1) or a link pulse (a bit wide)
        between frames: without the idle check after the SFD's first 1, a glitch made the next
        preamble's first 1 the SFD's second, and the frame was lost."""
        for width in (0.5, 1):
            for lead in (6, 3.5):
                with self.subTest(width=width, lead=lead):
                    self.receive(frames(seeded(16), (64, 100, 64)), pulse=(width, lead))

    def test_unsynchronized_source(self):
        for ppm, seed in ((100, 1), (-100, 2)):
            with self.subTest(ppm=ppm):
                self.receive(frames(seeded(10 + seed), (64, 1518, 64)),
                             bit=5.0 * (1 + ppm * 1e-6), jitter=0.45, seed=seed)

    def test_sweep(self):
        """Random settings inside what eth_rx.asm promises at 50 MHz: a transmitter up to
        100 ppm fast or slow (10BASE-T allows 100 ppm), every edge off by up to 0.45 clock
        (9 ns), three frames of 64 to 1518 bytes back to back."""
        rnd = seeded(15)
        for trial in range(2):
            ppm = rnd.uniform(-100, 100)
            jitter = rnd.uniform(0, 0.45)
            sizes = [rnd.choice([64, rnd.randrange(64, 1519)]) for _ in range(3)]
            with self.subTest(trial=trial, ppm=round(ppm), jitter=round(jitter, 2), sizes=sizes):
                self.receive(frames(rnd, sizes), bit=5.0 * (1 + ppm * 1e-6), jitter=jitter,
                             seed=rnd.randrange(1 << 30))

    def test_own_transmitter(self):
        """eth_tx at 50 MHz (10 Mbit/s, H = 640) drives pin 0, eth_rx receives its wire waveform."""
        fs = frames(seeded(11), (64, 300))
        tx_bench = Bench()
        tx_bench.load(0, (HERE / "eth_tx.asm").read_text())
        tx_bench.write(0, IRQ_MASK, 1 << 1)
        tx_bench.start(1)
        for f in fs:
            send(tx_bench, f, bit_clocks=5)
        tx_bench.run(500)
        self.assertEqual(tx_bench.errors(), [])
        self.assertFalse(tx_bench.chip.sms[0].late)

        steps = [(0, {RDP: 0}), *[(t, {RDP: lv}) for t, lv in tx_bench.ticks(TDP)]]
        rx_bench = Bench()
        rx_bench.load(0, (HERE / "eth_rx.asm").read_text())
        rx_bench.add(EdgeScript(steps))
        rx_bench.start(1)
        rx_bench.run(tx_bench.t + 500, until=lambda: len(rx_frames(rx_bench.received[0])) == len(fs))
        self.assertEqual(rx_bench.errors(), [])
        self.assertFalse(rx_bench.chip.sms[0].overrun)
        got = rx_frames(rx_bench.received[0])
        self.assertEqual([bytes(bits_to_bytes(b))[:len(f)] for (b, _), f in zip(got, fs)], fs)
        self.assertEqual([v for _, v in got], [1] * len(fs))


if __name__ == "__main__":
    unittest.main()
