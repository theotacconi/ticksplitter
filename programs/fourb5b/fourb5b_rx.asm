.program fourb5b_rx
.certify 1
; Biphase mark (BMC) decoded by the PAU, 4b5b symbols framed in software: the USB Power Delivery
; receive path. Pin: in_base = tick_a (0).
; PAU half-bit H in ticks (default: 300 kbit/s at 50 MHz, H = 21333 ticks, 15.6 ppm; override
; pau_half for any rate, minimum H >= 1280 ticks). Tolerates a transmitter +-10 % fast or slow
; (USB PD's 270 to 330 kbit/s) with edges wandering up to 1/16 of a half-bit.
; A frame is a preamble of alternating bits ending in 1, then 5-bit symbols LSB first: the first
; two 0s in a row after 14 alternating bits start the first symbol (Sync-1, 11000: sent 0, 0, 0,
; 1, 1). Not two 0s alone: a line that idled high and is taken low before the preamble starts
; gives them too.
; RX FIFO: one symbol a word, in bits 15:11 (the host decodes the K-codes and 4b5b), until the
; line is idle for 2 bit times. A frame the RX FIFO could not take (PAU overrun) raises IRQ 0.
.in_pins 0
.tick_a 0
.pau code=bmc baud=300000
.push_thresh 5
.y 0x2AAA                   ; 0, 0 after 1, 0, 1, 0 ...: the newest bit is bit 15

    jmp start
overrun:
    irq 0
.wrap_target
start:
    set pau_ctl, 0
    flush a
    set pau_ctl, rx         ; armed: the first edge is a bit boundary
    xnor isr, isr           ; ISR all 1s: no 0s seen yet
hunt:
    in pins, 1              ; ISR shifts right: the newest bit is bit 15
    mov x, isr
    jmp x!=y, hunt
    out isr, 2              ; two 0s: ISR = 2 bits, the symbol's first two
sym:
    jmp pau rx_ready, take
    jmp !pau rx_idle, sym
    mov x, status           ; the frame is over: PAU status 7, overrun, is bit 15
    jmp x 15, overrun
.wrap
take:
    in pins, 1 auto         ; a symbol every 5 bits
    jmp sym
