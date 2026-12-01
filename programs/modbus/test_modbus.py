#!/usr/bin/env python3
"""Modbus RTU receiver fed by the reference UART transmitter: frames of 11-bit characters at
9600 baud from a 50 MHz clock (8 ppm), ended by 3.5 characters of silence; gaps of 1.5 characters
inside a frame; CRC-16/MODBUS checked on the chip (good and corrupted frames); a transmitter 2 %
fast or slow; random settings inside that (rates from 32 to 240 clocks/bit, jitter, gaps, frames
from 3.5 characters apart); a framing error. A slave on one SM (modbus_slave.asm): it receives the
request, checks its CRC, and sends the reply the host queued before the request arrived after the
request's 3.5 characters of silence, with DE around it and every TX and DE edge on the tick grid
in the model with zero drift; a request for another address gets no reply.
sigrok's UART decoder reads the same characters on every line, and its Modbus decoder the slave's
requests and replies, each with a CRC it finds correct.
Not covered: characters with parity (8E1, the standard's default; these programs take 2 stop
bits and no parity), dropping a frame with a gap of 1.5 to 3.5 characters inside, the fixed 750
us / 1.75 ms times above 19200 baud; the slave takes the host's queued reply for each request
in turn, so the host queues 0 for a request to another address."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
from bench import Bench, Device                          # noqa: E402
from devices import UartRx, UartTx, crc16_modbus         # noqa: E402
from sigrok import modbus as sigrok_modbus, uart as sigrok_uart   # noqa: E402
from seeds import seeded                                 # noqa: E402

RX, TX, DE = 0, 1, 2       # RS-485 transceiver: RO, DI, DE
MASTER = 3                 # a probe on the master's line, before the transceiver
UNIT = 4                   # 16 ticks/unit in modbus_rx.asm / modbus_slave.asm
FAST_BIT = 32              # clocks/bit for fast tests
CHAR = 11 * FAST_BIT       # clocks a character at FAST_BIT
GOOD, BAD = 0x0001, 0x0003


def y_for(bit_clocks):
    """Half-bit preset Y for `bit_clocks` clocks/bit at UNIT=4."""
    return round(bit_clocks * 128 / (1 << UNIT))


def adu(*pdu):
    """A frame with its CRC, low byte first."""
    crc = crc16_modbus(list(pdu))
    return list(pdu) + [crc & 0xFF, crc >> 8]


def words(frame, mark):
    return [b << 8 for b in frame] + [mark]


def run(frames, rx_bit=FAST_BIT, tx_bit=None, inner_gap=0.0, stop_low=frozenset(), frame_gap=4.0,
        jitter=0.0, seed=0, default_cfg=False):
    """Send the frames as one line: characters back to back (plus inner_gap characters: a number,
    or a function of nothing for one per gap), frames frame_gap characters apart, each bit's
    start up to +- jitter clocks off. Returns the bench and the words of the RX FIFO."""
    bench = Bench(pullups=1 << RX)
    if default_cfg:
        prog = bench.load(0, (HERE / "modbus_rx.asm").read_text())
        actual_rx_bit = (prog.config()["y"] << (prog.config()["unit"] + 1)) / 256
    else:
        y = y_for(rx_bit)
        bench.load(0, (HERE / "modbus_rx.asm").read_text(), y=y)
        actual_rx_bit = (y << (UNIT + 1)) / 256
    bit = tx_bit or actual_rx_bit
    data, gaps = [], []
    for f in frames:
        data += f
        gaps += [(inner_gap() if callable(inner_gap) else inner_gap) * 11 for _ in f[1:]] + [frame_gap * 11]
    tx = bench.add(UartTx(RX, bit, data, start=round(2.5 * actual_rx_bit), gap=gaps, stop_bits=2,
                          stop_low=stop_low, jitter=jitter, seed=seed))
    bench.start(1)
    bench.run(tx.end + round(actual_rx_bit))
    k = min(stop_low, default=len(data) - 1) + 1     # past a low stop bit no receiver keeps step
    assert sigrok_uart(bench, RX, bit, stop_bits="2.0")[:k] == data[:k], "sigrok: the characters"
    assert bool(sigrok_uart(bench, RX, bit, warnings=True, stop_bits="2.0")) == bool(stop_low)
    assert not bench.chip.sms[0].late, "no late sample"
    assert not bench.chip.sms[0].overrun, "no channel A overrun"
    return bench, bench.received[0]


class ModbusRx(unittest.TestCase):

    def test_9600_baud_from_50_mhz(self):
        bit = 50e6 / 9600
        request, reply = adu(0x11, 0x03, 0x00, 0x6B, 0x00, 0x03), adu(0x11, 0x06, 0x00, 0x01)
        reply[2] ^= 0x10                                   # corrupted on the line
        bench, got = run([request, reply], tx_bit=bit, default_cfg=True)
        cfg = bench.chip.sms[0]
        actual_bit = (cfg.y << (cfg.unit + 1)) / 256
        ppm = abs(actual_bit - bit) / bit * 1e6
        self.assertLessEqual(ppm, 10, f"9600 baud error {ppm:.1f} ppm")
        self.assertEqual(got, words(request, GOOD) + words(reply, BAD))
        self.assertFalse(bench.chip.sms[0].irq_flags[0])

    def test_frames_and_gaps(self):
        rnd = seeded(5)
        frames = [adu(*[rnd.randrange(256) for _ in range(n)]) for n in (1, 6, 20)]
        for inner_gap in (0.0, 1.5):
            with self.subTest(inner_gap=inner_gap):
                bench, got = run(frames, inner_gap=inner_gap)
                self.assertEqual(got, [w for f in frames for w in words(f, GOOD)])

    def test_baud_tolerance(self):
        frame = adu(0x01, 0x10, 0x00, 0x20, 0x00, 0x02, 0x04, 0xFF, 0x00, 0x55, 0xAA)
        for bit in (31.36, 32.64):                         # receiver: 32 clocks a bit
            with self.subTest(bit=bit):
                bench, got = run([frame, frame], tx_bit=bit)
                self.assertEqual(got, 2 * words(frame, GOOD))

    def test_sweep(self):
        """Random settings inside what modbus_rx.asm promises: rates from 32 to 240 clocks/bit
        (including fractional), a transmitter up to 2 % fast or slow with each bit up to 1/16 bit
        off, frames of 1 to 30 bytes rich in 0x00 and 0xFF, characters back to back or up to 1.5
        characters apart, frames 3.5 (the least Modbus allows, in the first two trials) to 8
        characters apart. Every byte read, every CRC verdict right."""
        rnd = seeded(25)
        for trial in range(4):
            rx_bit = rnd.uniform(32.0, 240.0)
            y = y_for(rx_bit)
            actual_rx_bit = (y << (UNIT + 1)) / 256
            off = [-0.02, 0.02, rnd.uniform(-0.02, 0.02), rnd.uniform(-0.02, 0.02)][trial]
            frames = [adu(*[rnd.choice([0x00, 0xFF, rnd.randrange(256)]) for _ in range(rnd.randrange(1, 29))])
                      for _ in range(3)]
            bad = rnd.randrange(3)
            frames[bad][rnd.randrange(len(frames[bad]))] ^= 1 << rnd.randrange(8)
            bit = actual_rx_bit * (1 + off)
            with self.subTest(trial=trial, rx_bit=f"{actual_rx_bit:.2f}", off=f"{off:+.2%}"):
                bench, got = run(frames, rx_bit=actual_rx_bit, tx_bit=bit,
                                 inner_gap=lambda: rnd.choice([0, rnd.uniform(0, 1.5)]),
                                 frame_gap=[3.5, 3.5, rnd.uniform(3.5, 8), rnd.uniform(3.5, 8)][trial],
                                 jitter=bit / 16, seed=rnd.randrange(1 << 30))
                self.assertEqual(got, [w for k, f in enumerate(frames) for w in words(f, BAD if k == bad else GOOD)])

    def test_framing_error(self):
        frame = adu(0x01, 0x05, 0x00, 0x13, 0xFF, 0x00)
        bench, got = run([frame], stop_low={2})
        self.assertTrue(bench.chip.sms[0].irq_flags[0])


class Rs485(Device):
    """A half-duplex transceiver: RO is the master's line, or DI's echo while DE is high; the
    master's line itself on the probe pin, for the decoder."""

    def __init__(self, master: UartTx) -> None:
        super().__init__()
        self.master, self.drive = master, {RX: 1, MASTER: 1}

    def tick(self, t: int, levels: int) -> None:
        self.master.tick(t, levels)
        line = self.master.drive[RX]
        self.drive = {RX: levels >> TX & 1 if levels >> DE & 1 else line, MASTER: line}


def slave(requests, replies):
    """The master sends the requests, each followed by 16 characters of silence (room for the
    reply), through the slave's RS-485 transceiver, which echoes the reply on RO; the host
    queued every reply (N, then the bytes) before the first request."""
    data, gaps = [], []
    for f in requests:
        data += f
        gaps += [0] * (len(f) - 1) + [16 * 11]
    y = y_for(FAST_BIT)
    bench = Bench(n_sm=1, pullups=1 << RX | 1 << TX)
    bench.load(0, (HERE / "modbus_slave.asm").read_text(), y=y)
    bench.send(0, [w for r in replies for w in [len(r)] + r])
    master = UartTx(RX, FAST_BIT, data, start=80, gap=gaps, stop_bits=2)
    bench.add(Rs485(master))
    reply = bench.add(UartRx(TX, FAST_BIT, stop_bits=2))
    bench.start(1)
    bench.run(master.end)
    ends = []                                              # each request's last stop bit ends
    t = 80
    for f in requests:
        t += len(f) * CHAR
        ends.append(t)
        t += 16 * CHAR
    return bench, reply, ends


def check_reply_ticks(tc, bench, answer, bit_ticks):
    """Every TX edge and DE edge of the reply is on the tick grid with zero drift."""
    tx_edges = bench.ticks(TX)
    line = [b for d in answer for b in [0] + [d >> i & 1 for i in range(8)] + [1, 1]]
    want = [(k, line[k]) for k in range(len(line)) if (k == 0 or line[k] != line[k - 1])]
    tc.assertEqual(len(tx_edges), len(want))
    t0 = tx_edges[0][0]
    for (k, lv), (inst, glv) in zip(want, tx_edges):
        tc.assertEqual(glv, lv)
        tc.assertEqual(inst - t0, k * bit_ticks, f"TX bit {k} edge on the tick grid")
    de_edges = bench.ticks(DE)
    tc.assertEqual([(lv) for _, lv in de_edges], [1, 0])
    tc.assertEqual(de_edges[0][0], t0 - bit_ticks, "DE rises 1 bit before start bit (0 ticks)")
    tc.assertEqual(de_edges[1][0], t0 + len(line) * bit_ticks,
                   "DE falls exact at end of last stop bit (0 ticks)")


class ModbusSlave(unittest.TestCase):

    def test_reply_after_the_request(self):
        request = adu(0x11, 0x03, 0x00, 0x6B, 0x00, 0x01)
        answer = adu(0x11, 0x03, 0x02, 0x12, 0x34)
        bench, reply, (end,) = slave([request], [answer])
        self.assertEqual(bench.received[0], words(request, GOOD))
        self.assertEqual(reply.frames, answer)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        start = next(t for t, lv in bench.edges(TX) if lv == 0)
        self.assertGreaterEqual(start - end, 3.5 * CHAR)  # the silence, though queued long before
        self.assertLess(start - end, 4 * CHAR)
        de = bench.runs(DE)                                # DE high only around the reply
        self.assertEqual([lv for lv, _ in de], [0, 1, 0])
        on, off = de[0][1], de[0][1] + de[1][1]
        self.assertLess(on, start)
        self.assertGreaterEqual(off, start + len(answer) * CHAR)
        self.assertLess(off, start + len(answer) * CHAR + FAST_BIT)
        check_reply_ticks(self, bench, answer, y_for(FAST_BIT) << (UNIT + 1))
        self.assertEqual(sigrok_modbus(bench, MASTER, TX, FAST_BIT), [
            "Slave ID: 17", "Function 3: Read Holding Registers", "Start at address 0x6B / 30108",
            "Read 1 units of data", "CRC correct",
            "Slave ID: 17", "Function 3: Read Holding Registers", "Byte count: 2", "0x1234 / 4660",
            "CRC correct"], "sigrok")

    def test_no_reply_then_reply(self):
        other = adu(0x22, 0x03, 0x00, 0x00, 0x00, 0x01)    # for another slave: N = 0
        request = adu(0x11, 0x06, 0x00, 0x01, 0x00, 0x03)
        bench, reply, ends = slave([other, request], [[], request])     # a write echoes it
        self.assertEqual(bench.received[0], words(other, GOOD) + words(request, GOOD))
        self.assertEqual(reply.frames, request)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        start = next(t for t, lv in bench.edges(TX) if lv == 0)
        self.assertGreaterEqual(start - ends[1], 3.5 * CHAR)
        self.assertEqual([lv for lv, _ in bench.runs(DE)], [0, 1, 0])
        check_reply_ticks(self, bench, request, y_for(FAST_BIT) << (UNIT + 1))
        rows = sigrok_modbus(bench, MASTER, TX, FAST_BIT)
        self.assertEqual([r for r in rows if r.startswith(("Slave ID", "CRC"))],
                         ["Slave ID: 34", "CRC correct", "Slave ID: 17", "CRC correct",
                          "Slave ID: 17", "CRC correct"], "sigrok: two requests, one reply")


if __name__ == "__main__":
    unittest.main()
