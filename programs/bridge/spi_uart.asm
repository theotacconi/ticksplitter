.program spi_uart
; SPI in, UART out, on one SM: the program follows SCK as an SPI target while the PAU sends the
; previous byte as a UART frame with its own bit clock. Two protocols at once with one SM.
; SPI target: mode 0, MSB first, 8-bit words; SCK = pin 0, MOSI = pin 1 (in_base), CS_N = pin 2.
;   Write only (MISO, pin 3, never driven). A word cut by CS_N is dropped.
; UART TX: 8N1, NRZ on the PAU, pin 4 (timed output).
; Each byte also goes to the RX FIFO, in bits 7:0.
; Rates: SCK up to clk / 12 (the program polls it); the UART rate is the PAU's (pau_half).
; Limit: the PAU queues one frame. A word that ends before the previous frame has left waits
;   for it in OUT PINS, and SCK edges meanwhile are missed: the master must leave a frame time
;   (10 bits) between words, or the UART must be faster than the SPI words.
.in_pins 1
.out_pins 4
.set_pins 4 1
.pin_mask 4
.timed_out 4
.shift_in left
.shift_out right
.push_thresh 8
.pau code=nrz baud=115200

    set pins, 1             ; TX idles high
    set pindirs, 1
    set pau_ctl, tx
idle:
    mov isr, null           ; a word cut by CS_N: dropped
    wait 0 gpio 2           ; selected
bitw:
    jmp gpio 2, idle        ; CS_N high: end of the transfer
    jmp !gpio 0, bitw       ; wait for SCK high
    in pins, 1              ; MOSI as SCK rises
    wait 0 gpio 0           ; SCK falls
    jmp !status isr_full, bitw
    mov x, isr
    push noblock            ; to the host
    mov osr, null
    out pins, 1             ; start bit, to the PAU
    mov osr, x
    out pins, 8             ; the byte, LSB first
    xnor osr, osr
    out pins, 1             ; stop bit
    mov isr, null
    jmp bitw
