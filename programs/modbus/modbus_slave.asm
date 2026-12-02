.program modbus_slave
; Modbus RTU slave on one SM, behind an RS-485 transceiver: it receives a request, checks its
; CRC on the chip, and sends the reply the host queued for it 3.5 to 4 characters after the
; request's last character, with DE around the reply. Modbus is half-duplex, so one program does
; both: the receiver's edges and the transmitter's edges are instants on the same timeline.
; 11-bit characters (start, 8 data bits LSB first, 2 stop bits: RTU without parity); a request
; ends after 2.86 characters of silence; characters inside it up to 1.5 characters apart; a master
; up to 2 % fast or slow. Every TX and DE edge is placed exact to the tick with zero drift.
; Pins: in_base = tick_a (0, transceiver RO), set_base = out_base (1, DI), set_base + 1 (2, DE),
; both timed outputs. Echoes of the reply on RO are dropped.
; Rate: Y = half-bit duration in 16-tick units (U = 4; default: 9600 baud at 50 MHz, Y = 41667,
; 8 ppm). Override unit and y for any rate (minimum bit >= 16 clocks).
; RX FIFO: each request byte in bits 15:8, then 0x0001 after a good CRC, 0x0003 after a bad one.
; A low stop bit raises IRQ 0.
; TX FIFO, for each request in turn: N, bytes in the reply (0: no reply, a request for another
; address), then the N bytes, one a word (bits 7:0), CRC included. The host may queue a reply
; long before its request: it waits in the FIFO until the request has ended.
.unit 4
.y 41667                    ; 9600 baud at 50 MHz (half-bit = 666672 ticks, 8 ppm)
.in_pins 0                  ; RO
.tick_a 0
.set_pins 1 2               ; DI, DE
.out_pins 1
.timed_out 1, 2
.pin_mask 1, 2
.pull_thresh 8
.crc width=16 poly=0x8005 init=ones     ; bits LSB first: CRC-16/MODBUS, 0 after a good CRC

    set pins, 1             ; DI idle high, DE low: the bus is the master's
    set pindirs, 3
    time now                ; the line is idle at the start: drop what came before
    time + 1024ticks
    wait until t
    flush a
.wrap_target
    pau crc_reset
first:
    wait event a            ; a request's first start bit
    jmp !event_level, got_start
    jmp first
got_start:
    time event + y          ; the middle of the start bit
    time + 256ticks         ; +1 clock so wait until t; in pins samples >= s(T) + 512
    mov isr, null
    set x, 7                ; 8 data bits
bit:
    time + y
    time + y                ; the middle of the next data bit
    wait until t
    in pins, 1
    flush a                 ; data edges: we only sample
    jmp x--, bit
    pau crc_feed 8
    push                    ; the byte, bits 15:8
    time + y
    time + y                ; the middle of the first stop bit
    wait until t
    in pins, 1
    time - 256ticks
    mov x, isr
    mov isr, null
    jmp x--, next           ; stop bit high: good
    irq 0                   ; framing error: wait for the line to go back high
high:
    wait event a
    jmp !event_level, high
    time now
next:
    set x, 32               ; 2.86 characters of silence end the request
wait_start:
    time + y
    time + y                ; one bit more of silence
ev_loop:
    wait event a until t    ; the next edge, or a bit of silence
    jmp timeout, sil_step
    jmp !event_level, got_start     ; a start bit: the next character
    jmp ev_loop             ; a rising edge: keep the deadline
sil_step:
    jmp x--, wait_start
    set x, 1                ; the request has ended: its CRC verdict
    jmp pau crc_ok, mark
    set x, 3
mark:
    mov isr, x
    push
    time now                ; the reply counts from here
    pull block
    out x, 16               ; N bytes in the reply
    jmp x--, reply
    jmp listen              ; N == 0: not ours
reply:
    mov isr, x              ; N - 1
    set x, 15               ; 8 bits: DE high at ~3.59 characters
gap:
    time + y
    jmp x--, gap
    set pins, 3 @t          ; DE high, DI idle, a bit before the start bit
    time + y
    time + y                ; the start bit at ~3.68 characters
    mov x, isr
byte:
    pull block
    time at least now + 1536ticks
    set pins, 2 @t          ; start bit (DI = 0, DE = 1)
tx_bit:
    time + y
    time + y
    out pins, 1 @t          ; 8 data bits, LSB first
    flush a                 ; the echoes on RO: channel A never overruns
    jmp !osre, tx_bit
    time + y
    time + y
    set pins, 3 @t          ; 2 stop bits
    time + y
    time + y
    time + y
    time + y
    jmp x--, byte
    set pins, 1 @t          ; DE low at the end of the last stop bit
    wait until t
listen:
    time + 1024ticks        ; past the echo's last edge (edges arrive <= 2.5 clocks late)
    wait until t
    flush a
.wrap
