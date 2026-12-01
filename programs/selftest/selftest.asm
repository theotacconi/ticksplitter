.program selftest
; The chip measures itself: its timed output places edges on a bidirectional pin, the timed input
; on the same pad reads them back. A rising edge at fraction f, 12 clocks later a falling edge at
; the same f, then the next pair at f + 1: 64 pairs from f = X (the host runs it with X = 0, 64,
; 128 and 192 to cover every fraction of both polarities). One word per edge, E - T + 256 in
; ticks (the model: 256 +- 1; silicon: plus the output's and the input's latency for that
; polarity and the placer's and the line's error at f; the FPGA, whose placers are a wire: the
; latency less f). Then it stops. The host fits each polarity (selftest.py). Pin 0 here; the
; host runs it on every bidirectional pin with nothing else driving it.
.unit 0
.tick_a 0
.timed_out 0
.set_pins 0
.shift_in left
.push_thresh 16
.y 3329                 ; 13 clocks and a tick: 12 between edges (one read back takes 8), 1 for the window

    mov osr, y          ; the step
    set y, 63           ; 64 pairs
    set pins, 0
    set pindirs, 1
    time now + 511      ; 4 clocks: the low level settles
    time + 511
    wait until t
    flush a
    time now + 511      ; T: the first pair at fraction X, 8 clocks ahead (2 when it issues)
    time + 511
    time + 511
    time + 511
    time + 4
    time + x
pair:
    set pins, 1 @t      ; a rising edge at T
    time - 256          ; E may come up to a clock early
    wait event a
    time x              ; X = E - T + 256
    in x, 16 auto
    time + osr
    time - 1            ; T + 12 clocks: the falling edge, the same fraction
    set pins, 0 @t
    time - 256
    wait event a
    time x
    in x, 16 auto
    time + osr          ; T + 12 clocks + 1 tick: the next pair
    jmp y--, pair
done:
    jmp done
