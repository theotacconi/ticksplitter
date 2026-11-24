.program modbus_tx
; Modbus RTU slave transmitter on an RS-485 transceiver, the peer of modbus_rx: a reply goes out
; only after the request has ended, 3.5 to 4 characters of silence, whenever the host queued it.
; The program sets its IRQ 1 and stalls on it (irq wait); modbus_rx clears it (irq clear peer)
; when a frame ends. 11-bit characters (start, 8 data bits LSB first, 2 stop bits); every TX and
; DE edge is placed exact to 0 ticks with zero drift.
; Pins: set_base = out_base TX (1, transceiver DI), set_base + 1 DE (2, driver enable, high while
; the reply is on the bus), both timed outputs.
; Rate: Y = half-bit duration in 16-tick units (U = 4; default: 9600 baud at 50 MHz, Y = 41667,
; 8 ppm; same unit/y as modbus_rx; minimum bit >= 8 clocks).
; TX FIFO, for each request in turn: N, bytes in the reply (0: no reply, a frame for another
; address), then the N bytes, one a word (bits 7:0), CRC included.
.unit 4
.y 41667                    ; 9600 baud at 50 MHz (half-bit = 666672 ticks, 8 ppm)
.set_pins 1 2               ; TX, DE
.out_pins 1
.timed_out 1, 2
.pin_mask 1, 2
.pull_thresh 8

    set pins, 1             ; TX idle high, DE low: the bus is the master's
    set pindirs, 3
.wrap_target
top:
    irq wait 1              ; until modbus_rx sees end of request (~2.86 chars of silence)
    time now                ; anchor T to silence detection
    pull block
    out x, 16               ; N bytes in reply
    jmp x--, reply          ; N - 1 more bytes after the first
    jmp top                 ; N == 0: no reply
reply:
    mov isr, x              ; save N - 1
    set x, 15               ; 16 half-bits = 8 bits -> DE high at ~3.59 chars after request
gap:
    time + y
    jmp x--, gap
    set pins, 3 @t          ; DE high, TX idle high 1 bit before the start bit
    time + y
    time + y                ; +1 bit -> start bit at ~3.68 chars (in [3.5, 4.0) chars)
    mov x, isr              ; restore N - 1
byte:
    pull block
    time at least now + 768ticks
    set pins, 2 @t          ; start bit (TX=0, DE=1)
bit:
    time + y
    time + y
    out pins, 1 @t          ; 8 data bits LSB first (DE unchanged)
    jmp !osre, bit
    time + y
    time + y
    set pins, 3 @t          ; 2 stop bits (TX=1, DE=1)
    time + y
    time + y
    time + y
    time + y                ; end of 2nd stop bit
    jmp x--, byte
    set pins, 1 @t          ; DE low exact at end of last stop bit
    wait until t
.wrap
