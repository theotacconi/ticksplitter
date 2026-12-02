.program onewire
.certify 1
; 1-Wire master, standard speed. DQ = set_base = in_base (pin 4, timed output 0), in the chip
; open-drain mask with a pull-up; PIN_MASK: DQ. ISR shifts right (LSB first), push_thresh 8.
; Rate: .unit 4 (16 ticks = 1.25 ns at 50 MHz), Y = base time unit (6 us; 4800 units at 50 MHz,
; 96 at 1 MHz). Reset low = 80*Y (480 us), presence sampled at +12*Y (+72 us), recovery 82*Y
; (492 us); bit slot = 12*Y (72 us): write-1 / read released at +Y (6 us), sampled at +2*Y (12 us),
; write-0 released at +11*Y (66 us). Edges are placed to a tick on a non-drifting cursor.
; TX FIFO, one command a word: bit 15 set = reset pulse; else bits 7:0 = a byte to write, LSB
; first (0xFF reads a byte); bit 14 resets the CRC8 first.
; RX FIFO, one result a command: bits 15:8 the 8 bits seen on DQ, which feed the CRC8, and bit 0
; set when the CRC8 is then 0. After a reset, bit 15 is the presence (0: a device answered).
.clock 50MHz
.unit 4                  ; 16 ticks = 1.25 ns at 50 MHz
.y 6us                   ; base time unit (6 us)
.set_pins 4 1            ; DQ
.in_pins 4
.timed_out 4
.open_drain 4
.pin_mask 4
.shift_in right
.push_thresh 8
.crc width=8 poly=0x31

    set pins, 1
    set pindirs, 1
.wrap_target
    pull block
    mov x, osr
    jmp x 15, reset
    jmp !x 14, keep
    pau crc_reset
keep:
    time at least now + y
bit:                        ; 12*Y (72 us) slot, T = t0
    out x, 1
    set pins, 0 @t          ; t0: pull low
    jmp x--, one
    time + y                ; write 0: sample at t0 + 2*Y (12 us)
    time + y
    in pins, 1 @t
    set x, 8
zlow:
    time + y
    jmp x--, zlow           ; t0 + 11*Y (66 us): release
    set pins, 1 @t
    time + y                ; t0 + 12*Y (72 us): next slot
    jmp !isr_full, bit
    jmp byte
one:
    time + y                ; write 1 / read: release at t0 + Y (6 us)
    set pins, 1 @t
    time + y                ; sample at t0 + 2*Y (12 us)
    in pins, 1 @t
    set x, 9
owait:
    time + y
    jmp x--, owait          ; t0 + 12*Y (72 us): next slot
    jmp !isr_full, bit
byte:
    pau crc_feed, 8         ; the byte, LSB first (its order on DQ)
    jmp !pau crc_ok, done
    set x, 1
    or isr, x               ; bit 0: CRC8 is 0
    jmp done
reset:
    time at least now + y
    set pins, 0 @t          ; t0: reset low
    set x, 79
rlow:
    time + y
    jmp x--, rlow           ; t0 + 80*Y (480 us): release
    set pins, 1 @t
    set x, 11
rpres:
    time + y
    jmp x--, rpres          ; t0 + 92*Y (+72 us): presence
    in pins, 1 @t
    set x, 69
rrec:
    time + y
    jmp x--, rrec           ; t0 + 162*Y (+492 us): end of recovery
done:
    push block
.wrap
