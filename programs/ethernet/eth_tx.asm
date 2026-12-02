.program eth_tx
.certify 2
; 10BASE-T transmitter: TD+ = out_base = set_base (0), TD- = TD+ + 1 (1), both timed outputs
; (set_count 2). Manchester via the PAU at 10 Mbit/s from 50 MHz (H = 640 ticks = 2.5 clocks =
; 50 ns, 0 ppm; override pau_half for other clock rates, e.g. 512 at 40 MHz, 768 at 60 MHz).
; Every Manchester half-bit edge and TP_IDL (250 ns = 3200 ticks at 50 MHz) is on the tick grid.
; TX FIFO: N = number of 16-bit words after the SFD, then those words (destination address to
; payload, LSB first, even byte count). The host sets IRQ 0 once a frame is loaded (253-word TX
; FIFO with FIFO_SPLIT 31: up to 504 bytes fit before start; longer frames up to 1518 bytes
; stream from an SPI host at SCLK = clk / 6 while transmitting), the program clears IRQ 0,
; sends the frame with preamble, SFD and CRC-32 FCS, drives TP_IDL, and sets IRQ 1. The next
; frame starts 9.6 us (96 bit times) or more after the FCS ends.
; While no frame is waiting the program sends a link test pulse (NLP: TD+ high, TD- low, 100 ns)
; every 15.7 ms (10BASE-T: 16 +- 8 ms): a PC's port brings its link up on them, and drops it when
; they stop (board/ethernet_link.py, at 27 MHz).
.unit 7                     ; 128 ticks = 10 ns at 50 MHz
.fifo_split 31              ; TX ring 248 words, RX ring 8
.out_pins 0                 ; TD+
.set_pins 0 2               ; TD+, TD-
.timed_out 0, 1
.y 0x5555                   ; the preamble pattern
.pau code=manchester pin2=complement baud=10000000
.crc width=32 poly=0x04C11DB7 init=ones xorout=1

    set pindirs, 3
    time now
.wrap_target
link:                       ; idle: a link pulse every 24 x 0xFFFF units (15.7 ms at 50 MHz)
    set x, 23
    mov osr, null
    xnor osr, null          ; 0xFFFF
quiet:
    time + osr
    wait 1 irq 0 until t    ; the host has loaded a frame, or 655 us of quiet
    jmp !timeout, frame
    jmp x--, quiet
    time at least now + 1536ticks
    set pins, 1 @t          ; NLP: TD+ high, TD- low
    time + 100ns
    set pins, 0 @t          ; idle
    wait until t
    jmp link
frame:
    irq clear 0
    pull block
    mov x, osr              ; N
    mov osr, y              ; preamble and SFD: 63 bits 1, 0, 1, ... then a 1
    set pau_ctl, tx
    out pins, 16
    mov osr, y
    out pins, 16
    mov osr, y
    out pins, 16
    mov osr, y
    out pins, 15
    mov osr, y
    out pins, 1
    pau crc_reset
    set pau_ctl, tx|crc
    jmp next
word:
    pull block
    out pins, 16
next:
    jmp x--, word
    pau crc_append          ; FCS (appended bits never feed the CRC)
    set pins, 1             ; TP_IDL: TD+ high, waiting under the PAU
    set pau_ctl, 0          ; drain: TP_IDL starts at the exact tick the last FCS bit ends
    wait 1 pau tx_idle      ; wakes at release clock; next clock is +20 ns
    time now + 230ns        ; TP_IDL = 250 ns (3200 ticks = 2.5 bit times at 50 MHz)
    set pins, 0 @t          ; idle
    wait until t
    irq 1                   ; frame sent; the next link pulse 15.7 ms after TP_IDL
    time + 4700ns           ; the interpacket gap: no frame for 96 bit times (9.6 us) after
    time + 4650ns           ;   the FCS, TP_IDL included, though IRQ 0 is already set
    wait until t
.wrap
