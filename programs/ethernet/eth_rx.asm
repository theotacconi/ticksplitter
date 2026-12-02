.program eth_rx
.certify 1
; 10BASE-T receiver: RD+ = in_base = tick_a (0) (through a line receiver). Manchester via the
; PAU at 10 Mbit/s from 50 MHz (H = 640 ticks = 2.5 clocks = 50 ns, 0 ppm; override pau_half
; for other rates, minimum H >= 640 ticks). Finds the SFD (two 1s in a row after the preamble's
; 1, 0, ...), decodes and checks the FCS (CRC-32 residue), ending on 2 bit times idle.
; Tolerates >= +-100 ppm rate error and +-0.45 clock (9 ns) edge jitter.
; RX FIFO, per frame: data words of 15 bits in [15:1], bit 0 = 0 (shift right: oldest bit in
; bit 1); an end word with bit 0 = 1 (remaining bits, a 1 above them, zeros above it); then
; the verdict (1 = FCS right, 0 = wrong). FIFO_SPLIT 1: 253-word RX FIFO holds up to 1518-byte
; frames while an SPI host drains at SCLK = clk / 6 (812 words at 75 clocks/word vs 98 clocks).
.in_pins 0                  ; RD+
.tick_a 0
.shift_in right
.push_thresh 15
.fifo_split 1               ; TX ring 8 words, RX ring 248
.pau code=manchester baud=10000000
.crc width=32 poly=0x04C11DB7 init=ones res=0xC704DD7B

frame:
    set pau_ctl, 0
    flush a
    set pau_ctl, rx|crc     ; armed for the first edge
    mov isr, null
    jmp hunt_in
second:
    pau crc_reset           ; clear CRC right after the 2nd bit arrives, before data bit 0
    in pins, 1
    mov x, isr
    jmp x--, sfd
hunt_in:                    ; SFD hunt (ISR guaranteed 0 on entry): 4 clocks/0, 9 clocks/(1,0)
    in pins, 1
    mov x, isr
    jmp x--, one
    jmp hunt_in
one:
    mov isr, null
next:                       ; a 1 alone, then the line idle (a glitch): hunt again
    jmp pau rx_ready, second
    jmp !pau rx_idle, next
    jmp hunt_in
sfd:
    mov isr, null
    mov y, null             ; bits since the CRC was last right, - 1
take:
    in pins, 1 auto
    jmp !pau crc_ok, older
    set y, 2
older:
    jmp y--, bit
bit:
    jmp pau rx_ready, take
    jmp !pau rx_idle, bit
    set x, 1                ; the end: a 1 above the bits left
    in x, 1
fill:
    jmp status isr_full, done
    in null, 1
    jmp fill
done:
    or isr, x               ; bit 0: the end word
    push
    set x, 0
    jmp y--, last           ; right when the CRC was right after the last bit taken
    jmp right               ; or the one before (a bit from TP_IDL)
last:
    jmp y--, wrong
right:
    set x, 1
wrong:
    mov isr, x
    push
    jmp frame
