; em4305.asm - an RFID reader sending EM4205/EM4305 commands by stopping its 125 kHz field.
;
; Pin 0: the antenna drive, a 125 kHz square wave (4 us high, 4 us low) while the field is on,
; low while it is off. Host: three words per command, w0 = code (bits 2..0) | address << 4,
; then the 32-bit data, high word first. Nothing goes back to the host.
;
; Every edge is a timed write on a cursor T that only moves forward by whole clocks (a unit is
; one clock, 256 ticks, at 50 MHz), so each carrier half lasts exactly 4 us and each field stop
; exactly its length, whatever the code around them does.
;
; Bit shapes (fall -> rise is the time the pin stays low):
;   1: 32 carrier periods (64 halves).
;   0: 16 carrier periods (16 high pulses, the last falling 124 us after the first rise), then
;      the pin low for 128 us (16 RF periods) up to the next rise.
;   first field stop: the pin low for 440 us (55 RF periods), fall to rise.
;
; Bits are sent in chunks: the OSR holds [skip][k bits][8-bit return address] (shifted out
; MSB first). The emitter shifts bits out until the OSR count reaches 8 (pull threshold 8:
; osr_empty), then jumps to the return address with `out pc, 8`. While it runs it keeps the
; even parity of the 1s it sent in ISR (0 or 0xFFFF), from which the parity chunks are built.
; Y keeps the data between chunks; X is the emitter's period counter.

.program em4305
.clock 50MHz
.unit 8                     ; a unit is 256 ticks: one clock (20 ns)
.set_pins 0 1               ; SET writes pin 0
.shift_out left             ; OSR: MSB first
.shift_in left              ; ISR: shifts left, new bits at the bottom
.pull_thresh 8              ; osr_empty: 8 bits shifted out (the chunk's end)

    set pins, 0
    set pindirs, 1
    time step 4us           ; S: one carrier half
    time now + 20           ; T 20 clocks ahead: the first edge is on time

; ---------------------------------------------------------------- field on, 330 periods
lead:                       ; before the first command and after each command
    set y, 1                ; 2 x 165 periods = 330 (>= 320)
lead_outer:
    set x, 164
lead_loop:
    set pins, 1 @t+
    set pins, 0 @t+
    jmp x--, lead_loop
    jmp y--, lead_outer

; ---------------------------------------------------------------- idle: carrier, wait for a command
.wrap_target
idle:
    jmp !tx_empty, command
    set pins, 1 @t+
    set pins, 0 @t+
.wrap

; ---------------------------------------------------------------- emitter
; T is the instant of the next bit's first rise.
emit:
    out x, 1                ; the next bit
    jmp x--, one
    set x, 15               ; a 0: 16 periods on
zero_on:
    set pins, 1 @t+
    set pins, 0 @t+
    jmp x--, zero_on
    set x, 30               ; T is 4 us after the last fall: 31 halves more = 128 us low
zero_off:
    time + 4us
    jmp x--, zero_off
    jmp !osr_empty, emit
    out pc, 8
one:
    not isr                 ; running parity
    set x, 31               ; a 1: 32 periods on
one_on:
    set pins, 1 @t+
    set pins, 0 @t+
    jmp x--, one_on
    jmp !osr_empty, emit
    out pc, 8               ; chunk done: to its return address

; ---------------------------------------------------------------- a command
command:
    pull                    ; w0
    mov y, osr              ; Y = w0
    set x, 7
    and x, y                ; X = code
    mov isr, x
    set x, h_par
    in x, 8                 ; ISR = [0 c2 c1 c0] << 8 | h_par
    set x, 108              ; first field stop: T is 4 us after the last fall;
fstop:                      ; 109 halves more = 440 us low
    time + 4us
    jmp x--, fstop
    mov osr, isr
    mov isr, null
    out null, 4             ; k = 4: the leading 0 and the code, MSB first
    jmp emit
h_par:                      ; the code's even parity
    set x, h_next
    in x, 8                 ; ISR = parity << 8 | h_next
    mov osr, isr
    out null, 7
    jmp emit
h_next:
    set x, 5
    and x, y                ; code & 0b101: 0 only for Write word (2)
    jmp x--, rows
    rev osr, y              ; OSR bits 11..8 = a0 a1 a2 a3
    out null, 4
    out x, 4                ; X = a0 a1 a2 a3 (a0 first)
    mov isr, x
    in null, 2              ; two 0 bits
    set x, a_par
    in x, 8                 ; ISR = [a0 a1 a2 a3 0 0] << 8 | a_par
    mov osr, isr
    mov isr, null
    out null, 2             ; k = 6
    jmp emit
a_par:
    set x, rows
    in x, 8
    mov osr, isr
    out null, 7
    jmp emit

rows:                       ; four rows: byte, then its even parity
    pull                    ; H = b3 b2
    mov y, osr              ; Y = H
    out x, 8                ; X = b3
    mov isr, x
    set x, r3_par
    in x, 8                 ; ISR = b3 << 8 | r3_par
    mov osr, isr
    mov isr, null
    jmp emit                ; k = 8
r3_par:
    set x, row2
    in x, 8
    mov osr, isr
    out null, 7
    jmp emit
row2:
    mov isr, y
    set x, r2_par
    in x, 8                 ; ISR = b2 << 8 | r2_par
    mov osr, isr
    mov isr, null
    jmp emit
r2_par:
    set x, row1
    in x, 8
    mov osr, isr
    out null, 7
    jmp emit
row1:
    mov osr, y
    out x, 8                ; X = b3
    xor y, x                ; Y = b3 << 8 | (b3 ^ b2)
    set x, 255
    and y, x                ; Y = b3 ^ b2
    pull                    ; L = b1 b0
    out x, 8                ; X = b1, OSR = b0 << 8
    xor y, x                ; Y = b3 ^ b2 ^ b1
    mov isr, x              ; ISR = b1
    or y, osr               ; Y = b0 << 8 | (b3 ^ b2 ^ b1)
    out x, 8                ; X = b0
    xor y, x                ; Y = b0 << 8 | column parity
    set x, r1_par
    in x, 8                 ; ISR = b1 << 8 | r1_par
    mov osr, isr
    mov isr, null
    jmp emit
r1_par:
    set x, row0
    in x, 8
    mov osr, isr
    out null, 7
    jmp emit
row0:
    mov isr, y
    set x, 255
    not x                   ; X = 0xFF00
    and isr, x              ; ISR = b0 << 8
    set x, r0_par
    or isr, x               ; ISR = b0 << 8 | r0_par
    mov osr, isr
    mov isr, null
    jmp emit
r0_par:
    set x, column
    in x, 8
    mov osr, isr
    out null, 7
    jmp emit
column:
    mov isr, y
    set x, final
    in x, 8                 ; ISR = column parity << 8 | final
    mov osr, isr
    jmp emit                ; k = 8
final:
    set x, lead
    mov osr, x              ; OSR = 0 << 8 | lead: the final 0, then 330 periods of field
    out null, 7
    jmp emit
