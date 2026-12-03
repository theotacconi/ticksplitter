; sdcard_sd: SD card host on the CMD line (SD mode), identification mode.
;
; pin 0 CLK (output), pin 1 CMD (bidirectional, pulled up).
; Host words per command: w0 = index [5:0] | response length [9:8] (0 none, 1: 48 bits,
; 2: 136 bits), w1 = argument [31:16], w2 = argument [15:0]. Responses are pushed MSB first
; from the start bit in 16-bit words (3 or 9, the last of 9 padded with 8 zero bits); no start
; bit within the window after the end bit pushes 0xFFFF.
;
; The SM makes CLK with timed writes (one fall and one rise per loop pass, 100 clocks apart:
; 250 kHz at 50 MHz, idle high). The PAU does the line: NRZ on CMD with its bit clock taken
; from CLK itself (channel B on pin 0, EXT, sampling on rising edges, CPHA = 1 so a bit starts
; 2 clocks after the falling edge is delivered: 80 ns after it); it appends the CRC7 and, with
; RX on, samples CMD (channel A) on every rising edge of CLK.

.program sdcard_sd
.clock 50MHz
.unit 8                         ; a unit is one clock (256 ticks)
.set_pins 0 2                   ; set writes CLK (pin 0) and CMD's latch (pin 1)
.out_pins 1                     ; PAU TX on CMD
.in_pins 1
.tick_a 1                       ; channel A watches CMD: PAU RX and the TX monitor
.tick_b 0                       ; channel B watches CLK: the PAU's external bit clock
.pau code=nrz ext cpol=1 cpha=1 ; level code, bit clock from channel B, sample on rising edges
.crc width=7 poly=0x09          ; CRC7: x^7 + x^3 + 1, initial 0
.shift_in left                  ; MSB first
.shift_out left
.start init

; response-length dispatch (out pc, 2): addresses 0..3
    jmp tail                    ; 0: no response
    jmp resp                    ; 1: 48 bits
    jmp resp                    ; 2: 136 bits
    jmp tail                    ; 3: (undefined) no response

init:
    set pins, 0b11              ; CLK high, CMD latch 1
    set pindirs, 0b01           ; drive CLK, release CMD
    time step 100               ; half period: 100 clocks = 2 us
    time now + 100
    wait until t                ; CLK's first high phase: a full half period
    flush a, b                  ; its rising edge is not a bit
    set pau_ctl, rx             ; RX on: channels A and B go to the PAU
    time now + 4
    set x, 79                   ; 80 cycles with CMD high before the first command
pwr:
    set pins, 0b10 @t+          ; CLK falls
    set pins, 0b11 @t+          ; CLK rises
    in pins, 1                  ; the bit sampled at the rise (paces the loop)
    jmp x--, pwr

cmd:
    pull block                  ; w0
    mov y, osr                  ; Y = w0 (index, response length)
    set x, 1
    mov isr, null
    in x, 2                     ; start bit 0, transmission bit 1
    in y, 6                     ; command index
    in null, 8                  ; the 8 bits at the top
    mov osr, isr
    set pindirs, 0b01           ; (no change) waits until the last CLK edge has gone out
    pau crc_reset
    set pau_ctl, tx | crc | monitor     ; RX off; the monitor keeps channel A at the PAU
    out pins, 8                 ; first 8 bits into the TX queue (sent on the next falls)
    pull block                  ; w1
    mov x, osr                  ; X = argument high
    pull block                  ; w2
    mov isr, osr                ; ISR = argument low
    mov osr, x
    time at least now + 4       ; back to back: keep the CLK cadence
    set pins, 0b10 @t           ; cycle 0: CLK falls
    time + 4
    set pindirs, 0b11 @t        ; drive CMD from the start bit (the PAU sends it 4 clocks
    time + 96                   ;   after the fall, the clock edge this write lands on)
    set pins, 0b11 @t+          ; CLK rises
    out pins, 1
    set x, 14
c1:                             ; cycles 1..15: queue argument [31:16]
    set pins, 0b10 @t+
    set pins, 0b11 @t+
    out pins, 1
    jmp x--, c1
    mov osr, isr
    set x, 15
c2:                             ; cycles 16..31: queue argument [15:0]
    set pins, 0b10 @t+
    set pins, 0b11 @t+
    out pins, 1
    jmp x--, c2
    set x, 7
c3:                             ; cycles 32..39: the queued bits go out
    set pins, 0b10 @t+
    set pins, 0b11 @t+
    jmp x--, c3
    pau crc_append              ; after bit 39 starts, before fall 40
    mov osr, null
    not osr
    out pins, 1                 ; end bit, after the CRC
    set x, 7
c4:                             ; cycles 40..47: CRC7 and end bit
    set pins, 0b10 @t+
    set pins, 0b11 @t+
    jmp x--, c4
    time - 50
    wait until t                ; middle of the end bit's high phase
    set pau_ctl, rx             ; TX off (CMD back to its latch, 1), RX on
    set pindirs, 0b01           ; release CMD
    time + 50                   ; T = the next falling edge
    mov osr, y
    out null, 6
    out pc, 2                   ; dispatch on the response length

resp:
    mov osr, y                  ; keep w0 in the OSR
    set y, 65                   ; 66 samples after the end bit
hunt:
    set pins, 0b10 @t+
    set pins, 0b11 @t+
    mov isr, null
    in pins, 1
    mov x, isr
    jmp !x, found               ; start bit
    jmp y--, hunt
    mov isr, null               ; no response
    not isr
    push
    jmp tail
found:                          ; ISR = the start bit, count 1
    mov y, osr
    jmp y 9, long
    set y, 46                   ; 47 more bits: 48
    jmp rx
long:
    set y, 134                  ; 135 more bits: 136
rx:
    set pins, 0b10 @t+
    set pins, 0b11 @t+
    in pins, 1 auto
    jmp y--, rx
    in null, 8 auto             ; 136 bits: pads and pushes the 9th word; 48: nothing pushed

tail:                           ; N_RC / N_CC: 10 cycles before the next start bit
    set x, 9
t1:
    set pins, 0b10 @t+
    set pins, 0b11 @t+
    in pins, 1
    jmp x--, t1
    jmp cmd
