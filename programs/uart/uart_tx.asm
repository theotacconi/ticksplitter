.program uart_tx
.certify 1
; UART transmitter, 8N1, LSB first. Pin: set_base = out_base (TX, timed output).
; X = bit duration in 2^U ticks (default: 115200 baud at 50 MHz, U = 1, X = 55556, 8 ppm).
; Override unit (>= 1) and x for any rate (minimum bit >= 5 clocks).
; TX FIFO: one byte per word, bits 7:0. The line idles high; back-to-back bytes have exactly one
; stop bit with every edge placed on time to a tick and zero cumulative drift.
.unit 1
.x 55556                 ; 115200 baud at 50 MHz (111112 ticks = 434.03125 clocks)
.set_pins 0 1            ; TX
.out_pins 0
.timed_out 0

    set pins, 1          ; idle high
    set pindirs, 1
.wrap_target
    pull block
    set y, 24                       ; 24 << 5 = 768 units = 1536 ticks (6 clocks at U = 1)
    add y, y
    add y, y
    add y, y
    add y, y
    add y, y
    time at least now + y           ; after idle: 6 clocks ahead; back-to-back: keep T
    set pins, 0 @t                  ; start bit (>= 2 clocks ahead -> on time)
    set y, 7
bit:
    time + x
    out pins, 1 @t                  ; 8 data bits, LSB first
    jmp y--, bit
    time + x
    set pins, 1 @t                  ; stop bit
    time + x                        ; earliest start of next frame
.wrap
