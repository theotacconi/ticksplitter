.program skew
.certify 1
; The skew between two timed inputs: for each edge on channel A, the next edge on channel B.
; Pushes one word per edge: bit 15 the level B went to, bits 14:0 (E_B - E_A + 255) in ticks,
; so B may lead A by up to 255 ticks. U = 0: a tick is 1/256 of a clock (145 ps at 27 MHz,
; 78 ps at 50 MHz). Feed both pins from one source, one of them through the path to measure (a
; cable, a device): the difference with both pins wired alike is the path's delay. Edges at
; least 10 clocks apart (the loop's 10 instructions); a pulse shorter than half a clock is not
; an edge to a timed input.
.unit 0
.tick_a 5
.tick_b 4
.shift_in left
.push_thresh 16

    time now + 511          ; 4 clocks: let edges from before the start arrive
    time + 511
    wait until t
    flush a                 ; and drop them
    flush b
.wrap_target
    wait event a            ; an edge on A: its instant in E
    time event + 0          ; T = E_A
    time - 255              ; minus the lead B may have
    wait event b            ; the same edge on B
    set y, 0
    jmp !event_level, push  ; B went low
    set y, 1                ; B went high
push:
    time x                  ; X = E_B - T, in ticks
    in y, 1
    in x, 15 auto           ; level and skew: one word
.wrap
