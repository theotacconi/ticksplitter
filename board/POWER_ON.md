# First power-on

From reset to the first measured edges, on the Tiny Tapeout demo board with its RP2350 as the
chip's SPI master. Each step is a script that says ok or FAIL. Tested on the model
(`board/rp2350/test_rp2350.py`) and on the FPGA bench through a Pico 2 W, the same RP2350
(`board/captures/power_on_bench.txt`). The numbers to expect from silicon are in
`test/silicon/predictions.json`, sealed before the chip.

## Before

1. Nothing on the uio Pmod: the self-test drives pins 0-7 and reads them back on the same pads.
2. With the demo board's SDK: select `tt_um_theotacconi_ticksplitter`, clock it at 50 MHz, hold
   reset, release it.
3. The SPI (`sim/model/HOST.md`): SCLK on `ui_in[0]`, MOSI on `ui_in[1]`, CS_N on `ui_in[2]`,
   MISO on `uo_out[0]`, HOST_IRQ on `uo_out[1]`. Take the RP2350 GPIOs behind them from the
   SDK's pin map. Mode 0, 1 MHz is plenty.
4. Copy `board/rp2350/` to the RP2350: `ticksplitter.py`, `selftest_pins.py`, `power_on.py`
   and `images/` (`mpremote cp -r`, or `mpremote mount board/rp2350` for one run).

## Run

```python
from machine import Pin, SoftSPI
import power_on, ticksplitter
spi = SoftSPI(baudrate=1_000_000, polarity=0, phase=0,
              sck=Pin(SCLK), mosi=Pin(MOSI), miso=Pin(MISO))
power_on.main(ticksplitter.Chip(spi, Pin(CS_N, Pin.OUT, value=1)), 50_000_000)
```

Keep everything it prints (`mpremote run ... > out.txt`). The first FAIL stops it:

| Step | A FAIL means |
|---|---|
| ID 0x1154 | 0x0000 or 0xffff: MISO is not the chip's (another design selected, no clock, reset held, the wrong GPIO). Anything else: the SPI mode or the bit order. |
| pads, outputs, placers' gain | The registers' reset values (HOST.md) are not this design's. |
| IMEM from 0 and from 2 | Writes or reads of the program memory are lost: try a slower SPI. |
| REF measured | The delay lines' reference reads 0: the lines do not run. The chip still works as a clocked one (below). |

Then it runs the self-test on every bidirectional pin: the chip places an edge at every
fraction of a clock and times it back on the same pad. These are its first measured edges.

## After

```
python3 board/selftest_run.py --words out.txt --json m.json   # latency, scale, residual per pin
python3 test/silicon/compare.py m.json                         # each against the predictions
```

`compare.py` prints every quantity in or OUT of its predicted interval. On the FPGA, scale and
residual are OUT, as they must be: its placers are a wire.

## If the lines do not work

Write 0 to the placers' gain (`TICK_CFG[15:6]`): every edge leaves on its clock's edge, and the
chip is a clocked one. What still works then: `test/ablation/results.txt` (23 of 29 test files
keep every function; agents/KNOWLEDGE.md, "What the ticks add").
