# Brief: an independent ISA checker for Ticksplitter

This is the whole brief given to the checker's author (Gemini, through `agy`), who saw only this
file, `ISA.md` and `HOST.md`, in an empty directory: never the RTL, the reference model or its
tests. It is kept here as it was given.

## The task

Write `isa_check.v`: one Verilog-2005 module, `isa_check`, that checks a Ticksplitter state
machine (SM) against the ISA, one instruction at a time, from what is written in `ISA.md` and
`HOST.md` alone. A formal tool (Yosys and SymbiYosys, `read -formal`) will connect it to an SM
and try every instruction in every state; every `assert` you write must hold for an SM that
follows the ISA. If the ISA text is ambiguous, choose the most literal reading, and write a
comment beginning `// AMBIGUOUS:` that says what you assumed: those comments are reviewed.

Do not run any tool and do not read anything outside this directory. Write only `isa_check.v`.

## What the checker sees

Each clock, `valid = 1` means an instruction issued and completed in this clock, without
stalling (instructions that stall, and clocks with host register writes, are not shown).
Everything is sampled at that clock: the `_n` inputs are the same state at the start of the next
clock, after the instruction. Everything else is the state at the start of this clock.

```verilog
module isa_check (
    input wire        clk,
    input wire        valid,
    input wire [15:0] insn,              // the instruction
    input wire [7:0]  pc, pc_n,          // its address; the PC after it
    // configuration (HOST.md)
    input wire [7:0]  wrap_bot, wrap_top,          // WRAP
    input wire [3:0]  in_base,                     // PINBASE
    input wire        isr_right, osr_right,        // MISC[0], MISC[1]: shift right when 1
    input wire [3:0]  push_thr, pull_thr,          // MISC thresholds, 0 means 16
    input wire [3:0]  unit,                        // UNIT: U
    // state
    input wire [15:0] x, y, isr, osr, x_n, y_n, isr_n, osr_n,
    input wire [4:0]  isr_cnt, osr_cnt, isr_cnt_n, osr_cnt_n,
    input wire [31:0] t, t_n,                      // the cursor T, in ticks
    input wire [31:0] e, e_n,                      // E, the last popped event's instant
    input wire [15:0] s, s_n,                      // S, the @t+ cadence
    input wire [31:0] h, h_n,                      // H, the PAU half-bit (PAU_HALF_LO/HI)
    input wire        passed_r, passed_r_n,        // passed's sticky register (below)
    input wire [31:0] cond, cond_n,                // COND: slot i in [8 i +: 8]
    input wire [7:0]  irq, irq_n,                  // this SM's IRQ flags
    input wire [7:0]  peer_irq,                    // the peer SM's IRQ flags
    input wire        peer_we,                     // this instruction writes a peer flag...
    input wire [2:0]  peer_idx,                    // ...this one...
    input wire        peer_val,                    // ...to this value
    input wire        timeout, timeout_n,          // the timeout flag (SM status 3)
    input wire        ev_level, ev_level_n,        // SM status 9
    input wire        ev_chan, ev_chan_n,          // SM status 10
    input wire        late, overrun,               // SM status 11, 12
    // around the SM, at the start of this clock
    input wire [23:0] now,                         // chip time in clocks: now in ticks is now * 256
    input wire [15:0] gpio_in, prev_gpio,          // the pins, this clock and the clock before
    input wire [7:0]  pau_status,                  // PAU status [7:0] (Conditions table)
    input wire        pau_tx_on, pau_rx_on,        // PAU transmitter, receiver on
    input wire        tx_empty,                    // TX FIFO empty (SM status 6)
    input wire [15:0] tx_data,                     // the word a PULL would take
    input wire        rx_full                      // RX FIFO full (SM status 7)
);
```

- `passed`, the condition (SM status 13), is `passed_r | (now * 256 is at or after T)`, the
  difference taken modulo 2^32 as a signed number (bit 31 clear: at or after). `passed_r_n` is 0
  when the instruction writes `T`, else this clock's `passed` (the register keeps it: sticky).
- Not seen: pin values and directions, the timed-write and event queues, the FIFOs' contents
  beyond their front, the PAU's insides. For an instruction whose effect is there (a pin write,
  a FIFO push, a PAU action, an event taken), check everything you can see: that the seen state
  it should not change is unchanged, the PC, counts and registers it changes.
- Every state input not written by the instruction must be unchanged in its `_n` copy.

## What to check

Every opcode and every field of `ISA.md` sections 1 and 2 (Time, the state machine: formats,
operand codes, JMP, TIME, IN / OUT, ALU, WAIT, Control, SET, Conditions), reserved encodings
(NOP) included, and the time arithmetic of section 1 as far as these inputs show it. Express each
rule as an `assert` inside `always @(*)` blocks, under `if (valid)`, in a `` `ifdef FORMAL ``
block, for example:

```verilog
`ifdef FORMAL
    always @(*) if (valid && insn[15:13] == 3'b000 && insn[12:10] == 3'b000)
        assert (pc_n == insn[7:0]);
`endif
```

Write plain Verilog-2005 otherwise (functions, `wire`, `reg`, `always @(*)`): no SystemVerilog
types, no `$past`, no concurrent assertions. Keep it as short and readable as the ISA allows,
one block per instruction, with a comment pointing at the ISA section each rule comes from.

## Done

`isa_check.v` with the module above, checking every instruction of the ISA through these inputs,
and a final comment that lists what you could not check from these inputs and why.
