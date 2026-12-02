.program uart_duplex
.certify 1
; Full-duplex UART, 8N1, LSB first, on one SM: both directions on the PAU (NRZ), which keeps
; exact tick bit timing for each while the program serves whichever is ready.
; Pins: TX = out_base = set_base (0, timed output), RX = tick_a (1).
; Rate: PAU half-bit H ticks (default: 115200 baud at 50 MHz; override pau_half for any rate
; with H >= 640 ticks, 5 clocks a bit: an idle RX bit costs the poll 4 clocks, and below that
; the poll never reaches TX).
; TX FIFO: bytes in bits 7:0. RX FIFO: bytes in bits 15:8. A stop bit received low raises IRQ 0.
; TX frames are back to back while the program is free; receiving a byte can leave idle gaps.
.out_pins 0
.set_pins 0 1
.in_pins 1
.tick_a 1
.timed_out 0
.pau code=nrz baud=115200

    set pins, 1                     ; TX idles high
    set pindirs, 1
    set pau_ctl, tx|rx              ; RX: first falling edge anchors the bit clock
.wrap_target
poll:
    jmp pau rx_ready, rx
    jmp !pau tx_ready, poll         ; room for a frame in the TX queue
    jmp status tx_empty, poll       ; and a byte to send
    mov osr, null
    out pins, 1                     ; start bit
    pull
    out pins, 8                     ; the byte
    xnor osr, osr                   ; all 1s
    out pins, 1                     ; stop bit
    jmp poll
rx:
    in pins, 1                      ; ISR shifts right: the bit is bit 15
    mov x, isr
    jmp x 15, poll                  ; a 1: the line is idle
    mov isr, null                   ; a start bit
    in pins, 8                      ; the byte, bits 15:8
    push
    in pins, 1                      ; the stop bit
    mov x, isr
    jmp x 15, poll
    irq 0                           ; framing error
.wrap
