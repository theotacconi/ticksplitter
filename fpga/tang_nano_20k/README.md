# Ticksplitter on the Sipeed Tang Nano 20K

`tang_top.v` wraps `tt_um_theotacconi_ticksplitter` as taped out (**1 SM**) for the Tang Nano 20K (`GW2AR-LV18QN88C8/I7`), clocked directly from the 27 MHz crystal (SPI SCLK <= 4.5 MHz).

## FPGA Delay Lines (`tick_line_gowin.v`)

Replaces `src/tick_line_cells.v` with the same modules and ports as `src/tick_line.v`:

- **`tick_line`**: Gowin `ALU` carry chain (`ALU_MODE = 2`, `COUT = CIN`, `SUM = ~CIN`) split into `STRIDE` sub-chains of 226 ALUs each (one GW2AR-18 row). Every `STRIDE`-th tap is sampled on `SUM` by `DFFS` (`ql`, posedge) and `DFFNS` (`qh`, negedge), inverted at the output. Default `STRIDE = 3` (678 ALUs, 2 row junctions) spans ~22-24 ns on silicon (~36 ps/tap average including junctions), covering half a 27 MHz period (18.52 ns) while stepping across >1 CLS per tap to avoid empty bins. Synthesized with `abc -lut 4` (not `abc9`, which folds constant carry chains).
- **`tick_out`**: pass-through (`q = d`); no sub-clock edge placement on the FPGA.

## Utilization & Timing (GW2AR-18, 27 MHz)

- **LUT4 (LUT + ALU)**: 16,460 / 20,736 (79%; 12,434 LUT + 4,026 ALU)
- **DFF**: 3,692 / 15,552 (23%)
- **BSRAM**: 2 / 46 (4%)
- **MULT18X18**: 4 / 48 (8%)
- **Fmax (`u_tt.clk`)**: 38.40 MHz (PASS at 27.00 MHz)

## Pins, Reset and LEDs

Leave the RGB LCD panel unplugged (`pio` shares the LCD connector). All I/O is 3.3 V LVCMOS. Only `uio[7:0]` (pins 0-7) are wired; pins 10-15 are unused.

| Signal | FPGA pin | Header | Direction | Notes |
|---|---|---|---|---|
| SPI SCLK | 73 | J6 | in | mode 0, <= 4.5 MHz, pulled down |
| SPI MOSI | 74 | J6 | in | pulled down |
| SPI CS_n | 76 | J6 | in | pulled up |
| SPI MISO | 75 | J5 | out | |
| HOST_IRQ | 86 | J5 | out | |
| pio[0..4] | 27, 28, 29, 30, 31 | J6 | in/out | `uio[0..4]`, weak pull-ups |
| pio[5..7] | 41, 42, 48 | J5 | in/out | `uio[5..7]`, weak pull-ups |

- **S1** (pin 88): active-high reset (inverted in `tang_top`, OR'ed with a 16-cycle power-on reset).
- **LEDs (active low)**: `0` HOST_IRQ, `1` SPI frame (stretched), `2` `pio` input activity (stretched), `3` any `pio` driven, `4` reset active, `5` heartbeat (~0.8 Hz).

## Build

```sh
scripts/dev.sh fpga/tang_nano_20k/build.sh        # synthesize, P&R, pack -> build/tang_top.fs
fpga/tang_nano_20k/build.sh load                  # load SRAM (openFPGALoader -b tangnano20k)
fpga/tang_nano_20k/build.sh flash                 # write SPI flash
```

Gowin EDA alternative: `gw_sh build_gowin.tcl` (uses `tang_nano_20k.cst` and `tang_nano_20k.sdc`).
