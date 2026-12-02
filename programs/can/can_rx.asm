.program can_rx
.certify 1
; CAN 2.0A frame receiver. RX = in_base = tick_a (1), TX = set_base (0, timed output, to ACK).
; Y = half-bit duration H in 4-tick units (U = 2; default: 1 Mbit/s at 50 MHz, Y = 1600, 0 ppm;
; minimum bit >= 18 clocks, H >= 2304 ticks).
; The PAU unstuffs and checks the CRC15; on a good CRC the ACK pulse is placed on the tick grid
; in width (2H) within CAN's ACK window, tolerating >= +-0.75 % sender oscillator error.
; RX FIFO, per frame: SOF, ID, RTR, IDE, r0 (bits 14:0); DLC (bits 3:0); one data byte a word
; (bits 7:0): DLC of them, 8 for a DLC of 9 to 15, none for a remote frame (RTR). Then IRQ 0
; and an ACK if the CRC is right, IRQ 1 if not. 11-bit identifiers only: an extended frame
; (IDE) fails the CRC here and gets no ACK from this node.
.unit 2
.y 1600                     ; 1 Mbit/s at 50 MHz (H = 6400 ticks = 25 clocks, 0 ppm)
.set_pins 0 1               ; TX
.timed_out 0
.in_pins 1                  ; RX
.tick_a 1
.shift_in left
.pau code=nrz stuff=5 stuff_mode=equal
.crc width=15 poly=0x4599

    set pins, 1             ; recessive
    set pindirs, 1
    time half y             ; PAU half-bit H = Y << U
.wrap_target
loop:
    set pau_ctl, 0
    wait 1 in_base 0        ; bus recessive
    flush a
    pau crc_reset
    set pau_ctl, rx|stuff|crc   ; the SOF edge starts the bit clock
    in pins, 15             ; SOF, ID, RTR, IDE, r0
    mov x, isr
    push
    in pins, 4              ; DLC
    jmp x 2, remote         ; a remote frame (RTR): no data field
    mov x, isr
    push
    jmp !x 3, next          ; DLC 9..15 means 8 bytes
    set x, 8
    jmp next
remote:
    push
    set x, 0
    jmp next
byte:
    in pins, 8
    push
next:
    jmp x--, byte
    in pins, 15             ; CRC
    set pau_ctl, rx|stuff   ; the delimiter does not feed the CRC
    jmp !pau crc_ok, bad
    in pins, 1              ; CRC delimiter (a stuffed bit before it is still dropped)
    time now + y            ; ~5 clocks past mid-delimiter + H
    time - 1280ticks        ; back 5 clocks -> exact ACK slot start
    set pins, 0 @t          ; ACK slot: dominant for exactly 1 bit (2H ticks)
    time + y
    time + y
    set pins, 1 @t          ; ACK delimiter: back to recessive
    wait until t
    irq 0
.wrap
bad:
    irq 1
    jmp loop
