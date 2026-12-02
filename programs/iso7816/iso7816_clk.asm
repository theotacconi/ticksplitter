.program iso7816_clk
.certify 2
; ISO/IEC 7816-3 card clock (CLK) on pin set_base (1, timed output): square wave with half-period
; X << U ticks (default: 5 MHz from 50 MHz, U = 4 = 1.25 ns/unit, X = 100 ns = 5 clocks, 0 ppm).
; Started with iso7816_reader.asm in one CTRL write; every edge is placed on the tick grid with
; zero drift.
.clock 50MHz
.unit 4                         ; 16 ticks = 1.25 ns/unit
.x 100ns                        ; 5 MHz (half-period 100 ns = 5 clocks, 0 ppm)
.set_pins 1 1
.timed_out 1
.pin_mask 1

    set pindirs, 1
    time now + 120ns            ; 6 clocks ahead
.wrap_target
    set pins, 1 @t
    time + x
    set pins, 0 @t
    time + x
.wrap
