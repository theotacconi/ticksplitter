.program mfm_controller
.certify 1
; Floppy-style disk controller in MFM (Miller code), MSB first.
; Pins: WR = out_base = set_base (0, timed output), RD = in_base = tick_a (1).
; Rate: PAU half-cell H = pau_half ticks (default: 500 kbit/s HD floppy at 50 MHz, H = 1 us =
; 12800 ticks, 0 ppm; override pau_half for any rate up to 5 Mbit/s, H >= 1280 ticks).
; Promises: written MFM transitions on the tick grid with zero drift; reads disks up to +-3 % fast
; or slow with +-1/8 half-cell peak shift jitter (margin H / 2), software sync hunt for 0x00A1 and
; hardware CRC-16/CCITT.
; TX FIFO: command word (n - 1 in bits 14:0, bit 15 = 1 to write), followed on writes by n words
; (data byte in bits 15:8 each).
; RX FIFO: on reads, n data bytes + 2 CRC bytes (bits 7:0), then STATUS (bit 12: CRC == 0).
.clock 50MHz
.out_pins 0                     ; write data (timed output)
.set_pins 0 1
.timed_out 0
.pin_mask 0
.in_pins 1                      ; read data (channel A)
.tick_a 1
.pau code=mfm baud=500000       ; 500 kbit/s HD floppy (H = 1 us = 12800 ticks, 0 ppm)
.crc width=16 poly=0x1021 init=ones
.shift_out left
.shift_in left

command:
    pull block                  ; command stays in OSR
    mov x, osr
    jmp x 15, writer
    set y, 0xA1                 ; 0x00A1: 8 zeros, then address mark 0xA1
    mov isr, null
    flush a
    set pau_ctl, rx|crc
hunt:                           ; sync hunt: last 16 decoded bits in ISR
    in pins, 1
    pau crc_reset               ; CRC starts after address mark
    mov x, isr
    jmp x!=y, hunt
    mov isr, null
    mov x, osr
    set y, 2                    ; n + 2 bytes with CRC
    add x, y
read:
    in pins, 8
    push block
    jmp x--, read
    mov isr, status             ; CRC == CRC_RES = 0: STATUS bit 12
    push block
    set pau_ctl, 0
    jmp command
writer:
    mov osr, x
    out null, 1
    out x, 15                   ; n - 1
    set pins, 0
    set pindirs, 1
    set pau_ctl, tx
    set y, 3                    ; 4 bytes of 0x00 preamble
zeros:
    mov osr, null
    out pins, 8
    jmp y--, zeros
    set y, 0xA1                 ; address mark 0xA1
    mov osr, y
    out null, 8
    out pins, 8
    pau crc_reset
    set pau_ctl, tx|crc
data:
    pull block
    out pins, 8
    jmp x--, data
    set pau_ctl, tx
    pau crc_append
    mov osr, null
    out pins, 8                 ; gap byte
    set pau_ctl, 0              ; drain
    wait 1 pau tx_idle
    jmp command
