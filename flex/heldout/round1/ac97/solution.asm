; ac97.asm - AC '97 2.3 controller for codec register access (Ticksplitter, one SM, 50 MHz).
;
; Pins: 0 BIT_CLK (in), 1 SYNC (out), 2 SDATA_OUT (out), 3 SDATA_IN (in), 4 RESET# (out).
; Host: each request is one word (bit 15 = 1: read, bits 6..0 the address) or, for a write, two
; (the word, then the 16-bit data). One word comes back per read: the value the codec returned.
;
; How it works (NOTES.md has the details):
; - The PAU shifts SDATA_OUT and samples SDATA_IN on BIT_CLK itself (external clock on channel B,
;   CPOL 0 / CPHA 1: shift on rising edges, sample on falling edges, NRZ, MSB first). Its TX
;   queue is kept fed with 8-bit chunks without a gap, so a frame of 256 bits follows the last.
; - Every `out pins` stalls until the queue has room, i.e. until the PAU takes a known bit from
;   it: the clock the stall ends is tied to BIT_CLK. The out of a frame's bits 0..7 waits for
;   the PAU to take bit -9; SYNC's two edges are then placed with `@t` 8 and 24 BIT_CLK periods
;   (131 and 131 + 260 units of 64 ticks) after that, on SDATA_OUT's cadence.
; - SDATA_IN is read in 8-bit chunks that end on frame bits 3 mod 8, interleaved with the outs.
; - Each frame is one of a few straight-line bodies (wait-ready, idle, idle + push of a read
;   answer, read, write, hold); a decision near the end of each frame picks the next body.

.program ac97
.clock 50MHz
.unit 6                         ; 64 ticks
.set_pins 1 4                   ; SYNC, SDATA_OUT (PAU), SDATA_IN (input), RESET#
.out_pins 2                     ; PAU TX: SDATA_OUT
.in_pins 3
.tick_a 3                       ; PAU RX data: SDATA_IN
.tick_b 0                       ; PAU external clock: BIT_CLK
.timed_out 1                    ; SYNC edges placed to the tick
.shift_out left
.shift_in left
.pau code=nrz ext cpol=0 cpha=1

; ------------------------------------------------------------------ start
    set pins, 0                 ; SYNC, SDATA_OUT, RESET# low
    set pindirs, 0b1011         ; pins 1, 2, 4 outputs, pin 3 input
    set pau_ctl, tx             ; PAU TX on: BIT_CLK edges now go to the PAU
    mov osr, null
    out pins, 8                 ; zeros: (virtual) bits 224..231
    out pins, 8                 ; 232..239
    time now + 400              ; 2 us
    set pins, 8 @t              ; RESET# high after 2 us low
    out pins, 8                 ; 240..247: waits for BIT_CLK, ends when the PAU takes bit 231
    nop
    nop
    set pau_ctl, tx | rx        ; 3 clocks after: RX's first sample is bit 231
    flush a
    out pins, 8                 ; 248..255
    in pins, 5                  ; drop 231..235: RX chunks now end on bits 3 mod 8

; ------------------------------------------------------------------ wait for codec ready
; Idle frames (tag 0); X keeps frame bits -4..11 of SDATA_IN: bit 11 is the tag's ready bit.
wr_body:
    in pins, 8                  ; RX 236..243
    out pins, 8                 ; TX 0..7 (anchor: the PAU took bit -9)
    time now + 131              ; bit -1's edge
    set pins, 9 @t              ; SYNC high
    time + 260                  ; bit 15's edge
    set pins, 8 @t              ; SYNC low
    in pins, 8                  ; RX 244..251
    out pins, 8                 ; TX 8..15
    in pins, 8                  ; RX 252..3
    out pins, 8                 ; TX 16..23
    in pins, 8                  ; RX 4..11
    mov x, isr
    out pins, 8                 ; TX 24..31
    set y, 26
wr_loop:
    in pins, 8
    out pins, 8
    jmp y--, wr_loop            ; up to TX 240..247
    jmp x 11, decide
    in pins, 8                  ; RX 228..235
    out pins, 8                 ; TX 248..255
    jmp wr_body

; ------------------------------------------------------------------ idle frame
idle_body:
    in pins, 8
    out pins, 8                 ; anchor
    time now + 131
    set pins, 9 @t
    time + 260
    set pins, 8 @t
    set y, 29
idle_loop:
    in pins, 8
    out pins, 8
    jmp y--, idle_loop          ; TX 8..247
    jmp decide

; ------------------------------------------------------------------ idle frame, X holds a write
hold_body:
    in pins, 8
    out pins, 8                 ; anchor
    time now + 131
    set pins, 9 @t
    time + 260
    set pins, 8 @t
    set y, 29
hold_loop:
    in pins, 8
    out pins, 8
    jmp y--, hold_loop
    jmp tx_empty, t_hold        ; still no data word
    pull
    mov y, osr
    jmp t_write

; ------------------------------------------------------------------ idle frame + read answer
idlep_body:
    in pins, 8
    out pins, 8                 ; anchor
    time now + 131
    set pins, 9 @t
    time + 260
    set pins, 8 @t
    set y, 6
ip_loop1:
    in pins, 8
    out pins, 8
    jmp y--, ip_loop1           ; up to RX 36..43, TX 56..63
    in pins, 8                  ; RX 44..51: ISR = bits 36..51 = slot 2 bits 19..4
    push noblock
    out pins, 8                 ; TX 64..71
    set y, 21
ip_loop2:
    in pins, 8
    out pins, 8
    jmp y--, ip_loop2           ; TX 72..247
    jmp decide

; ------------------------------------------------------------------ read frame: OSR = 0xC000, X = request
read_body:
    in pins, 8                  ; RX 236..243
    out pins, 8                 ; TX 0..7 tag 1100 0000 (anchor)
    time now + 131
    set pins, 9 @t
    time + 260
    set pins, 8 @t
    in pins, 8                  ; RX 244..251
    out pins, 8                 ; TX 8..15
    mov osr, x
    out pins, 1                 ; TX 16: read bit
    out null, 8
    in pins, 8                  ; RX 252..3
    out pins, 7                 ; TX 17..23: address
    mov osr, null
    in pins, 8                  ; RX 4..11
    out pins, 8                 ; TX 24..31
    out pins, 4                 ; TX 32..35
    in pins, 8                  ; RX 12..19
    out pins, 8                 ; TX 36..43 (slot 2: zero)
    in pins, 8                  ; RX 20..27
    out pins, 8                 ; TX 44..51
    in pins, 8                  ; RX 28..35
    out pins, 4                 ; TX 52..55
    in pins, 8                  ; RX 36..43
    out pins, 8                 ; TX 56..63
    set y, 22
rd_loop:
    in pins, 8
    out pins, 8
    jmp y--, rd_loop            ; TX 64..247
    mov osr, null               ; next frame: idle, with the answer
    in pins, 8
    out pins, 8                 ; TX 248..255
    jmp idlep_body

; ------------------------------------------------------------------ write frame: OSR = 0xE000, X = request, Y = data
write_body:
    in pins, 8
    out pins, 8                 ; TX 0..7 tag 1110 0000 (anchor)
    time now + 131
    set pins, 9 @t
    time + 260
    set pins, 8 @t
    in pins, 8
    out pins, 8                 ; TX 8..15
    mov osr, x
    out pins, 1                 ; TX 16: 0 (write)
    out null, 8
    in pins, 8
    out pins, 7                 ; TX 17..23: address
    mov osr, null
    in pins, 8
    out pins, 8                 ; TX 24..31
    out pins, 4                 ; TX 32..35
    mov osr, y
    in pins, 8
    out pins, 8                 ; TX 36..43: data 15..8
    in pins, 8
    out pins, 8                 ; TX 44..51: data 7..0
    in pins, 8
    out pins, 4                 ; TX 52..55 (zeros shifted in)
    in pins, 8
    out pins, 8                 ; TX 56..63
    set y, 22
wt_loop:
    in pins, 8
    out pins, 8
    jmp y--, wt_loop
    jmp decide

; ------------------------------------------------------------------ the next frame
; Entered after TX 240..247; the next frame's anchor is far enough for a stalled pull.
decide:
    jmp tx_empty, t_idle
    pull
    mov x, osr
    jmp x 15, t_read
    jmp tx_empty, t_hold        ; a write whose data word has not come yet
    pull
    mov y, osr
t_write:
    mov osr, null
    in pins, 8                  ; RX 228..235
    out pins, 8                 ; TX 248..255
    not osr
    in osr, 3
    in null, 13
    mov osr, isr                ; 0xE000
    jmp write_body
t_read:
    mov osr, null
    in pins, 8
    out pins, 8
    not osr
    in osr, 2
    in null, 14
    mov osr, isr                ; 0xC000
    jmp read_body
t_idle:
    mov osr, null
    in pins, 8
    out pins, 8
    jmp idle_body
t_hold:
    mov osr, null
    in pins, 8
    out pins, 8
    jmp hold_body
