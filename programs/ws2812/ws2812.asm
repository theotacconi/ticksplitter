.program ws2812
.certify 1
; WS2812B LED chain (NeoPixel): 800 kHz (1250 ns/bit). Pin: set_base = out_base (DIN, timed out).
; X = T0H (400 ns), Y = T1L (450 ns), in 2^U ticks (default: U = 2, 312.5 ps at 50 MHz).
; A 0 is high X (400 ns) then low X + Y (850 ns); a 1 is high 2X (800 ns) then low Y (450 ns),
; exact to a tick with zero drift. Override x / y (and unit if needed) for another system clock.
; TX FIFO: colours as a bit stream, G R B per LED, MSB first, 16 bits/word (pad the last word).
; When the FIFO runs empty the line stays low: after 50 us the LEDs latch.
.unit 2
.x 400ns
.y 450ns
.set_pins 0 1            ; DIN
.out_pins 0
.timed_out 0
.shift_out left

    set pins, 0
    set pindirs, 1
.wrap_target
    pull ifempty block              ; wait low when FIFO empty (50 us latches)
    time at least now + 1536ticks   ; after idle/latch: 6 clocks ahead; back-to-back: keep T
    set pins, 1 @t                  ; rising edge at T
    time + x                        ; T + 400 ns
    out pins, 1 @t                  ; 0 falls here (T0H = X); 1 stays high
    time + x                        ; T + 800 ns
    set pins, 0 @t                  ; 1 falls here (T1H = 2X); 0 stays low
    time + y                        ; next bit at T + 2X + Y = 1250 ns
.wrap
