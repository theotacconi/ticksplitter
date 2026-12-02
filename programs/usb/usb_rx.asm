.program usb_rx
.certify 1
; USB low-speed receiver. Pins: D- = in_base = tick_a (0), D+ = in_base + 1 (1).
; PAU half-bit H in ticks (default: 1.5 Mbit/s at 50 MHz, H = 4267 ticks, 78 ppm; minimum bit
; >= 8 clocks, H >= 1024 ticks). Override pau_half for any rate.
; Tolerates >= +-2 % rate error (USB low speed allows 1.5 %) with edges jittered up to 1/16 bit.
; Every byte of a packet goes to the RX FIFO (bits 15:8) as it arrives: SYNC, PID, payload, CRC.
; At the end of packet (SE0) IRQ 0 if the CRC16 of the payload is right, IRQ 1 if not (also for
; packets without a CRC16: tokens, handshakes). SE1 (both lines high, an illegal state) raises
; IRQ 2 and drops the packet up to its EOP.
.in_pins 0                  ; D-, D+
.tick_a 0
.pau code=nrzi stuff=6 baud=1500000
.crc width=16 poly=0x8005 init=ones xorout=1 res=0x800D
.push_thresh 8

.wrap_target
start:
    set pau_ctl, 0
    wait 0 pau line_00      ; idle J
    flush a                 ; drop the SE0 -> J edge so channel A never overruns
    set pau_ctl, rx|stuff   ; the first K edge of SYNC starts the bit clock
    in pins, 8 auto         ; SYNC
    in pins, 8 auto         ; PID
    pau crc_reset
    set pau_ctl, rx|stuff|crc
    set x, 7
    mov y, null             ; no whole byte yet: no CRC verdict
bit:
    jmp pau rx_ready, take
    jmp pau line_11, illegal
    jmp !pau line_00, bit   ; until SE0
    jmp y 12, good          ; the CRC verdict at the last whole byte: SE0 decodes a bit or two
    irq 1
.wrap
illegal:
    irq 2
    wait 1 pau line_00      ; the rest of the packet, to its EOP
    jmp start
good:
    irq 0
    jmp start
take:
    jmp x--, more           ; bits 1..7 of a byte
    mov y, status           ; the 8th: CRC == CRC_RES (STATUS bit 12), fed as the bit was decoded
    in pins, 1
    push                    ; a byte
    set x, 7
    jmp bit
more:
    in pins, 1
    jmp bit
