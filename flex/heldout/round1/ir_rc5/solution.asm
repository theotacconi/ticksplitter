; ir_rc5: an RC-5 infrared remote control transmitter (Philips RC-5, 36 kHz carrier).
;
; pin 0: the receiver-module view of the transmission, idle high, low while the carrier is on.
; pin 1: the IR LED drive, the 36 kHz carrier (29 % duty) while pin 0 is low, low otherwise.
; Host: one word per frame, bit 11 toggle, bits 10..6 address, bits 5..0 command.
;
; Time base, 50 MHz clock, a unit is 8 ticks (U = 3):
;   carrier period P = 44444 units = 355552 ticks = 27.7775 us (36.0004 kHz, -10 ppm)
;   high time      D = 13000 units                = 8.125 us   (29.25 % of P)
;   a half bit is 32 P (888.88 us), a bit 64 P, a frame slot 4096 P (113.777 ms).
; Every edge of both pins is placed to the tick by the two timed outputs. A carrier burst's
; first rising edge comes 128 units (1024 ticks, 80 ns) after pin 0 falls; all its pulses keep
; that phase, so a 64-pulse burst (two carrier halves in a row) is one unbroken carrier.

.program ir_rc5
.unit 3
.x 13000                ; D, the carrier's high time (moved to S at start)
.y 31444                ; P - D, its low time
.set_pins 0 2           ; set writes pin 0 (bit 0) and pin 1 (bit 1) together
.timed_out 0, 1         ; both pins placed to the tick
.shift_in left
.shift_out left
.push_thresh 16
.pull_thresh 16

    set pins, 1             ; pin 0 high, pin 1 low
    set pindirs, 3          ; then drive them (level and enable never change in one clock)
    time step x             ; S = D: "set pins, ... @t+" moves T by the high time
.wrap_target
    pull block              ; the frame's word
    time at least now + 511 ; after idle: start in 4088 ticks; back to back: keep the slot
    mov isr, null           ; build the 14 frame bits: 1, 1, word[11:0]
    set x, 3
    in x, 2
    in osr, 12
    mov osr, isr            ; OSR = 0b00_11_tttt..., its count 0
    out null, 2             ; 14 bits left; osr_empty after the last
bit:
    out x, 1                ; the next bit, most significant first
    jmp x--, one
                            ; ---- a 0: carrier, then none
    set pins, 0 @t          ; pin 0 falls (or stays low) at the half's start
    time + 128              ; the burst's phase: 80 ns after pin 0
    set x, 31
on0:
    set pins, 2 @t+         ; carrier rise, T += D
    set pins, 0 @t          ; carrier fall
    time + y                ; T += P - D
    jmp x--, on0
    time - 128              ; back on the half-bit grid
    set x, 31
off0:
    set pins, 1 @t+         ; pin 0 high (it rises on the first), T += D
    time + y
    jmp x--, off0
    jmp next
one:                        ; ---- a 1: no carrier, then carrier
    set x, 31
off1:
    set pins, 1 @t+
    time + y
    jmp x--, off1
    set pins, 0 @t
    time + 128
    set x, 31
on1:
    set pins, 2 @t+
    set pins, 0 @t
    time + y
    jmp x--, on1
    time - 128
next:
    jmp !osr_empty, bit
                            ; ---- the rest of the 4096 P slot: 3200 P without carrier
    mov isr, null           ; ISR's count is the outer counter: 16 x 200 periods
gap:
    set x, 199
gap_p:
    set pins, 1 @t+         ; pin 0 rises at the frame's end if the last half had carrier
    time + y
    jmp x--, gap_p
    in null, 1
    jmp !isr_full, gap
.wrap
