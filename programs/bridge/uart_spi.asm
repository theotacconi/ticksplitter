.program uart_spi
; UART in, SPI out, on one SM: the PAU receives UART frames with its own bit clock while the
; program sends each finished byte as an SPI master. Two protocols at once with one SM.
; UART RX: 8N1, NRZ on the PAU, pin 3 (tick_a, in_base). A stop bit received low raises IRQ 0
;   and the byte is dropped.
; SPI master: mode 0, MSB first, 8 bits, CS_N low per byte; SCK = pin 0 and MOSI = pin 1 (timed
;   outputs: every edge on the tick grid), CS_N = pin 2. Write only.
; Each byte also goes to the RX FIFO, in bits 15:8.
; Rates: Y is SCK's half period in ticks (default 1600: 4 MHz at 50 MHz; at least 1280, 5 MHz).
;   The UART may run up to 3 % off and as fast as the SPI byte (19 half periods) plus 4 clocks
;   fits in a frame: 5.88 Mbaud with SCK at 5 MHz, 2.94 Mbaud at 2.5 MHz.
.set_pins 0 3               ; bit 0 = SCK, bit 1 = MOSI, bit 2 = CS_N
.in_pins 3
.tick_a 3
.pin_mask 0, 1, 2
.timed_out 0, 1
.shift_out left
.pull_thresh 8
.unit 0
.y 1600
.pau code=nrz baud=115200

    set pins, 0b100         ; CS_N high, SCK low
    set pindirs, 0b111
    set pau_ctl, rx
.wrap_target
poll:
    in pins, 1              ; the next received bit (waits for one); lands at ISR[15]
    mov x, isr
    jmp x 15, poll          ; a 1: the line is idle
    mov isr, null           ; a start bit
    in pins, 8              ; the byte, LSB first in: MSB at ISR[15]
    mov osr, isr            ; for SPI, MSB first from bit 15
    push noblock            ; and to the host
    in pins, 1              ; the stop bit
    mov x, isr
    jmp x 15, spi
    irq 0                   ; framing error: drop the byte
    jmp poll
spi:
    time at least now + y
bit:
    out x, 1
    jmp x 0, one
    set pins, 0b000 @t      ; CS_N low, MOSI 0, SCK low
    time + y
    set pins, 0b001 @t      ; SCK rises: the target samples MOSI
    jmp next
one:
    set pins, 0b010 @t
    time + y
    set pins, 0b011 @t
next:
    time + y
    jmp !osre, bit
    set pins, 0b000 @t      ; SCK low after the last bit
    time + y
    set pins, 0b100 @t      ; CS_N high
.wrap
