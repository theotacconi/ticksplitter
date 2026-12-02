.program spi_pau_target
.certify 1
; SPI target (peripheral) through the PAU on SCK, its external bit clock: mode 0 (CPOL and CPHA
; in PAU_MODE give the others), MSB first, 8-bit words. The PAU samples MOSI on channel A at
; channel B's sampling edges and shifts MISO; the program only moves bytes.
; Pins: MOSI = 0 (in_base, tick_a), SCK = 1 (tick_b), CS_N = 2, MISO = 3 (out_base, set_base),
;   driven while CS_N is low.
; TX FIFO: answers, byte in bits 15:8; 0xFF when empty. As in a hardware target's shift register,
;   a byte's answer is taken when the byte before it ends and waits there, its MSB on MISO, if the
;   transfer ends first; deselected, the PAU is off, so SCK clocking another target on the bus
;   leaves it alone. RX FIFO: received bytes in bits 7:0. A byte cut by CS_N rising is dropped,
;   its answer used up.
; Mode 0 through the PAU puts each MISO bit out right after the sampling edge of the bit before it
; (2 clocks after channel B delivers the edge, ~4 clocks after SCK rises). SPI hardware sampling
; on the edge reads it; for a software master that reads after raising SCK, use spi_target.asm.
.in_pins 0
.out_pins 3
.set_pins 3 1
.pin_mask 3
.tick_a 0                   ; MOSI
.tick_b 1                   ; SCK (external bit clock)
.pau code=nrz ext
.shift_in left
.shift_out left

    xnor x, x               ; 0xFFFF: no answer queued (and the answer when the FIFO is empty)
    set y, 7                ; X = 7: an answer queued, no bit of its byte yet
cut:
    pau tx_abort            ; a cut answer: dropped
    set pau_ctl, 0
    mov isr, null           ; a cut byte: dropped
    xnor x, x
idle:
    set pindirs, 0          ; MISO released
deselected:
    flush a, b              ; drop the edges of SCK and MOSI while CS_N is high (they may be
    jmp gpio 2, deselected  ;   another target's), so none piles up
    set pindirs, 1
    set pau_ctl, tx|rx      ; clears the RX queue when turning on
    jmp x!=y, byte          ; none waited: take one
    jmp send                ; the one that waited, back in the OSR
byte:
    pull noblock            ; the answer, or X
send:
    mov isr, osr            ; a copy, while no bit of its byte is in (the bits shift it out)
    out pins, 8             ; queued: its MSB on MISO at once (CPHA 0)
    set x, 7
bit:
    jmp gpio 2, held        ; CS_N high
    jmp !pau rx_ready, bit
    in pins, 1              ; a bit the PAU sampled as SCK rose
    jmp x--, bit
    push noblock            ; X is 0xFFFF again
    jmp byte
held:
    jmp x!=y, cut           ; inside a byte
    pau tx_abort            ; before it: the PAU stops (SCK may clock another target) and its
    set pau_ctl, 0          ;   answer waits in the OSR, from the copy
    mov osr, isr
    mov isr, null
    jmp idle
