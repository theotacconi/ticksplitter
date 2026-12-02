.program hdlc_rx
.certify 1
; HDLC frame receiver on an NRZI line (pairs with hdlc_tx). Pin: in_base = tick_a (0).
; PAU half-bit H in ticks (default: 1 Mbit/s at 50 MHz, H = 6400 ticks, 0 ppm; override
; pau_half for any rate, minimum bit >= 8 clocks, H >= 1024 ticks).
; The PAU does NRZI, removes inserted zeros and computes the FCS (CRC-16/X.25); the program
; finds 0x7E flags (six 1s sets stuff_err and arrives whole; CRC then holds 0x53C5, the residue
; 0x1D0F advanced by the flag's bits). Tolerates >= +-4 % rate error with 1/16 bit edge jitter
; (symmetric +-7 % limit on a flag's six 1s with clean edges).
; RX FIFO: the frame's bytes, FCS included, one a word (bits 15:8, bits 7:0 = 0); then an end
; word 0x7E01 (FCS wrong) or 0x7E03 (right), or 0x7E05 if seven 1s aborted it (HDLC's abort:
; drop its bytes). Flags back to back (empty frames) give nothing.
.in_pins 0
.tick_a 0
.shift_in right
.pau code=nrzi stuff=5 baud=1000000
.crc width=16 poly=0x1021 init=ones xorout=1 res=0x53C5
.x 0xFF00                   ; mask of the last 8 bits, moved to the OSR
.y 0x7E00                   ; a flag, as it lands in the ISR

    mov osr, x
    mov isr, x              ; the ISR's reset 0s are no flag's first bit
idle:                       ; no destuffing while hunting: a long idle has no stuffed bits,
    set pau_ctl, rx|crc     ; and a stuffing slot there would delete a flag's first 0
hunt:                       ; 4 clocks/bit
    in pins, 1
    mov x, isr
    and x, osr
    jmp x!=y, hunt
    set pau_ctl, rx|stuff|crc   ; the run starts at the flag's last 0
frame:
    pau crc_reset           ; CRC and stuff_err for this frame
next:
    mov isr, null
    in pins, 8
    jmp !pau stuff_err, data
    mov x, isr
    jmp x!=y, idle          ; six 1s, not a flag: abort or idle
    jmp frame               ; another flag: an empty frame
data:
    push                    ; a byte
    in pins, 8
    jmp !pau stuff_err, data
    mov x, isr
    jmp x!=y, abort
    jmp pau crc_ok, good    ; a flag: end of frame, its CRC checked and reset within 5 clocks
    pau crc_reset           ; of its last bit, before the next frame's first bit (a shared flag)
    set x, 1
    jmp end
good:
    pau crc_reset
    set x, 3
end:
    or isr, x
    push
    jmp next
abort:                      ; seven 1s after some bytes: the frame is aborted
    mov isr, y
    set x, 5
    or isr, x
    push
    jmp idle
