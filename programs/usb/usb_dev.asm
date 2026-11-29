.program usb_dev
; A low-speed USB device on one SM: a PC enumerates it. Pins: D- = in_base = out_base =
; set_base = tick_a (0), D+ (1), CONNECT (2): a 1.5 kohm resistor from CONNECT to D- tells the
; host a low-speed device is there once the program drives CONNECT high.
; PAU half-bit H and X = one bit time 2H, in ticks (X is kept) (default: 1.5 Mbit/s at 50 MHz, H = 4267;
; at 27 MHz pau_half = 2304, x = 4608, exact). The SM does what must happen within the 7.5 bit
; times a USB device has to answer; the host (the Pico, or the PC through it) does the rest:
;   - every packet is received with NRZI, unstuffing and the CRC16; a keep-alive or a reset (SE0
;     with no packet) is skipped; PIDs are dispatched by a jump table (OUT PC);
;   - DATA0 / DATA1 (after SETUP or OUT) with the right CRC16: ACK, 2 bit times after the EOP;
;   - IN: if the host set IRQ 0, the packet waiting in the TX FIFO is sent and IRQ 0 cleared,
;     else NAK; the device's answers end with a 2-bit-time SE0 and 1 bit time of J, then release.
; RX FIFO (one word a byte, bits 15:8): PID words PID << 8 | 0x80 for SETUP, OUT, DATA0 and
; DATA1; a data packet's payload and CRC bytes; then 0x0001 (CRC right, ACKed) or 0x0002 (not).
; TX FIFO, as usb_tx.asm: SYNC | PID << 8, payload length N, N bytes (bits 7:0); then IRQ 0.
; The device answers every address: one device on a host port.
.unit 0
.x 8534                     ; one bit time at 1.5 Mbit/s from 50 MHz
.in_pins 0                  ; D-, D+
.out_pins 0
.set_pins 0 3               ; D-, D+, CONNECT
.tick_a 0
.timed_out 0, 1
.pau code=nrzi pin2=complement stuff=6 baud=1500000
.crc width=16 poly=0x8005 init=ones xorout=1 res=0x800D
.fifo_split 16
.start boot

; PIDs by their check nibble (PID[7:4], the complement of the type), from OUT PC
    jmp skip                ; 0
    jmp skip                ; 1 STALL
    jmp token               ; 2 SETUP
    jmp skip                ; 3 PRE
    jmp data                ; 4 DATA1
    jmp skip                ; 5 NAK
    jmp in_token            ; 6 IN
    jmp skip                ; 7
    jmp skip                ; 8
    jmp skip                ; 9
    jmp skip                ; 10
    jmp skip                ; 11
    jmp data                ; 12 DATA0
    jmp skip                ; 13 ACK
    jmp token               ; 14 OUT
    jmp skip                ; 15

boot:
    set pins, 5             ; J (D- high) and CONNECT high, for when they drive
    set pindirs, 4          ; CONNECT: the pull-up on D-
.wrap_target
idle:
    set pau_ctl, 0
    mov isr, null
    wait 0 pau line_00      ; J
    flush a
    set pau_ctl, rx|stuff   ; the first K edge of SYNC starts the bit clock
    set y, 15
sync:                       ; SYNC and PID, 16 bits
    jmp pau rx_ready, sbit
    jmp pau line_00, idle   ; SE0 before a PID: a keep-alive, a reset
    jmp sync
sbit:
    in pins, 1
    jmp y--, sync
    pau crc_reset           ; ISR = PID << 8 | SYNC
    set pau_ctl, rx|stuff|crc
    mov osr, isr
    out null, 12
    out pc, 4               ; the jump table

token:                      ; SETUP, OUT: to the host, then the data packet comes
    push noblock
skip:                       ; the rest of the packet, to its EOP
    jmp pau rx_ready, skip_bit
    jmp pau line_00, idle
    jmp skip
skip_bit:
    in pins, 1
    jmp skip

in_token:
    jmp pau rx_ready, in_bit
    jmp pau line_00, in_eop
    jmp in_token
in_bit:
    in pins, 1
    jmp in_token
in_eop:
    jmp irq 0, send
    set y, 0x5A             ; NAK
    jmp handshake

data:
    push noblock            ; the PID
    set y, 7
    mov osr, null           ; no whole byte yet: no CRC verdict
bit:
    jmp pau rx_ready, take
    jmp pau line_00, eop_in
    jmp bit
take:
    jmp y--, more
    mov osr, status         ; the 8th bit: CRC == CRC_RES (STATUS bit 12) as it was decoded
    in pins, 1
    push noblock
    set y, 7
    jmp bit
more:
    in pins, 1
    jmp bit
eop_in:
    mov y, osr
    jmp y 12, good
    set y, 2
    mov isr, y
    push noblock            ; 0x0002: CRC wrong, no answer
    jmp idle
good:
    set y, 1
    mov isr, y
    push noblock            ; 0x0001
    set y, 0xD2             ; ACK
handshake:                  ; Y = PID: SYNC | PID << 8 into the OSR
    mov osr, y
    set y, 1
    mov isr, null
    in null, 7
    in y, 1
    in osr, 8
    mov osr, isr
    mov isr, null
    set pau_ctl, 0
    wait 0 pau line_00      ; the host's EOP ends (J)
    time now + x
    set pindirs, 7 @t       ; drive J from 1 bit time after the EOP
    time + x
    set pau_ctl, tx|stuff @t ; SYNC from 2 bit times after it
    out pins, 16
    jmp eop_out

send:                       ; the packet in the TX FIFO
    pull block              ; SYNC + PID
    set pau_ctl, 0
    wait 0 pau line_00
    time now + x
    set pindirs, 7 @t
    time + x
    set pau_ctl, tx|stuff @t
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
    irq clear 0

eop_out:                    ; SE0 for 2 bit times, J for 1, release
    set pins, 4             ; SE0 waits under the PAU
    set pau_ctl, 0          ; drain: SE0 starts at the exact tick the last bit ends
    wait 1 pau line_00      ; SE0 back through the input synchronizer
    time now + x
    time + x
    time - 384              ; the synchronizer and the wake: SE0 began 3 clocks before
    time - 384
    set pins, 5 @t          ; J
    time + x
    set pindirs, 4 @t       ; release D-, D+ after 1 bit time
    wait until t
.wrap
