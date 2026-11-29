.program fourb5b_tx
; 4b5b encoding in software, biphase mark (BMC) line code by the PAU: the USB Power Delivery
; physical layer. Pin: out_base = set_base = 0 (timed output).
; PAU half-bit H in ticks (default: 300 kbit/s at 50 MHz, H = 21333 ticks, 15.6 ppm; override
; pau_half for any rate, minimum H >= 256 ticks). Every BMC edge is on the tick grid.
; A 32-word jump table turns nibble n into its 5-bit symbol: OUT PC jumps to entry 2n.
; TX FIFO: one nibble a word, as 2n in bits 4:0. Symbols leave LSB first.
.out_pins 0
.set_pins 0 1
.timed_out 0
.start start                ; after the table
.pau code=bmc baud=300000

    set y, 0b11110          ; 0
    jmp emit
    set y, 0b01001          ; 1
    jmp emit
    set y, 0b10100          ; 2
    jmp emit
    set y, 0b10101          ; 3
    jmp emit
    set y, 0b01010          ; 4
    jmp emit
    set y, 0b01011          ; 5
    jmp emit
    set y, 0b01110          ; 6
    jmp emit
    set y, 0b01111          ; 7
    jmp emit
    set y, 0b10010          ; 8
    jmp emit
    set y, 0b10011          ; 9
    jmp emit
    set y, 0b10110          ; A
    jmp emit
    set y, 0b10111          ; B
    jmp emit
    set y, 0b11010          ; C
    jmp emit
    set y, 0b11011          ; D
    jmp emit
    set y, 0b11100          ; E
    jmp emit
    set y, 0b11101          ; F
    jmp emit
start:
    set pins, 0
    set pindirs, 1
    set pau_ctl, tx
.wrap_target
    pull block
    out pc, 5               ; to entry 2n
emit:
    mov osr, y
    out pins, 5             ; the symbol, through the PAU
.wrap
