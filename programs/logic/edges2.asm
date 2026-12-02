.program edges2
.certify 1
; Edges of two pins in one stream, timed input A (tick_a) and B (tick_b): one word an edge, the
; interval since the edge before it in 4-tick units in bits 15:2 (312.5 ps at 50 MHz; 16383 for
; 16383 units or more: up to 256 clocks), bit 1 the channel (1: B), bit 0 the pin's new level.
; The first edge anchors the time and reads interval 0. T follows every edge less the interval's
; remainder, so the sum of the intervals stays within a unit of the time, and a long gap costs
; nothing but its own word. Edges >= 13 clocks apart on average, the longest path (each
; channel's 4-deep queue absorbs bursts).
.unit 0
.tick_a 0
.tick_b 1
.shift_in left
.shift_out left
.push_thresh 16

    wait event any
    time event + 0          ; the first edge anchors T
    set x, 0
    jmp tag
.wrap_target
next:
    wait event any          ; the earlier of A's and B's next edges
    time x                  ; X = E - T in ticks, at most 65535
    time event + 0
    set y, 3
    and y, x
    time - y                ; T = E less X's remainder in 4 ticks, carried into the next interval
tag:
    mov osr, x
    out isr, 14             ; X[15:2]
    jmp status event_b, b
    jmp status event_level, a1
    in null, 2 auto         ; A fell
    jmp next
a1:
    set y, 1
    in y, 2 auto            ; A rose
    jmp next
b:
    jmp status event_level, b1
    set y, 2
    in y, 2 auto            ; B fell
    jmp next
b1:
    set y, 3
    in y, 2 auto            ; B rose
.wrap
