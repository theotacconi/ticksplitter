# Ticksplitter Bug Findings

## 1. `latch_tau.py` formats PWL timestamps to 1 fs (`:.6e`), halving fitted `tau` and invalidating the published metastability MTBF

- **Where:** `test/timing/latch_tau.py:70`, `test/timing/latch_tau.py:95-105`
- **The promise:**
  > "By bisection on DT, the instant DT0 where Q can go either way; then for DT0 - delta (Q resolves high), the time Q takes to cross VDD / 2 after the gate closes: t(delta) = a + tau ln(1 / delta) (the regenerative loop), fitted over delta = 1e-13..1e-18 s." (`test/timing/latch_tau.py:5-8`)
- **What happens instead:**
  With `TCLOSE = 2e-9` and `SLEW = 50e-12`, line 70 formats the data-edge PWL breakpoints as `{TCLOSE + dt - SLEW / 2:.6e}`, which has only 7 significant digits (~`1.851543e-09`) — a **1 fs (`1e-15` s) quantization step**. The bisection loop (`while hi - lo > 1e-19`) converges `lo` to the midpoint of a 1 fs rounding boundary instead of `DT0`, and the subsequent regression points `delta = 1e-16, 1e-17, 1e-18` all round to the exact same netlist timestamp string as `lo`. Because ngspice receives identical netlists for the last three decades, `t(delta)` flattens on the right half of the fit, underestimating `tau` by roughly half (`~0.52x`) and exponentially inflating the reported MTBF (e.g., turning `KNOWLEDGE.md:255-259`'s slow-corner claim of `tau = 25.0 / 30.2 ps` and `MTBF = 2 years` into an invalid figure).
- **The evidence:**
  ```bash
  python3 -c '
  import math
  TCLOSE, SLEW = 2e-9, 50e-12
  tau_true, dt0_true = 100e-12, -1.2345673e-10
  def sim(dt):
      t_start = float(f"{TCLOSE + dt - SLEW / 2:.6e}")
      delta = dt0_true - (t_start - (TCLOSE - SLEW / 2))
      return (0.0, None) if delta <= 0 else (1.2, 200e-12 + tau_true * math.log(1 / delta))
  lo, hi = -300e-12, 300e-12
  while hi - lo > 1e-19:
      mid = (lo + hi) / 2
      if sim(mid)[0] > 0.6: lo = mid
      else: hi = mid
  ds = (1e-13, 1e-14, 1e-15, 1e-16, 1e-17, 1e-18)
  print("PWL strings:", [f"{TCLOSE + (lo - d) - SLEW / 2:.6e}" for d in ds])
  pts = [(math.log(1 / d), sim(lo - d)[1]) for d in ds]
  mx, mt = sum(x for x, _ in pts) / 6, sum(t for _, t in pts) / 6
  slope = sum((x - mx) * (t - mt) for x, t in pts) / sum((x - mx) ** 2 for x, _ in pts)
  print(f"true tau={tau_true*1e12:.1f} ps -> fitted tau={slope*1e12:.1f} ps ({slope/tau_true:.2f}x)")
  '
  ```
  Output: `delta = 1e-16, 1e-17, 1e-18` all format to the identical string `'1.851543e-09'`, and `true tau=100.0 ps -> fitted tau=52.2 ps (0.52x)`.
- **How sure you are:** certain

---

## 2. `Board.ask()` treats any SPI MISO reply starting with hex `'e'` (`PC` in `0xE0..0xEF`) as a bridge error

- **Where:** `board/board.py:134`
- **The promise:**
  > "`<hex words> -> one SPI transaction (CS_N low, the words, CS_N high): the MISO words` ... `anything else -> e <reason>`" (`board/pico/main.py:8,11`)
  > "`STATUS` ... `[15:8]` PC" (`sim/model/HOST.md:62`)
- **What happens instead:**
  `board/pico/main.py:88` formats SPI MISO words as lowercase 4-digit hex (`"%04x"`). In `board/board.py:134`, `Board.ask()` checks `if answer.startswith("e") or not ok(answer):` instead of `answer.startswith("e ")` (or `answer == "e"`). Whenever the first MISO word (`STATUS`, carrying `PC` in bits 15:8) falls in `0xE000..0xEFFF` — i.e., SM 0's `PC` is in `224..239` (`0xE0..0xEF`) — `answer` begins with `"e"` (e.g., `"e005 00e0"`), causing `Board.spi()` to crash with `OSError` on a valid SPI transaction.
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["board", "sim/model"]
  from board import Board, Model
  from host import Host
  from chip import PC
  h = Host(Board(Model()))
  h.write(0, PC, 0xE0)
  h.read(0, PC)
  '
  ```
  Raises `OSError: bridge: '6011 0000' -> 'e005 00e0'`.
- **How sure you are:** certain

---

## 3. `Pads._pad_in()` ignores played recordings on non-bidirectional input pins `11..15`

- **Where:** `board/board.py:69-70`
- **The promise:**
  > "a bidirectional pin it drives reads its own value back (including sub-clock timed-output edges), an undriven one the recording played on it, else its pull-up" (`board/board.py:56-58`)
  > "On pins 11..15 an input reads `ui_in`, not the value the chip drives" (`sim/model/HOST.md:161`)
- **What happens instead:**
  `Pads._pad_in()` computes `out & oe | ~oe & (TT_PADS[2] & ~self.played | ext)`. However, `sim/model/emu.py:129-132` (`pad_outputs()`) always sets `oe = 1` on output-only pads (`pins 10..15`, `only = pads_out & ~pads_bidir = 0xFC00`). Consequently `~oe` is `0` on pins `11..15`, completely masking out `ext` (the played recording) and feeding `out` back into `pin_in` instead. Running `board/listen.py <file.sr> --pin 11 --model` sees a flat-0 line instead of the recording.
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["board", "sim/model", "sim/learn"]
  from board import Model
  from learn import Capture
  m = Model({11: Capture(1, [])})
  m.chip.step(5)
  print("pin_in[11] =", m.chip.pin_in >> 11 & 1, "(expected 1)")
  '
  ```
  Prints `pin_in[11] = 0 (expected 1)`.
- **How sure you are:** certain

---

## 4. `programs/logic/record.asm` has a 1-clock blind window that permanently drops pin changes 4 clocks after a previous change

- **Where:** `programs/logic/record.asm:17-18`
- **The promise:**
  > "A change is seen one clock after it reaches the SM; the loop takes 5 clocks, so changes >= 5 clocks apart are each a record of their own, closer ones share one." (`programs/logic/record.asm:5-6`)
- **What happens instead:**
  When a pin change reaches `gpio_in` at clock `t0`, `wait 1 status pins_changed` completes at `t0`, `time x, now` runs at `t0 + 1`, `in x, 16 auto` at `t0 + 2`, `in pins, 16 auto` at `t0 + 3` (capturing `gpio_in` as of `t0 + 3`), and `time + x` at `t0 + 4`. If another pin changes on clock `t0 + 4`, `pins_changed` is `1` only during `t0 + 4` while `time + x` runs, and `prev_gpio_in` updates to the new level at the end of `t0 + 4`. On `t0 + 5`, `wait 1 status pins_changed` sees `pins_changed == 0` and stalls. Any pin change at `t0 + 4` is neither merged into the first record nor emitted as its own record — it is permanently lost even if the pin stays at the new level forever. (Swapping lines 17 and 18 fixes it.)
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["sim/model", "test/shared"]
  from bench import Bench, Device
  class Pulse(Device):
      def __init__(self, gap):
          super().__init__(); self.gap = gap; self.drive = {0: 0, 1: 0}
      def tick(self, t, levels):
          if t == 40: self.drive[0] = 1
          if t == 40 + self.gap: self.drive[1] = 1
  for gap in (3, 4, 5):
      b = Bench(); b.load(0, open("programs/logic/record.asm").read())
      b.add(Pulse(gap)); b.start(1); b.run(80)
      recs = [(b.received[0][i], hex(b.received[0][i+1])) for i in range(1, len(b.received[0]), 2)]
      print(f"gap={gap}: {recs}")
  '
  ```
  Prints:
  - `gap=3: [(44, '0x3')]` (merged)
  - `gap=4: [(44, '0x1')]` (pin 1's permanent rise completely lost)
  - `gap=5: [(44, '0x1'), (5, '0x3')]` (two records)
- **How sure you are:** certain

---

## 5. `programs/uart/uart_autobaud.asm` wraps 16-bit `Y` to `0` at its promised 512-clock bit time, setting `H = 0`

- **Where:** `programs/uart/uart_autobaud.asm:25-30`
- **The promise:**
  > "Rates: bit time 10..512 clocks (97.6 kbaud..5 Mbaud at 50 MHz)." (`programs/uart/uart_autobaud.asm:6`)
  > "PAU half-bit `H >= 256` ticks (at least 1 clock per half-bit) whenever PAU TX or RX is enabled." (`sim/model/ISA.md:883`)
- **What happens instead:**
  With `.unit 4` (16 ticks/unit), 8 bit times at `bit = 512` clocks is `(8 * 512 * 256) >> 4 = 65536`, which `time x` (line 25) clamps to `65535` (`0xFFFF`). For any `bit >= 511.9375` clocks (`X >= 65528`), `set y, 8` + `add y, x` (lines 26–27) wraps modulo 16 bits to `0..7`. `out null, 4` (line 29) then shifts `OSR` to `0`, and `time half osr` (line 30) sets **`H = 0` ticks**, violating the ISA constraint and causing the PAU receiver to flood the RX FIFO with hundreds of bogus `0x00` bytes and raise framing error IRQ 0.
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["sim/model", "test/shared"]
  from bench import Bench
  from devices import UartTx
  b = Bench(); b.load(0, open("programs/uart/uart_autobaud.asm").read())
  tx = b.add(UartTx(0, 512.0, [0x55, 0x41, 0x42], start=40, gap=2))
  b.start(1); b.run(tx.end + 600)
  sm = b.chip.sms[0]
  print(f"H={sm.H} rx_len={len(b.received[0])} first4={b.received[0][:4]} irq0={sm.irq_flags[0]}")
  '
  ```
  Prints `H=0 rx_len=699 first4=[65535, 0, 0, 0] irq0=True`.
- **How sure you are:** certain

---

## 6. `programs/uart/uart_duplex.asm` permanently starves TX and overflows PAU RX at its promised `H = 256..512` ticks

- **Where:** `programs/uart/uart_duplex.asm:20-35`
- **The promise:**
  > "Rate: PAU half-bit H ticks (default: 115200 baud at 50 MHz; override pau_half for any rate with H >= 256 ticks)." (`programs/uart/uart_duplex.asm:5-6`)
- **What happens instead:**
  In NRZ mode, PAU RX continuously pushes an idle `1` bit every `2H` ticks even on an idle RX line. Draining one idle `1` bit through `poll -> rx -> poll` (lines 21, 32, 33, 34) takes 4 clocks. For `256 <= H < 512` (`2 <= bit < 4` clocks), idle bits arrive faster than 1 per 4 clocks, overflowing the 16-bit PAU RX queue (`rx_overrun = True`) and holding `pau rx_ready` permanently high so TX never sends past its first byte. Even at `H = 512` (`bit = 4` clocks), queuing the first TX byte (lines 22–30) takes 9 clocks, during which 2 idle bits accumulate in the RX queue; thereafter 1 arrives and 1 drains every 4 clocks, so `rx_ready` never clears and TX is permanently starved after 1 byte.
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["sim/model", "test/shared"]
  from bench import Bench
  for h in (256, 384, 512):
      b = Bench(pullups=1 << 1)
      b.load(0, open("programs/uart/uart_duplex.asm").read(), pau_half=h)
      b.send(0, [0x41, 0x42, 0x43, 0x44])
      b.start(1); b.run(400)
      sm = b.chip.sms[0]
      print(f"H={h}: tx_left={len(sm.tx_fifo)}/4 rx_overrun={sm.rx_overrun}")
  '
  ```
  Prints:
  - `H=256: tx_left=3/4 rx_overrun=True`
  - `H=384: tx_left=3/4 rx_overrun=True`
  - `H=512: tx_left=3/4 rx_overrun=False`
- **How sure you are:** certain

---

## 7. `programs/usb/usb_rx.asm` misses SE0 (EOP) and corrupts packets at its promised `bit = 6..7` clocks (`H = 768` ticks)

- **Where:** `programs/usb/usb_rx.asm:28-31`, `programs/usb/usb_rx.asm:42-51`
- **The promise:**
  > "PAU half-bit H in ticks (default: 1.5 Mbit/s at 50 MHz, H = 4267 ticks, 78 ppm; minimum bit >= 6 clocks, H >= 768 ticks). Override pau_half for any rate. Tolerates >= +-2 % rate error (USB low speed allows 1.5 %) with edges jittered up to 1/16 bit." (`programs/usb/usb_rx.asm:3-5`)
- **What happens instead:**
  In `bit:` (lines 28–31), `jmp pau rx_ready, take` is tested before `jmp !pau line_00, bit`. Handling the 8th bit of a byte in `take:` (lines 42–48) takes 7 clocks, longer than a 6-clock bit. When SE0 begins immediately after the CRC's last byte, PAU RX decodes spurious bits during the 2-bit (12-clock) SE0; the first spurious bit is already queued before `take:` returns to `bit:`, keeping `rx_ready` high through `take -> more` until SE0 ends and the line returns to J. The program misses the packet's EOP entirely, appends extra bytes, and raises CRC error IRQ 1 even with 0% rate error and 0 jitter.
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["sim/model", "test/shared"]
  from bench import Bench
  from devices import UsbTx
  b = Bench(); b.load(0, open("programs/usb/usb_rx.asm").read(), pau_half=768)
  tx = b.add(UsbTx(0, 1, 6.0, [(0xC3, [0x12, 0x34, 0x56]), (0x4B, [0xAA, 0x55])], start=40, gap=8))
  b.start(1); b.run(tx.end + 200)
  sm = b.chip.sms[0]
  print(f"rx_len={len(b.received[0])} (want 13) irq0={sm.irq_flags[0]} irq1={sm.irq_flags[1]}")
  '
  ```
  Prints `rx_len=14 (want 13) irq0=False irq1=True`.
- **How sure you are:** certain

---

## 8. `programs/hdlc/hdlc_rx.asm` resets CRC too late on shared-flag back-to-back frames (`bit < 11` clocks) and at promised `H = 768` with `+4%` rate error

- **Where:** `programs/hdlc/hdlc_rx.asm:23-30`, `programs/hdlc/hdlc_rx.asm:39-49`
- **The promise:**
  > "override pau_half for any rate, minimum bit >= 6 clocks, H >= 768 ticks). ... Tolerates >= +-4 % rate error with 1/16 bit edge jitter" (`programs/hdlc/hdlc_rx.asm:3-7`)
  > "`jmp frame`" (`programs/hdlc/hdlc_rx.asm:49`, re-entering `frame:` directly after a closing `0x7E` flag to receive a following frame sharing the flag)
- **What happens instead:**
  1. When two back-to-back HDLC frames share a single `0x7E` flag, `in pins, 8` (line 39) through `end: -> jmp frame -> pau crc_reset` (line 30) takes 11 clocks after the closing flag's final `0` is decoded. For any bit period `< 11` clocks (e.g., `BIT = 8` clocks, `H = 1024`, 0% error, 0 jitter), frame 2's first data bit decodes into the CRC before `pau crc_reset` executes, wiping bit 0 from frame 2's CRC and emitting `0x7E01` (FCS wrong) despite intact bytes.
  2. Even on a single frame at the promised `H = 768` (`6` clocks/bit) with the promised `+4%` fast sender (`bit = 5.76` clocks), `hunt:` through `pau crc_reset` (lines 24–30) takes 6 clocks while data bit 0 (when `0`, re-anchoring NRZI) decodes in 5 clocks, again wiping bit 0 from the CRC.
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["sim/model", "test/shared"]
  from bench import Bench, EdgeScript
  from devices import crc16_x25
  def wire(frames, bit_ticks, start=40*256):
      bits = [1]*8 + [0,1,1,1,1,1,1,0]
      for data in frames:
          fcs = crc16_x25(data)
          ones = 0
          for b in [x >> k & 1 for x in data + [fcs & 0xFF, fcs >> 8] for k in range(8)]:
              bits.append(b)
              ones = ones + 1 if b else 0
              if ones == 5: bits.append(0); ones = 0
          bits += [0,1,1,1,1,1,1,0]
      bits += [1]*16
      steps, lv, t = [(0, {0: 1})], 1, start
      for b in bits:
          if b == 0: lv ^= 1; steps.append((round(t), {0: lv}))
          t += bit_ticks
      return steps, round(t)
  steps, end = wire([[0x11, 0x22], [0x00, 0x55]], 8 * 256)
  b = Bench(); b.load(0, open("programs/hdlc/hdlc_rx.asm").read(), pau_half=1024)
  b.add(EdgeScript(steps)); b.start(1); b.run(end // 256 + 100)
  print("shared flag (H=1024, 0% err):", [hex(w) for w in b.received[0]])
  '
  ```
  Prints `shared flag (H=1024, 0% err): ['0x1100', '0x2200', '0x1e00', '0x8100', '0x7e03', '0x0', '0x5500', '0x6f00', '0xa00', '0x7e01']` (frame 2's end word is `0x7e01`, FCS wrong, despite valid bytes and FCS).
- **How sure you are:** certain

---

## 9. `programs/uart/uart_rx.asm` silently drops back-to-back bytes as false starts at promised `bit = 8` clocks with `-3%` baud error

- **Where:** `programs/uart/uart_rx.asm:20-27`, `programs/uart/uart_rx.asm:33-44`
- **The promise:**
  > "Override unit / x / y for any rate (minimum bit >= 8 clocks). Tolerates +-3 % baud error and +-1/16 bit edge jitter back to back" (`programs/uart/uart_rx.asm:4-5`)
- **What happens instead:**
  `uart_rx.asm` does not flush channel A after the stop bit. When byte 0 has bit 7 = `0` (e.g., `0x00`), the bit-7-to-stop rising edge stays queued in channel A. After `wait until t` finishes at the stop bit's middle, `jmp good -> push -> wait event a` (pops the rising edge) `-> jmp start -> wait event a` (pops byte 1's start edge) `-> jmp event_level -> time event + y -> time + 256ticks -> wait until t -> jmp in_base 0, false_start` takes 10 clocks. At `bit = 8` clocks with a `-3%` fast transmitter (`7.76` clocks/bit), byte 1's start bit has already ended before `jmp in_base 0, false_start` samples `gpio_in`; because `wait until t` does not set `late`, it reads byte 1's data bit 0 instead of its start bit. Whenever byte 1 is odd (bit 0 = `1`, e.g. `0xFF`), the byte is silently discarded via `false_start:` with `late=False` and `irq0=False`.
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["sim/model", "test/shared"]
  from bench import Bench
  from devices import UartTx
  b = Bench(); b.load(0, open("programs/uart/uart_rx.asm").read(), unit=0, x=8*256, y=4*256)
  tx = b.add(UartTx(3, 8.0 * 0.97, [0x00, 0xFF, 0x00, 0xFF], start=20, gap=0))
  b.start(1); b.run(tx.end + 200)
  sm = b.chip.sms[0]
  print("got:", [hex(w >> 8) for w in b.received[0]], "late:", sm.late, "irq0:", sm.irq_flags[0])
  '
  ```
  Prints `got: ['0x0', '0x0', '0xff'] late: False irq0: False` (silently dropped the first `0xFF`).
- **How sure you are:** certain

---

## 10. `programs/i2s/i2s_duplex.asm` sets `late` across `H = 1536..2400` ticks, violating its promised `H >= 1536` minimum

- **Where:** `programs/i2s/i2s_duplex.asm:37-46`
- **The promise:**
  > "Parameters: .unit 0, Y = BCLK half-period H in ticks (default 4167 ticks -> 48 kHz stereo at 50 MHz, 80 ppm; H >= 1536 ticks / 6 clocks: a sample waits for its pin 2.5 clocks)." (`programs/i2s/i2s_duplex.asm:8-9`)
- **What happens instead:**
  `in pins, 1 @t` (line 43) stalls until `now == s(T_rise) + 512` (2 to 3 clocks after `T_rise`). Five more instructions execute before the second timed write at `T_rise + H` (`push`, `time + y`, `jmp !osre`, `out pins, 1 @t`, `set pins, 0b00 @t`), and a timed write needs `>= 2` clocks lead (`T - now >= 512`). Therefore `set pins, 0b00 @t` (line 40) requires `H >= 9` clocks (`2304` ticks) for integer `H` and `H >= 10` clocks (`2560` ticks) for fractional `H`, setting `sm.late = True` for every `H` in `1536..2303` and fractional `H` up to `2558`.
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["sim/model", "test/shared"]
  from bench import Bench
  from devices import I2sCodec
  for h in (1536, 2048, 2400, 2560):
      b = Bench(); b.load(0, open("programs/i2s/i2s_duplex.asm").read(), y=h)
      b.add(I2sCodec(1, 2, 0, 3, send=[(0x1234, 0x5678)]))
      b.send(0, [0x1111, 0x2222, 0x3333, 0x4444])
      b.start(1); b.run(2000)
      print(f"H={h}: late={b.chip.sms[0].late}")
  '
  ```
  Prints `H=1536: late=True`, `H=2048: late=True`, `H=2400: late=True`, `H=2560: late=False`.
- **How sure you are:** certain

---

## 11. `programs/modbus/modbus_slave.asm` overflows channel A on RS-485 reply echoes, and `test_modbus.py` never models echo so `assertFalse(overrun)` cannot catch it

- **Where:** `programs/modbus/modbus_slave.asm:97-119`, `programs/modbus/test_modbus.py:138-159,189,214`
- **The promise:**
  > "Pins: in_base = tick_a (0, transceiver RO), set_base = out_base (1, DI), set_base + 1 (2, DE), both timed outputs. Echoes of the reply on RO are dropped." (`programs/modbus/modbus_slave.asm:9-10`)
  > `self.assertFalse(bench.chip.sms[0].overrun)` (`programs/modbus/test_modbus.py:189,214`)
- **What happens instead:**
  During the multi-byte reply loop (`byte:` / `tx_bit:`, lines 97–113), `modbus_slave.asm` never executes `flush a`, flushing channel A only once after DE falls at line 119. Behind a half-duplex RS-485 transceiver whose RO echoes DI onto pin 0 (`tick_a`) while DE is high (the setup line 10 and line 117 explicitly assume), the reply's edges overflow channel A's 4-deep queue within the first byte and permanently set sticky `overrun` (which `flush a` does not clear, per `ISA.md:288` — the same bug class fixed in `lin_master.asm`, `docs/bugs.md:8`). Meanwhile, `test_modbus.py:149-150` connects `UartTx` only to `RX` and `UartRx` only to `TX` with no echo when `DE` is high, so zero echo edges ever reach pin 0 and the `assertFalse(overrun)` assertions cannot fail.
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["sim/model", "test/shared"]
  from bench import Bench, Device
  from devices import UartTx, UartRx, crc16_modbus
  class Rs485Echo(Device):
      def __init__(self, rx_pin, tx_pin, de_pin, req):
          super().__init__()
          self.rx_pin, self.tx_pin, self.de_pin = rx_pin, tx_pin, de_pin
          self.tx = UartTx(rx_pin, 16, req, start=40, stop_bits=2)
          self.drive = {rx_pin: 1}
      def tick(self, t, levels):
          self.tx.tick(t, levels)
          self.drive = {self.rx_pin: levels >> self.tx_pin & 1} if (levels >> self.de_pin & 1) else dict(self.tx.drive)
  req = [0x01, 0x03, 0x00, 0x00, 0x00, 0x02]; c = crc16_modbus(req); req += [c & 0xFF, c >> 8]
  rep = [0x01, 0x03, 0x04, 0x11, 0x22, 0x33, 0x44]; c = crc16_modbus(rep); rep += [c & 0xFF, c >> 8]
  b = Bench(); b.load(0, open("programs/modbus/modbus_slave.asm").read(), unit=0, y=8*256)
  b.add(Rs485Echo(0, 1, 2, req)); b.add(UartRx(1, 16, stop_bits=2))
  b.send(0, [len(rep), *rep]); b.start(1); b.run(5000)
  print("overrun =", b.chip.sms[0].overrun)
  '
  ```
  Prints `overrun = True`.
- **How sure you are:** certain

---

## 12. `test/lockstep/top_lockstep.py` mirrors RTL's own decoded SPI accesses without validating against MOSI and silently truncates short MISO lists

- **Where:** `test/lockstep/top_lockstep.py:72-78`, `test/lockstep/top_lockstep.py:110-120`
- **The promise:**
  > "every MISO word must be what the model reads: the STATUS of the previous transaction's SM during the header, the read words, 0 for RX_POP words beyond its count." (`test/lockstep/top_lockstep.py:6-8`)
- **What happens instead:**
  1. In `step()` (lines 72–76), `SpiTop` passes the RTL's own decoded `r["h_op"], r["h_sm"], r["h_addr"], r["h_wdata"]` directly into `chip.host()` and never checks that they match the `(hdr, words)` bit-banged on MOSI or that the expected number of host accesses actually fired.
  2. In `spi()` (lines 110–120), `expect` is built from `reads` (which only grows when `r["h_valid"]` fires) and compared using `zip(miso, expect)` without asserting `len(expect) == len(miso)`. If `spi.v` is broken so `h_valid` never asserts (a completely dead SPI slave), `reads` is `[]`, `expect` has length 1 (only the header STATUS), and `zip(miso, expect)` silently truncates and skips every data word!
  3. Similarly, for `OP_REG_WR`, `OP_TX_PUSH`, `OP_IMEM_WR`, and `OP_NOP`, `expect` never appends the data-word STATUS words at all, so `zip(miso, expect)` only ever checks `miso[0]` and never checks any data-word MISO STATUS.
- **The evidence:**
  Exact code argument from `test/lockstep/top_lockstep.py:72-78` and `110-120`:
  - `if r["h_valid"]: op = r["h_op"]; value = chip.host(op, min(r["h_sm"], len(chip.sms) - 1), r["h_addr"], r["h_wdata"])` — never cross-checked against `(hdr, words)`.
  - `for k, (got, want) in enumerate(zip(miso, expect)):` — `len(expect)` is `1 + len(reads)` for `OP_REG_RD` (or `1` for writes), never asserted equal to `len(miso)` (`1 + len(words)`). A mutant forcing `h_valid = 0` in `src/spi.v` leaves `chip` untouched (matching the untouched RTL) and shrinks `expect` to `[status0]`, passing `spi()` on all writes and reads.
- **How sure you are:** certain

---

## 13. `test/test.py` tests `OP_IMEM_RD` only on `[0x0000]` at address 0 (vacuous gate-level / cocotb test)

- **Where:** `test/test.py:185-187`
- **The promise:**
  > "`test_id_and_registers   ID (0x1154), reset values (0x01..0x1F, 0x30..0x3F), write and read back, IMEM_RD, the header's MISO`" (`test/test.py:10-11`)
- **What happens instead:**
  This is the **only** `OP_IMEM_RD` check in the entire cocotb and gate-level (`make GATES=yes`) test suite (`test/test.py`). It loads `prog = "loop:\njmp loop"`, which assembles to the single zero word `[0x0000]` at address `0`, and asserts `(await board.spi(header(OP_IMEM_RD, 0), [0, 0]))[2:] == [0]`. Any broken `OP_IMEM_RD` implementation that returns `0` (e.g., failing to read IMEM SRAM, wrong `load_imem` timing, or ignoring the address word) passes this check.
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["sim/model"]
  from asm import assemble
  print(list(assemble("loop:\njmp loop")))
  '
  ```
  Prints `[0]`, and `grep -n OP_IMEM_RD test/test.py` confirms line 187 is the sole `OP_IMEM_RD` test in `test/test.py`.
- **How sure you are:** certain

---

## 14. `board/bench_check.py:check_pico_edges()` cannot fail on arbitrarily large negative pin skew (`E_B - E_A <= -256` ticks)

- **Where:** `board/bench_check.py:47-59`, `board/bench_check.py:210`, `board/bench_check.py:217`
- **The promise:**
  > "channel A on pio 0 and B on each other pio time both edges, each pin's skew from pio 0 in ticks (rise / fall)." (`board/bench_check.py:193-194`) — failing when `abs(worst) > 256` (`board/bench_check.py:217`).
- **What happens instead:**
  `SKEW` sets `T = E_A - 256` (lines 52–53) and measures `time x` on channel B (line 55). Per `sim/model/ISA.md` (`sim/model/emu.py:1217`), `time x` saturates negative `E_B - T` to `0`. Whenever pin `q` leads pin `0` by `>= 256` ticks (e.g., `-1024` ticks / 4 clocks), `X` clamps to `0`, line 210 computes `0 - 256 = -256`, and line 217 evaluates `abs(-256) > 256` as `False` — reporting `ok` for arbitrarily large negative skews.
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["board", "sim/model", "test/shared"]
  from bench import Bench, EdgeScript
  import bench_check
  b = Bench(n_sm=1)
  b.load(0, bench_check.SKEW, tick_pins=0x1110)
  b.add(EdgeScript([(0, {0: 0, 1: 0}), (20 * 256, {1: 1}), (24 * 256, {0: 1})]))
  b.start(1); b.run(60)
  skew = b.received[0][0] - 256
  print(f"true_skew=-1024 -> word={b.received[0][0]}, reported={skew}, fails={abs(skew) > 256}")
  '
  ```
  Prints `true_skew=-1024 -> word=0, reported=-256, fails=False`.
- **How sure you are:** certain

---

## 15. `sim/model/asm.py:_pins()` silently concatenates space-separated pin numbers into a wrong pin (`.open_drain 1 2` sets pin 12)

- **Where:** `sim/model/asm.py:389-394`
- **The promise:**
  > "`.pin_mask <pins>` | the pins this SM may change (all)" / "`.open_drain <pins>` | pins that never drive high" / "`.pin_inv <pins>` | pins whose output is inverted" (`MANUAL.md:132-134`)
- **What happens instead:**
  `_pins()` parses its arguments with `"".join(parts).split(",")` (line 392) instead of splitting on whitespace and commas (unlike `.timed_out` at `sim/model/asm.py:531`, which uses `re.split(r"[\s,]+", ...)`). If a user writes space-separated pins such as `.open_drain 1 2`, `.pin_mask 1 0`, or `.pin_inv 1 5`, `"".join(["1", "2"])` produces `"12"`, silently configuring pin 12 (or 10, or 15) instead of pins 1 and 2 (or raising a syntax error).
- **The evidence:**
  ```bash
  python3 -c '
  import sys; sys.path[:0] = ["sim/model"]
  from asm import assemble
  p = assemble(".open_drain 1 2\nnop")
  m = p.cfg["open_drain_mask"]
  print(f"open_drain_mask = {m:#06x} (expected 0x0006 or syntax error)")
  '
  ```
  Prints `open_drain_mask = 0x1000 (expected 0x0006 or syntax error)` (bit 12 set; bits 1 and 2 clear).
- **How sure you are:** certain
