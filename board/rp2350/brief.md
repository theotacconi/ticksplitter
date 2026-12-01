# Brief: a MicroPython driver for the chip, for the demo board's RP2350

Given to Gemini (`agy`) on 2026-12-01, in its own git worktree; reviewed and tested by Claude
on the bench before anything was committed.

## What to build

Ticksplitter is a chip driven over SPI (`sim/model/HOST.md`). On the PC, `sim/model/host.py`
is the reference driver: `Host.load` writes a program and its configuration as SPI
transactions, `start`, `push`, `pop`, `drain`, `wait_rx` run it. On the Tiny Tapeout demo
board the chip's SPI master is an RP2350 running MicroPython, which cannot run the assembler.

Build two files, nothing else:

1. `board/rp2350/image.py` (CPython, runs on the PC): `python3 board/rp2350/image.py
   <program.asm> [field=value ...] -o <name>.json` writes the *image* of a load: the exact list
   of SPI transactions `Host.load(0, assemble(source), **fields)` sends, each as a list of
   16-bit words (header first). Get them by running `Host.load` against an object whose
   `spi(header, words)` records `[header, *words]` and answers reads as `sim/model/chip.py`'s
   `Chip` would (wrap a real `Chip`: record, then pass the call through). Keyword fields are
   parsed as integers (`0x..` allowed), e.g. `set_base=4 tick_pins=0x1415`. Also write
   `board/rp2350/images/` with the images of `programs/skew/skew.asm`,
   `programs/logic/edges.asm` and `programs/uart/uart_tx.asm`, each with its own defaults, via a `make_images()` function the script runs with `--all`.
2. `board/rp2350/ticksplitter.py` (MicroPython, runs on the RP2350; also importable by CPython
   for its tests): a class `Chip(spi, cs, irq=None)` taking a `machine.SPI` (mode 0, 8-bit
   bytes, MSB first; a 16-bit word is two bytes, high first) and a CS_N `machine.Pin`, with:
   `xfer(words) -> words` (one transaction: CS_N low, the words, CS_N high), `write(n, addr,
   *words)`, `read(n, addr, count=1)`, `load(image)` (replays the image's transactions in
   order, after stopping every SM: write CTRL = 0x10 first, as the board scripts do), `start(mask)`,
   `push(n, words)`, `pop(n, count=1)`, `rx_level(n)`, `drain(n)`, `wait_rx(n, count, polls=5000)`.
   Each method sends exactly the transactions `host.py`'s method of the same name sends (read
   `host.py` and `chip.py` for the headers, register addresses and FIFO_LEVEL's fields; copy the
   constants you need into the file, each with the name `chip.py` gives it). Keep it under 120
   lines, no classes beyond `Chip`, no dependencies beyond `machine` and `json`, and a
   `load_image(path)` helper that reads an image file.

## What "done" means

- `python3 -m unittest board/rp2350/test_rp2350.py` passes; write that test too. It checks, for
  each of the three images and for `pop`, `push`, `start`, `rx_level`, `drain`, that
  `ticksplitter.Chip` driven through a fake `spi`/`cs` (recording the bytes of each transaction
  between CS_N low and high) sends byte for byte what `host.py`'s `Host` sends to a `Chip` of
  `sim/model/chip.py` for the same calls; and that the skew image, loaded through
  `ticksplitter.Chip` into the model (`fake spi` passing each transaction to the model's
  `Chip.spi`), runs and returns one word per edge for edges written with the model's pins.
- The style of the repository: short docstrings in plain English that say what, not how; no
  comments that repeat the code; `from __future__ import annotations` in CPython files; lines
  of at most 110 characters; no new dependencies.

## Rules

- Edit or create only `board/rp2350/image.py`, `board/rp2350/ticksplitter.py`,
  `board/rp2350/test_rp2350.py` and `board/rp2350/images/*.json`. Change nothing else.
- Do not commit, push, or run anything that touches the hardware (`/dev/ttyACM*`, `mpremote`,
  `openFPGALoader`). Do not read or write `ROADMAP.md`.
- When done, print a short summary: the files, the test command and its result.
