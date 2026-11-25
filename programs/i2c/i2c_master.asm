.program i2c_master
; I2C controller. SCL = pin 2 (set_base, tick_a, timed_out 0), SDA = pin 3 (in_base, timed_out 1;
; set_count 2 so bit 0 = SCL, bit 1 = SDA). Both pins in the chip open-drain mask with pull-ups:
; a 1 releases the line, a 0 pulls it low. PIN_MASK: SCL and SDA.
; Rate: .unit 1 (2 ticks = 156.25 ps at 50 MHz), Y = P / 9 (1/9 of the SCL period; default 711
; units = 1 MHz FM+ at 50 MHz; 1778 for 400 kHz FM; 7111 for 100 kHz SM).
; Timing (all multiples of Y, meeting UM10204 Table 10 at SM, FM and FM+):
;   tLOW = 5*Y (55.6% P), tHIGH = 4*Y (44.4% P), tHD;DAT = 2*Y, tSU;DAT = 3*Y,
;   tHD;STA = 4*Y, tSU;STA = 5*Y, tSU;STO = 4*Y, tBUF = 5*Y. Minimum P = 36 clocks.
; Host command, one per byte (TX FIFO, MSB first):
;   [15] START (or repeated START) first, [14] READ, [13:6] byte to write (ignored on reads),
;   [5] NACK: a read answers NACK instead of ACK, [4] STOP after the byte.
; Result, one per byte (RX FIFO, bits 8:0): the 8 bits seen on SDA, then the ACK bit (0 = ACK).
; Clock stretching: releasing SCL waits for its rising edge on channel A, then times tHIGH from E.
; Arbitration: a 1 written but read back as 0 releases both lines, raises IRQ 0 and waits until
; the host clears it.
.clock 50MHz
.unit 1                  ; 2 ticks = 156.25 ps at 50 MHz
.y 111.111ns             ; P / 9 for 1 MHz FM+ (711 units; P = 9*Y)
.set_pins 2 2            ; bit 0 = SCL (pin 2), bit 1 = SDA (pin 3)
.in_pins 3               ; in_base 0 = SDA (pin 3), in_base 15 = SCL (pin 2)
.tick_a 2                ; SCL rising edges (clock stretching)
.timed_out 2, 3
.open_drain 2, 3
.pin_mask 2, 3
.shift_in left
.shift_out left
.push_thresh 8

    set pins, 3                 ; release SCL and SDA in the latch first,
    set pindirs, 3              ; then enable them (open drain: 1 floats, 0 pulls low)
idle:                           ; bus free: SCL=1, SDA=1, ev_a empty
    pull block
    out x, 1                    ; START?
    jmp x--, start_idle
    jmp byte
start_idle:
    flush a                     ; discard any power-up / idle SCL edge
    time at least now + y       ; respect tBUF after STOP, or lead time after idle
start_fall:
    set pins, 1 @t              ; START: SDA falls while SCL is high
    time + y
    time + y
    time + y
    time + y                    ; tHD;STA (4*Y)
    set pins, 0 @t              ; pull SCL low (SDA stays low)
    jmp byte

rstart:
    time + y
    time + y                    ; tHD;DAT (2*Y)
    set pins, 2 @t              ; release SDA while SCL is low
    time + y
    time + y
    time + y                    ; tLOW (5*Y)
    set pins, 3 @t              ; release SCL
    time - y                    ; drop events at or before T_rel - Y (prior rise glitches, T_fall)
r_rsta:
    wait event a after t
    jmp !event_level, r_rsta    ; wait for SCL really high (stretching)
    time event + y
    time + y
    time + y
    time + y
    time + y                    ; tSU;STA (5*Y)
    jmp start_fall

do_stop:
    time + y
    time + y                    ; tHD;DAT (2*Y)
    set pins, 0 @t              ; SDA low while SCL is low
    time + y
    time + y
    time + y                    ; tLOW (5*Y)
    set pins, 1 @t              ; release SCL (SDA=0)
    time - y
r_sto:
    wait event a after t
    jmp !event_level, r_sto
    time event + y
    time + y
    time + y
    time + y                    ; tSU;STO (4*Y)
    set pins, 3 @t              ; STOP: SDA rises while SCL is high
    time + y
    time + y
    time + y
    time + y
    time + y                    ; tBUF (5*Y)
    jmp idle

busy:                           ; after a byte without STOP: SCL=0, T = t_fall
    pull block
    time at least now + y       ; keep T when back-to-back; lead time after host pause
    flush a                     ; drop any events from a >167 ms host pause
    out x, 1                    ; repeated START?
    jmp x--, rstart
byte:                           ; SCL=0, T = t_fall
    out x, 1                    ; READ?
    jmp x--, rbyte
wbit:                           ; WRITE: 8 data bits
    out x, 1
    jmp x--, w1
    time + y
    time + y                    ; 0: pull SDA low at t_fall + 2*Y
    set pins, 0 @t
    time + y
    time + y
    time + y                    ; tLOW (5*Y)
    set pins, 1 @t              ; release SCL (SDA=0)
    time - y
r_w0:
    wait event a after t
    jmp !event_level, r_w0
    in pins, 1
    time event + y
    time + y
    time + y
    time + y                    ; tHIGH (4*Y)
    set pins, 0 @t              ; pull SCL low (SDA=0)
    jmp !isr_full, wbit
    jmp wack
w1:
    time + y
    time + y                    ; 1: release SDA at t_fall + 2*Y
    set pins, 2 @t
    time + y
    time + y
    time + y                    ; tLOW (5*Y)
    set pins, 3 @t              ; release SCL (SDA=1)
    time - y
r_w1:
    wait event a after t
    jmp !event_level, r_w1
    in pins, 1
    jmp !in_base 0, lost        ; released but low: arbitration lost
    time event + y
    time + y
    time + y
    time + y                    ; tHIGH (4*Y)
    set pins, 2 @t              ; pull SCL low (SDA=1)
    jmp !isr_full, wbit
wack:
    out null, 1                 ; discard NACK bit (unused on writes)
    time + y
    time + y                    ; tHD;DAT (2*Y)
wack_go:                        ; also used for read NACK (SDA released)
    set pins, 2 @t              ; release SDA
    time + y
    time + y
    time + y                    ; tLOW (5*Y)
    set pins, 3 @t              ; release SCL
    time - y
r_wack:
    wait event a after t
    jmp !event_level, r_wack
    in pins, 1                  ; 9th bit: ACK/NACK as seen on SDA
    time event + y
    time + y
    time + y
    time + y                    ; tHIGH (4*Y)
    set pins, 2 @t              ; pull SCL low (SDA=1)
tail:                           ; SCL=0, T = t_fall
    out x, 1                    ; STOP?
    push block                  ; 8 bits seen on SDA + ACK bit
    jmp x--, do_stop
    jmp busy

rbyte:
    out null, 8                 ; discard unused write byte
    time + y
    time + y                    ; tHD;DAT (2*Y)
    set pins, 2 @t              ; release SDA: target drives it
rbit:                           ; T = t_fall + 2*Y
    time + y
    time + y
    time + y                    ; tLOW (5*Y)
    set pins, 3 @t              ; release SCL
    time - y
r_rd:
    wait event a after t
    jmp !event_level, r_rd
    in pins, 1                  ; sample SDA while SCL is high
    time event + y
    time + y
    time + y
    time + y                    ; tHIGH (4*Y)
    set pins, 2 @t              ; pull SCL low (SDA=1)
    time + y
    time + y                    ; T = t_fall + 2*Y for next bit / ACK
    jmp !isr_full, rbit
    out x, 1                    ; NACK?
    jmp x--, wack_go
    set pins, 0 @t              ; ACK: pull SDA low at t_fall + 2*Y
    time + y
    time + y
    time + y                    ; tLOW (5*Y)
    set pins, 1 @t              ; release SCL (SDA=0)
    time - y
r_rack:
    wait event a after t
    jmp !event_level, r_rack
    in pins, 1                  ; 9th bit: ACK (0)
    time event + y
    time + y
    time + y
    time + y                    ; tHIGH (4*Y)
    set pins, 0 @t              ; pull SCL low (SDA=0)
    jmp tail

lost:
    flush writes
    set pins, 3                 ; release both lines
    mov isr, null
    irq wait 0                  ; until the host clears IRQ 0
    flush a
    jmp idle
