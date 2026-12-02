.program usb_tx
.certify 1
; USB low-speed data packet transmitter. Pins: D- = out_base = set_base (0), D+ = D- + 1 (1),
; both timed outputs (set_count 2).
; X = half-bit duration H in ticks (U = 0; default: 1.5 Mbit/s at 50 MHz, X = 4267, 78 ppm;
; minimum bit >= 4 clocks, H >= 512 ticks). Override x for any rate.
; The PAU does NRZI, bit stuffing (a 0 after six 1s, in its own bit time) and the CRC16; every
; data, stuffed and CRC edge is placed on the tick grid with zero drift. The program frames the
; packet and drives SE0 (2 bit times) then J (1 bit time).
; TX FIFO: SYNC (bits 7:0, 0x80) | PID (bits 15:8); payload length N; then N bytes (bits 7:0).
; IRQ 0 after each packet.
.unit 0
.x 4267                     ; 1.5 Mbit/s at 50 MHz (H = 4267 ticks = 16.668 clocks, 78 ppm)
.out_pins 0                 ; D-, D+
.set_pins 0 2
.timed_out 0, 1
.pau code=nrzi pin2=complement stuff=6
.crc width=16 poly=0x8005 init=ones xorout=1 res=0x800D

    set pins, 1             ; J idle (D- high)
    set pindirs, 3
    time half x             ; PAU half-bit H = X ticks
.wrap_target
    pull block              ; SYNC + PID
    set pau_ctl, tx|stuff   ; NRZI from the J on the pins
    out pins, 16
    pull block
    out y, 16               ; payload length
    pau crc_reset
    set pau_ctl, tx|stuff|crc
    jmp next
byte:
    pull block
    out pins, 8
next:
    jmp y--, byte
    pau crc_append          ; CRC16, complemented, stuffed like data
    set pins, 0             ; SE0 waits under the PAU
    set pau_ctl, 0          ; drain: SE0 starts at the exact tick the last bit ends
    wait 1 pau tx_idle      ; wakes at the clock of release (now = release_t & ~255)
    time now + x            ; now is 1 clock after wake; subtract 1 clock for 4H from wake
    time + x
    time + x
    time + x
    time - 256
    set pins, 1 @t          ; J after 2 bit times of SE0
    time + x
    time + x
    wait until t            ; hold J for 1 bit time
    irq 0
.wrap
