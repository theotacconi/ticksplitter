.program can_tx
.certify 1
; CAN 2.0A frame transmitter. TX = out_base = set_base (0, timed output),
; RX = in_base = tick_a (1).
; Y = half-bit duration H in 2^U ticks (default: 1 Mbit/s at 50 MHz, U = 2, Y = 1600, 0 ppm).
; Override unit and y for any rate (minimum bit >= 8 clocks, H >= 1024 ticks).
; The PAU stuffs (after 5 equal bits), computes the CRC15 and monitors every bit up to the CRC
; delimiter: on a lost arbitration or bit error it goes quiet at once. Every transmitted bit edge
; is placed on the tick grid with zero drift. The host starts a frame on an idle bus.
; TX FIFO: N = bits from SOF to the end of the data field, then those bits MSB first, 16 a word.
; Result: IRQ 0 sent and acknowledged, IRQ 1 no ACK, IRQ 2 arbitration lost or bit error.
.unit 2
.y 1600                     ; 1 Mbit/s at 50 MHz (H = 6400 ticks = 25 clocks, 0 ppm)
.out_pins 0                 ; TX
.set_pins 0 1
.timed_out 0
.in_pins 1                  ; RX
.tick_a 1
.shift_out left
.shift_in left
.pau code=nrz stuff=5 stuff_mode=equal
.crc width=15 poly=0x4599

    set pins, 1             ; recessive
    set pindirs, 1
    time half y             ; PAU half-bit H = Y << U
.wrap_target
loop:
    pull block
    out x, 16               ; N (OSR empty: autopull takes the bits)
    pau crc_reset
    flush a
    set pau_ctl, tx|stuff|crc|monitor
    jmp next
bit:
    out pins, 1 auto        ; SOF .. data
next:
    jmp x--, bit
    pau crc_append          ; CRC15, stuffed and monitored
    set pau_ctl, tx|monitor
    mov osr, null
    not osr
    out pins, 1             ; CRC delimiter (recessive), not stuffed
    wait 1 pau tx_idle      ; end of CRC delimiter (or at once after a bit error)
    set pau_ctl, 0          ; release TX back to recessive latch (now idle)
    time now + y            ; middle of the ACK slot on RX (TX + 1 clock transceiver delay)
    jmp pau bit_err, lost
    mov isr, null
    time + 256ticks         ; +1 clock so wait until t; in pins samples >= s(T) + 512
    wait until t
    in pins, 1              ; sample RX at mid-ACK
    time - 256ticks
    jmp pau bit_err, lost
    mov x, isr
    jmp !x, acked           ; dominant (0): acknowledged
    irq 1                   ; recessive (1): no ACK
    jmp loop
acked:
    set x, 22               ; 23 half-bits = 11.5 bits: rest of ACK, ACK delim, 7 EOF, 3 IFS
eof:
    time + y
    jmp x--, eof
    wait until t
    irq 0
.wrap
lost:
    irq 2
    jmp loop
