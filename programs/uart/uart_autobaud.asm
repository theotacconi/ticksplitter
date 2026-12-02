.program uart_autobaud
.certify 1
; UART receiver, 8N1, that learns the baud rate from the first character, 0x55 ('U', as LIN's
; sync byte): from its start bit's falling edge to its fifth falling edge are 8 bit times,
; measured on timed input channel A in 16-tick units (U = 4); their sixteenth, rounded, is set
; as the PAU half-bit H (time half). Then every byte through the PAU (NRZ), framed in software.
; Pin: in_base = tick_a (0, RX). Rates: bit time 10 clocks to under 512 (97.7 kbaud..5 Mbaud at
; 50 MHz): 8 bit times must fit the 16 bits of X in 16-tick units.
; RX FIFO: first the 8 bit times in 16-tick units (E - T >> 4), then each byte in bits 15:8.
; A stop bit received low raises IRQ 0.
.unit 4                  ; 16 ticks (1.25 ns at 50 MHz) per unit
.in_pins 0
.tick_a 0
.pau code=nrz

    wait 1 in_base 0                ; an idle line
    flush a
s0:
    wait event a                    ; 0x55: start bit falling edge
    jmp event_level, s0
    time event + 0                  ; T = start bit instant
    set y, 3
fall:
    wait event a                    ; falling edges 2..5: bits 1, 3, 5, 7
    jmp event_level, fall
    jmp y--, fall
    time x                          ; X = (E - T) >> 4 (8 bit times in 16-tick units)
    set y, 8
    add y, x                        ; rounded: + 8 before / 16
    mov osr, y
    out null, 4                     ; OSR = half-bit in 16-tick units
    time half osr                   ; H = OSR << 4 ticks
    set pau_ctl, rx                 ; armed before bit 7 -> stop bit rising edge
    mov isr, x
    push
.wrap_target
bit:
    in pins, 1                      ; ISR shifts right: the bit is bit 15
    mov x, isr
    jmp x 15, bit                   ; a 1: stop bit or idle
    mov isr, null                   ; a start bit
    in pins, 8                      ; the byte, bits 15:8
    push
    in pins, 1                      ; the stop bit
    mov x, isr
    jmp x 15, bit
    irq 0                           ; framing error
.wrap
