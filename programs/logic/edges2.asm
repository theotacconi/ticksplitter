.program edges2
; Edges of two pins in one stream, timed input A (tick_a) and B (tick_b): one word an edge, the
; interval since the edge before it in 2^U ticks in bits 15:2 (14 bits: up to 16383 units),
; bit 1 the channel (1: B), bit 0 the pin's new level. The first edge anchors the time and
; reads interval 0. Default U = 2 (4 ticks, 312.5 ps at 50 MHz; intervals up to 256 clocks).
; Carrying the remainder in T (time + x) keeps the sum of the intervals within a unit of the
; time. Edges >= 8 clocks apart on average (each channel's 4-deep queue absorbs bursts).
.unit 2
.tick_a 0
.tick_b 1
.shift_in left
.push_thresh 16

    wait event any
    time event + 0          ; the first edge anchors T
    set x, 0
    jmp tag
.wrap_target
next:
    wait event any          ; the earlier of A's and B's next edges
    time x                  ; X = (E - T) >> U
    time + x                ; T += X << U
tag:
    in x, 14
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
