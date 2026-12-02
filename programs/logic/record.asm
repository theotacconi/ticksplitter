.program record
.certify 1
; Recording of all 16 pins: first the initial pin levels, then at every change the elapsed time
; since the previous change in 2^U ticks (default: U = 8 = 1 clock, up to 65535 clocks; override
; unit for longer gaps) and the new pin levels.
; A change is seen one clock after it reaches the SM; the loop takes 5 clocks, so changes >= 5
; clocks apart are each a record of their own, closer ones share one.
; RX FIFO: initial pins, then (delta_time, pins) pairs.
.unit 8                  ; 1 clock (256 ticks) per unit
.in_pins 0

    time now + 0         ; anchor T at start
    in pins, 16 auto     ; initial pin levels
.wrap_target
    wait 1 status pins_changed
    time x, now          ; X = (now - T) >> U
    in x, 16 auto        ; elapsed time since previous change
    time + x             ; T += X << U (zero drift)
    in pins, 16 auto     ; new pin levels, last: a change the loop misses is in them
.wrap
