.program sent_rx
.certify 1
; SENT (SAE J2716) receiver, fast channel: sensor frames on in_base = tick_a (pin 0).
; Every pulse starts with a falling edge; its falling-to-falling length in SENT ticks is 56 for
; sync, 12 + value (12..27) for status, data and CRC nibbles. Channel A timestamps every falling
; edge to sub-clock resolution; T holds the previous falling edge's instant and `time x` measures
; P = (E - T) >> U.
; Rate: choose .unit U so nominal tick is 9..20 units (nominal sync S in 500..1120) and preset
; .y = 8 * S + 1 (default: 3 us tick at 50 MHz, U = 11 = 160 ns/unit, S = 1050, Y = 8401).
; Each sync updates S = P (detected when 28 P >= 16 S); nibbles are round(56 P / S) - 12 via a
; 5-step restoring division of 28 P by 8 S + 1. Promises +-20 % sensor clock, 4 or 5 tick low
; times, +-1/8 tick edge jitter, zero event overruns; no pause pulse.
; CRC4 x^4 + x^3 + x^2 + 1 via PAU crc_feed (seed 5 fed after status nibble; CRC == 0 is good).
; RX FIFO: a sync pushes 4 S (> 31); each nibble pushes value in bits 3:0 and CRC == 0 in bit 4.
; Rising edges are blanked for 12 units (~0.6..1.3 ticks, < 1/3 of the shortest legal 5.4-tick
; high time) while flushing channel A and preserving T, and falling edges within 12 units of T
; are ignored so a slow open-drain rise glitch cannot be taken as a pulse.
.clock 50MHz
.unit 11                        ; 2048 ticks = 160 ns = 8 clocks at 50 MHz
.y 8401                         ; 8 * 1050 + 1: nominal 3 us tick (56 * 3 us = 168 us = 1050 units)
.in_pins 0
.tick_a 0
.shift_in left
.push_thresh 5
.crc width=4 poly=0xD

    set x, 5
    mov osr, x                  ; OSR = 5 (for nibble offset q + 5 / q + 4)
init:
    wait event a
    jmp event_level, init_r     ; wait for first falling edge; blank rising edges
reanchor:
    time event + 0              ; T = E
edge:
    wait event a
    jmp event_level, rise       ; rising edge: blank slow-rise glitches without touching T
    time x                      ; P = (E - T) >> U
    jmp x 15, reanchor          ; idle gap >= 32768 units: re-anchor T = E
    mov isr, x                  ; save P
    set x, 12
    sub isr, x                  ; P - 12
    mov x, isr
    jmp x 15, edge              ; P < 12 units: ignore spurious falling edge, keep T
    set x, 12
    add x, isr                  ; restore X = P
    time event + 0              ; T = E
    add x, x
    add x, x                    ; 4 P
    mov isr, x
    add x, x
    add x, x
    add x, x                    ; 32 P
    sub x, isr                  ; 28 P
    sub x, y
    sub x, y                    ; 28 P - (16 S + 2)
    jmp x 15, nibble            ; 28 P < 16 S
    mov y, isr                  ; sync: S = P, ISR = 4 S
    add y, y                    ; 8 S
    set x, 1
    add y, x                    ; 8 S + 1 (bit 0 = 1 for quotient shift-in)
    push noblock                ; 4 S (> 31)
    irq 7                       ; next nibble is status
    jmp edge
nibble:
    add x, y                    ; 28 P - 8 S: first step's subtraction
    mov isr, null
    jmp test
step:
    sub x, y
test:
    jmp x 15, zero
    in y, 1                     ; quotient bit 1
    jmp next
zero:
    add x, y
    in null, 1
next:
    add x, x
    jmp !isr_full, step         ; 5 bits: q = floor(56 P / S), 12..27
    sub x, y                    ; remainder >= S / 4: round up
    jmp x 15, down
    mov x, isr
    add x, osr                  ; q + 5 (low 4 bits = q + 1 - 12)
    jmp got
down:
    mov x, isr
    add x, osr                  ; q + 5 (17..32, never 0)
    jmp x--, got                ; q + 4 (low 4 bits = q - 12)
got:
    mov isr, null
    in x, 4
    pau crc_feed, 4
    rev isr, status             ; CRC == CRC_RES = 0 (STATUS bit 12) to bit 3
    in null, 12                 ; ... alone, to bit 15
    rev isr, isr                ; ... to bit 0
    in x, 4                     ; ... to bit 4, value in bits 3:0
    push noblock
    jmp !irq 7, edge
    irq clear 7                 ; status nibble done: data starts, CRC seed 5
    pau crc_reset
    mov isr, null
    in osr, 4                   ; OSR = 5
    pau crc_feed, 4
    jmp edge
init_r:
    time event + 12             ; blank 12 units after rising edge
    wait until t
    flush a
    jmp init
rise:
    time x                      ; (E_rise - T) >> U (low time in units)
    jmp x 15, init_r            ; stale T (>= 32768 units): blank from E_rise and re-init
    mov isr, x                  ; ISR = low_units
    set x, 12                   ; blank 12 units (< 1/3 of shortest 5.4-tick high time)
    add isr, x                  ; ISR = low_units + 12
r_blk:
    flush a                     ; drop any slow-rise glitch edges (zero overrun)
    time x now                  ; X = (now - T) >> U (T untouched)
    sub x, isr                  ; X < ISR ?
    jmp x 15, r_blk
    jmp edge
