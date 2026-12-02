.program hdlc_tx
.certify 1
; HDLC frame transmitter on an NRZI line (a 0 is a transition), as AX.25 packet radio.
; Pin: out_base = set_base = 0 (timed output).
; Y = half-bit duration H in 2^U ticks (U = 2; default: 1 Mbit/s at 50 MHz, Y = 1600, H = 6400
; ticks, 0 ppm; override y and unit for any rate, minimum H >= 256 ticks).
; The PAU does NRZI, zero insertion (a 0 after five 1s, in its own bit time) and the FCS
; (CRC-16/X.25); every transmitted NRZI edge is on the tick grid with zero drift. The program
; frames with unstuffed 0x7E flags.
; TX FIFO: N (bytes in the frame), then the N bytes, one a word (bits 7:0), LSB first on the
; line. Between frames the line holds its level (all 1s: idle).
; The host cancels the frame in progress by setting IRQ 1: queued bits are dropped at once
; (TX abort), the line holds for 9 bit times (18H ticks, seven 1s or more), then IRQ 0 and the
; program stops; the host loads it again (its RESET drops the frame's bytes left in the TX FIFO).
.unit 2
.y 1600                     ; 1 Mbit/s at 50 MHz (H = 6400 ticks = 25 clocks, 0 ppm)
.out_pins 0
.set_pins 0 1
.timed_out 0
.pau code=nrzi stuff=5
.crc width=16 poly=0x1021 init=ones xorout=1 res=0x1D0F

    set pins, 1
    set pindirs, 1
    time half y             ; PAU half-bit H = Y << U
    set pau_ctl, tx
.wrap_target
    pull block              ; N
    mov isr, osr            ; save N while sending opening flag
    set x, 0x7E             ; opening flag, not stuffed
    mov osr, x
    pau crc_reset
    out pins, 8
    mov x, isr              ; restore N
    set pau_ctl, tx|stuff|crc
    jmp next
byte:
    jmp irq 1, abort
    pull block
    out pins, 8
next:
    jmp x--, byte
    pau crc_append          ; FCS after data bits, stuffed (appended bits never feed CRC)
    set x, 0x7E
    mov osr, x
    set pau_ctl, tx
    out pins, 8             ; closing flag
.wrap
abort:
    pau tx_abort            ; the line returns to the latch now: TX off
    set x, 17               ; 18 half-bits = 9 bit times without a transition
    time now
hold:
    time + y
    jmp x--, hold
    wait until t
    irq 0
stop:
    jmp stop
