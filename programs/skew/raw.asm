.program raw
.certify 1
; skew.asm for raw mode (TICK_CFG[0] = 1, ISA.md, Timed inputs): for each edge on channel A,
; the next edge on channel B, as the codes the chip would convert, {bank, k}. The host converts
; them, with whatever reference line it likes (host.py, raw_offset): the chip's correction,
; undone or replayed. Two words an edge: bit 15 the level, bits 8:0 the code, A's then B's.
; T is never written: CTRL.RESET left it 0, so `time x` reads E itself.
.unit 0
.tick_a 5
.tick_b 4
.shift_in left
.push_thresh 16
.fifo_split 1            ; RX 248 words: 124 edges

    set x, 31               ; 32 clocks: let edges from before the start arrive
settle:
    jmp x--, settle
    flush a                 ; and drop them
    flush b
.wrap_target
    wait event a            ; an edge on A
    time x                  ; X = E_A: its code
    set y, 0
    jmp !event_level, a_low
    set y, 1
a_low:
    in y, 1
    in null, 6
    in x, 9 auto            ; level and code: one word
    wait event b            ; the same edge on B
    time x
    set y, 0
    jmp !event_level, b_low
    set y, 1
b_low:
    in y, 1
    in null, 6
    in x, 9 auto
.wrap
