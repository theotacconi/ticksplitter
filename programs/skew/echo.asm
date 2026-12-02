.program echo
.certify 1
; A device's answer time: drives pin set_base high, then low, and times each edge's answer on
; channel A from the edge itself, read back on channel B (the pin's own pad: the chip's output
; delay is not counted). Pushes one word per edge, rising first: E_A - E_B in ticks (up to 256
; clocks). U = 0: a tick is 1/256 of a clock (145 ps at 27 MHz). The next edge leaves 2 clocks
; after the answer: a device that never answers stalls the program. Pins as on the Tang Nano
; demo: out on pio 2 (the wire to the Pico's GP1), the answer on pio 5 (from its GP8).
.unit 0
.tick_a 5
.tick_b 2
.set_pins 2 1
.shift_in left
.push_thresh 16

    set pins, 0
    set pindirs, 1
    time now + 511          ; 4 clocks: the pin settles, edges from before the start arrive
    time + 511
    wait until t
    flush a                 ; and are dropped
    flush b
.wrap_target
    set pins, 1             ; a rising edge
    wait event b            ; its instant on the pad
    time event + 0          ; T = E_B
    wait event a            ; the answer
    time x                  ; X = E_A - E_B
    in x, 16 auto
    time now + 511
    wait until t
    set pins, 0             ; a falling edge, the same
    wait event b
    time event + 0
    wait event a
    time x
    in x, 16 auto
    time now + 511
    wait until t
.wrap
