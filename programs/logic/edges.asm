.program edges
.certify 1
; Edge intervals of pin tick_a (channel A): first the initial pin levels (bit 0 = pin 0), then
; the interval (E - T) >> U (16 bits) between each pair of consecutive edges, starting from the
; first edge. Default U = 0 (1 tick = 78.125 ps at 50 MHz, intervals up to 256 clocks); override
; unit for longer intervals (up to 65535 * 2^U ticks). Carrying the sub-unit remainder in T
; (time + x) keeps cumulative drift under 1 unit at any U.
; Input capture for periods, pulse widths and unknown protocols. Sustained edges >= 4 clocks
; apart (channel A's 4-deep queue absorbs closer bursts).
.unit 0
.in_pins 0
.tick_a 0

    in pins, 16 auto     ; initial pin levels (bit 0: pin 0)
    wait event a         ; first edge anchors T
    time event + 0
.wrap_target
    wait event a         ; next edge
    time x               ; X = (E - T) >> U
    in x, 16 auto        ; push interval to RX FIFO
    time + x             ; T += X << U (carries sub-unit remainder: zero drift)
.wrap
