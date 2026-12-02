#!/usr/bin/env python3
"""USB low speed, judged by the reference USB devices and a USB host written from the
specification. A device on one SM (usb_dev.asm) that a host enumerates as a PC does: reset,
descriptors, SET_ADDRESS, strings, SET_CONFIGURATION, a vendor write and read back; the SM ACKs
data and NAKs INs until the board's host has loaded the answer, 2.17 bit times after the host's
EOP (2 to 7.5 allowed), and a data packet with a wrong CRC16 gets no answer. The transmitter and
receiver alone: NRZI, stuffing in its own bit time, CRC16 against CRC-16/USB, EOP timing, CRC
errors, a packet broken by SE1 (an illegal line state) dropped and the next one received;
1.5 Mbit/s from 50 MHz (78 ppm, every data/CRC edge on the model's tick grid with no drift);
the receiver over random settings inside what it promises (rates from 8 to 96 clocks/bit, the
transmitter up to 2 % off, edges off by up to 1/16 bit, payloads of 0 to 8 bytes rich in 0x00
and 0xFF). sigrok's USB decoders read the same packets, and check their CRC16 themselves.
Not covered: the token's address, endpoint and CRC5 (the device answers every token: alone on
its port, as in the tests), STALL, NAK when the RX FIFO is full, keeping IN data until the
host's ACK."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
sys.path.insert(0, str(HERE))
from bench import Bench, EdgeScript                          # noqa: E402
from chip import IRQ                                         # noqa: E402
import devices                                               # noqa: E402
from devices import J, K, SE0, SE1, UsbHost, UsbRx, UsbTx, crc16_usb, usb_states  # noqa: E402
from sigrok import usb as sigrok_usb                         # noqa: E402
from seeds import seeded                                     # noqa: E402
from usb_function import CONFIG, DEVICE, STRINGS, UsbFunction  # noqa: E402

DM, DP, BIT = 0, 1, 8
DATA0, DATA1 = 0xC3, 0x4B


def payloads(seed):
    rng = seeded(seed)
    return [[0xFF, 0xFF, 0x7E], []] + [[rng.randrange(256) for _ in range(rng.randrange(1, 9))] for _ in range(4)]


def check_tx_packet_ticks(tc, bench, packets, bit_ticks, exact_eop=True):
    """Verify every D-/D+ edge of every transmitted packet on the exact tick grid."""
    dm_edges = bench.ticks(DM)
    dp_edges = bench.ticks(DP)
    # Merge D- and D+ edges into (instant, state) changes (skip initial idle setup to J)
    events = {}
    for t, lv in dm_edges:
        events.setdefault(t, {})[DM] = lv
    for t, lv in dp_edges:
        events.setdefault(t, {})[DP] = lv
    dm, dp = 0, 0
    changes = []
    for t in sorted(events):
        dm = events[t].get(DM, dm)
        dp = events[t].get(DP, dp)
        st = {(1, 0): J, (0, 1): K, (0, 0): SE0, (1, 1): SE1}[(dm, dp)]
        if not changes or changes[-1][1] != st:
            changes.append((t, st))
    # First change is initial idle J
    tc.assertEqual(changes[0][1], J)
    idx = 1
    for pid, payload in packets:
        states = usb_states(pid, payload)   # ends with [SE0, SE0, J]
        want = [(k, states[k]) for k in range(len(states)) if (k == 0 or states[k] != states[k - 1])]
        got = changes[idx:idx + len(want)]
        tc.assertEqual(len(got), len(want))
        t0 = got[0][0]
        for (k, st), (inst, gst) in zip(want[:-1], got[:-1]):
            tc.assertEqual(gst, st)
            tc.assertEqual(inst - t0, k * bit_ticks, f"bit {k} edge on the tick grid")
        # Final SE0 -> J edge
        k_end, st_end = want[-1]
        inst_end, gst_end = got[-1]
        tc.assertEqual(gst_end, st_end)
        if exact_eop:
            tc.assertEqual(inst_end - t0, k_end * bit_ticks, "EOP end on the tick grid")
        else:
            # SE0 release at event_t; J scheduled 4H after release_t & ~255 -> within 1 clock
            diff = k_end * bit_ticks - (inst_end - t0)
            tc.assertTrue(0 <= diff < 256, f"SE0 -> J within 1 clock of 2 bit times (diff={diff})")
        idx += len(want)
    tc.assertEqual(idx, len(changes))


class UsbTxTest(unittest.TestCase):

    def test_packets(self):
        bench = Bench()
        bench.load(0, (HERE / "usb_tx.asm").read_text(), x=BIT * 128)
        rx = bench.add(UsbRx(DM, DP, BIT))
        sent = payloads(1)
        packets = [(DATA1 if i % 2 else DATA0, p) for i, p in enumerate(sent)]
        for pid, p in packets:
            bench.send(0, [0x80 | pid << 8, len(p)] + p)
        bench.start(1)
        bench.run(6000)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertEqual(rx.skew, 0)
        self.assertEqual([p["data"][:-2] for p in rx.packets], sent)
        self.assertTrue(all(p["crc_ok"] and p["sync"] == 0x80 for p in rx.packets))
        check_tx_packet_ticks(self, bench, packets, BIT * 256, exact_eop=True)
        self.assertEqual(sigrok_usb(bench, DP, DM, BIT),
                         [{"sync": True, "pid": "DATA1" if i % 2 else "DATA0", "data": p, "crc_ok": True}
                          for i, p in enumerate(sent)], "sigrok")

    def test_1_5mbit_from_50mhz(self):
        """Default configuration: 1.5 Mbit/s at 50 MHz (78 ppm, every bit edge on the tick grid)."""
        bench = Bench()
        prog = bench.load(0, (HERE / "usb_tx.asm").read_text())
        h = prog.config()["x"]
        bit_ticks = 2 * h
        ppm = abs(bit_ticks - 50e6 * 256 / 1.5e6) / (50e6 * 256 / 1.5e6) * 1e6
        self.assertLess(ppm, 100.0, "1.5 Mbit/s at 50 MHz within 100 ppm")
        sent = payloads(1)
        packets = [(DATA1 if i % 2 else DATA0, p) for i, p in enumerate(sent)]
        for pid, p in packets:
            bench.send(0, [0x80 | pid << 8, len(p)] + p)
        bench.start(1)
        bench.run(22000)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        check_tx_packet_ticks(self, bench, packets, bit_ticks, exact_eop=False)
        self.assertEqual(sigrok_usb(bench, DP, DM, 50e6 / 1.5e6),
                         [{"sync": True, "pid": "DATA1" if i % 2 else "DATA0", "data": p, "crc_ok": True}
                          for i, p in enumerate(sent)], "sigrok at 1.5 Mbit/s")


class UsbRxTest(unittest.TestCase):

    def test_packets_and_crc_errors(self):
        sent = payloads(2)
        packets = [(DATA0, p) for p in sent] + [(DATA0, [1, 2, 3], 0x1234)]   # last: bad CRC
        bench = Bench()
        bench.load(0, (HERE / "usb_rx.asm").read_text(), pau_half=BIT * 128)
        tx = bench.add(UsbTx(DM, DP, BIT, packets, start=20, gap=8))
        bench.start(1)
        verdicts = []
        while bench.t < tx.end + 50:
            bench.run(1)
            flags = bench.chip.reg_read(0, IRQ)
            if flags:
                verdicts.append(flags)
                bench.write(0, IRQ, flags)
        self.assertFalse(bench.chip.sms[0].overrun)
        self.assertEqual(verdicts, [1] * len(sent) + [2], "IRQ 0 good packet, IRQ 1 CRC error")
        words, n = [w >> 8 for w in bench.received[0]], 0
        for pid, p, *crc in packets:
            crc = crc[0] if crc else crc16_usb(p)
            expected = [0x80, pid] + p + [crc & 0xFF, crc >> 8]
            self.assertEqual(words[n:n + len(expected)], expected)
            n += len(expected)
        self.assertEqual(sigrok_usb(bench, DP, DM, BIT),
                         [{"sync": True, "pid": "DATA0", "data": p, "crc_ok": not crc}
                          for _, p, *crc in packets], "sigrok: the CRC errors are the same")

    def test_se1(self):
        broken = usb_states(DATA0, [0x12, 0x34, 0x56])
        broken[30:32] = [SE1, SE1]
        bench = Bench()
        bench.load(0, (HERE / "usb_rx.asm").read_text(), pau_half=BIT * 128)
        tx = bench.add(UsbTx(DM, DP, BIT, [broken, (DATA1, [0x9A])], start=20, gap=8))
        bench.start(1)
        bench.run(tx.end + 50)
        self.assertFalse(bench.chip.sms[0].overrun)
        self.assertEqual([f for f in bench.chip.sms[0].irq_flags[:3]], [True, False, True],
                         "IRQ 2 for the SE1, IRQ 0 for the next packet")
        self.assertEqual([w >> 8 for w in bench.received[0]][-5:], [0x80, DATA1, 0x9A] + [
            crc16_usb([0x9A]) & 0xFF, crc16_usb([0x9A]) >> 8])

    def test_sweep(self):
        """Random settings inside what usb_rx.asm promises: rates from 8 to 96 clocks/bit
        (including 1.5 Mbit/s at 50 MHz and fractional rates), a transmitter up to 2 % fast or
        slow (USB low speed allows 1.5 %), every state's edge off by up to 1/16 bit, payloads of
        0 to 8 bytes rich in 0x00 (a transition every bit) and 0xFF (stuffed bits). Every byte
        and every CRC verdict right."""
        rnd = seeded(14)
        for trial in range(5):
            bit = [8.0, 50e6 / 1.5e6, rnd.uniform(8.0, 96.0), rnd.uniform(8.0, 96.0),
                   rnd.uniform(8.0, 96.0)][trial]
            h = round(bit * 128)
            off = rnd.uniform(-0.02, 0.02)
            packets = [(rnd.choice([DATA0, DATA1]),
                        [rnd.choice([0x00, 0xFF, rnd.randrange(256)]) for _ in range(rnd.randrange(9))])
                       for _ in range(4)]
            with self.subTest(trial=trial, bit=f"{bit:.2f}", off=f"{off:+.2%}"):
                bench = Bench()
                bench.load(0, (HERE / "usb_rx.asm").read_text(), pau_half=h)
                tx = bench.add(UsbTx(DM, DP, bit * (1 + off), packets, start=round(20 + 2 * bit),
                                     gap=8, jitter=bit / 16, seed=rnd.randrange(1 << 30)))
                bench.start(1)
                verdicts = []
                while bench.t < tx.end + 50 + 2 * bit:
                    bench.run(1)
                    flags = bench.chip.reg_read(0, IRQ)
                    if flags:
                        verdicts.append(flags)
                        bench.write(0, IRQ, flags)
                self.assertFalse(bench.chip.sms[0].overrun)
                self.assertEqual(verdicts, [1] * len(packets), "IRQ 0: every CRC16 right")
                self.assertEqual([w >> 8 for w in bench.received[0]],
                                 [x for pid, p in packets
                                  for x in [0x80, pid] + p + [crc16_usb(p) & 0xFF, crc16_usb(p) >> 8]])

    def test_loopback(self):
        """The transmitter program's wire waveform into the receiver program, at 1.5 Mbit/s."""
        tx_bench = Bench()
        tx_bench.load(0, (HERE / "usb_tx.asm").read_text())
        p = [0xFF] * 6 + [0x00, 0x42]
        tx_bench.send(0, [0x80 | DATA0 << 8, len(p)] + p)
        tx_bench.start(1)
        tx_bench.run(6000, until=lambda: tx_bench.chip.sms[0].irq_flags[0])
        self.assertFalse(tx_bench.chip.sms[0].late)

        events = {}
        for pin in (DM, DP):
            for t, lv in tx_bench.ticks(pin):
                events.setdefault(t, {})[pin] = lv
        t_idle = min(events)
        steps = [(0, {DM: 1, DP: 0})] + [(t, d) for t, d in sorted(events.items()) if t > t_idle]
        rx_bench = Bench()
        rx_bench.load(0, (HERE / "usb_rx.asm").read_text())
        rx_bench.add(EdgeScript(steps))
        rx_bench.start(1)
        rx_bench.run(tx_bench.t + 200, until=lambda: any(rx_bench.chip.sms[0].irq_flags))
        self.assertFalse(rx_bench.chip.sms[0].overrun)
        self.assertTrue(rx_bench.chip.sms[0].irq_flags[0])
        self.assertEqual([w >> 8 for w in rx_bench.received[0]][2:-2], p)



def serve(bench, host, fn, latency, limit):
    """Run usb_dev.asm on SM 0 with usb_function.py as the board's host, `latency` clocks a
    look: the RX FIFO words to it, its next packet to the TX FIFO once IRQ 0 is clear, then
    IRQ 0 once the words are in."""
    bench.start(1)
    seen, irq_due = 0, False
    while not host.done and bench.t < limit:
        bench.run(latency)
        for w in bench.received[0][seen:]:
            fn.feed(w)
        seen = len(bench.received[0])
        if irq_due and not bench.to_send[0]:
            bench.write(0, IRQ, 1 << 8)
            irq_due = False
        elif not irq_due and fn.ready() and not bench.chip.reg_read(0, IRQ) & 1:
            bench.send(0, fn.next_words())
            irq_due = True


class UsbDeviceTest(unittest.TestCase):
    """usb_dev.asm on one SM, enumerated by a host written from the USB specification, as a PC
    does it; usb_function.py plays the board's host (the Pico) and answers the requests, a
    packet at a time, a few hundred clocks late so that INs are NAKed first."""

    BIT, CONNECT = 18, 2                    # 1.5 Mbit/s at 27 MHz, the Tang Nano's clock

    def enumerate(self, latency=2000):
        bench = Bench(n_sm=1, pullups=1 << DM)
        bench.load(0, (HERE / "usb_dev.asm").read_text(), pau_half=round(self.BIT * 128), x=2 * round(self.BIT * 128))
        fn, got = UsbFunction(), {}

        def linux(h):                       # what Linux sends to a new low-speed device
            got["dev8"] = yield from h.control_in(0, [0x80, 6, 0, 1, 0, 0, 64, 0])
            yield from h.keepalive()
            yield from h.control_out(0, [0x00, 5, 7, 0, 0, 0, 0, 0])             # SET_ADDRESS 7
            got["dev"] = yield from h.control_in(7, [0x80, 6, 0, 1, 0, 0, 18, 0])
            got["cfg9"] = yield from h.control_in(7, [0x80, 6, 0, 2, 0, 0, 9, 0])
            got["cfg"] = yield from h.control_in(7, [0x80, 6, 0, 2, 0, 0, 255, 0])
            yield from h.keepalive()
            got["lang"] = yield from h.control_in(7, [0x80, 6, 0, 3, 0, 0, 255, 0])
            got["product"] = yield from h.control_in(7, [0x80, 6, 2, 3, 9, 4, 255, 0])
            yield from h.control_out(7, [0x00, 9, 1, 0, 0, 0, 0, 0])             # SET_CONFIGURATION 1
            msg = list(b"time is data")
            yield from h.control_out(7, [0x40, 1, 0, 0, 0, 0, len(msg), 0], msg)
            got["echo"] = yield from h.control_in(7, [0xC0, 2, 0, 0, 0, 0, len(msg), 0])

        host = bench.add(UsbHost(DM, DP, self.BIT, self.CONNECT, linux))
        serve(bench, host, fn, latency, round(2_000_000 * self.BIT / 18))
        return bench, host, fn, got

    def test_enumeration(self):
        bench, host, fn, got = self.enumerate()
        self.assertTrue(host.done, "the host finished")
        self.assertEqual(bench.errors(), [])
        self.assertEqual(got["dev8"], DEVICE)
        self.assertEqual(got["dev"], DEVICE)
        self.assertEqual(got["cfg9"], CONFIG[:9])
        self.assertEqual(got["cfg"], CONFIG)
        self.assertEqual(got["lang"], STRINGS[0])
        self.assertEqual(got["product"], STRINGS[2])
        self.assertEqual(got["echo"], list(b"time is data"))
        self.assertEqual((fn.address, fn.configuration), (7, 1))
        self.assertGreater(host.naks, 0, "INs NAKed while the host had no packet")
        self.assertTrue(all(2 <= t <= 7.5 for t in host.turnarounds), host.turnarounds)
        self.assertTrue(all(1.875 <= e <= 2.25 for e in host.eops), sorted(set(host.eops)))
        self.assertFalse(bench.chip.sms[0].late)
        packets = sigrok_usb(bench, DP, DM, self.BIT)
        self.assertTrue(packets and all(p["sync"] for p in packets), "sigrok: every SYNC")
        data = [p for p in packets if p["pid"] in ("DATA0", "DATA1")]
        self.assertTrue(all(p["crc_ok"] for p in data), "sigrok: every CRC16, the host's and the chip's")
        self.assertEqual(sum(p["pid"] == "NAK" for p in packets), host.naks, "sigrok: the NAKs")

    def test_crc_error_not_acked(self):
        """A SETUP whose data packet has a wrong CRC16 gets no answer (the host times out and
        sends it again); then the request goes through."""
        bench = Bench(n_sm=1, pullups=1 << DM)
        bench.load(0, (HERE / "usb_dev.asm").read_text(), pau_half=round(self.BIT * 128), x=2 * round(self.BIT * 128))
        fn, got = UsbFunction(), {}
        setup = [0x80, 6, 0, 1, 0, 0, 18, 0]

        def script(h):
            yield from h.send(devices.usb_token_states(h.SETUP, 0))
            yield from h.idle(2)
            yield from h.send(usb_states(h.DATA0, setup, crc=crc16_usb(setup) ^ 0x0100))
            got["bad"] = yield from h.listen()
            yield from h.idle(20)
            got["dev"] = yield from h.control_in(0, setup)

        host = bench.add(UsbHost(DM, DP, self.BIT, self.CONNECT, script))
        serve(bench, host, fn, 500, round(200_000 * self.BIT / 18))
        self.assertEqual(bench.errors(), [])
        self.assertIsNone(got["bad"], "no ACK for a wrong CRC16")
        self.assertEqual(got["dev"], DEVICE)
        self.assertEqual(fn.requests, [(0x80, 6, 0x100, 0, 18)], "the broken SETUP never reached the host")


class UsbDevice50MHzTest(UsbDeviceTest):
    """The same at the chip's 50 MHz: 33.33 clocks a bit, its edges on the tick grid (H = 4267
    ticks, 78 ppm)."""

    BIT, CONNECT = 50 / 1.5, 2


if __name__ == "__main__":
    unittest.main()
