; dmx512: a DMX512 transmitter (ANSI E1.11-2008) on pin 0, idle high (mark).
;
; Host: per packet, N (1..512), the start code, then N slot values (low 8 bits used).
; A unit is one clock (U = 8, 256 ticks): at 50 MHz a bit is 200 units = 4.000 us exactly,
; so every edge falls on a clock edge: no timed output is needed.
;
; Each packet:  BREAK, MARK AFTER BREAK 16 us, then N + 1 frames (start code, slots) of
; 11 bits (start, 8 data LSB first, 2 stop), each followed by a 4 us mark: a frame every
; 48 us while the host keeps up. The BREAK is 120 us, plus (22 - N) x 48 us when N < 22,
; so a BREAK starts at least 120 + 16 + 23 x 48 = 1240 us after the one before
; (spec: >= 1204 us) and the mark before a BREAK stays short.

.program dmx512
.clock 50MHz
.unit 8                     ; a unit is a clock: 20 ns
.set_pins 0 1               ; SET writes pin 0
.out_pins 0                 ; OUT writes pin 0, one data bit at a time
.pin_mask 0                 ; this SM changes pin 0 only
.shift_out right            ; LSB first

    set pins, 1             ; the line idles high (mark)
    set pindirs, 1
    time step 200           ; S = one bit, 4 us
    time now + 500          ; 10 us of mark before the first BREAK
.wrap_target
packet:
    pull                    ; N
    mov x, osr              ; X = N: the frame loop runs N + 1 times (start code + N slots)
    time at least now + 4   ; idle: 4 clocks ahead; else keep T (end of the last frame)
    set pins, 0 @t          ; BREAK
    set y, 11
brk:
    time + 500              ; 12 x 500 units = 120 us
    jmp y--, brk
    set y, 22
    sub y, x                ; Y = 22 - N: negative (bit 15 set) when N > 22
    jmp y 15, mab
pad:
    jmp y--, padframe       ; Y x 48 us more of BREAK
    jmp mab
padframe:
    time + 480
    time + 480
    time + 480
    time + 480
    time + 480              ; 2400 units = 48 us: one frame and its mark
    jmp pad
mab:
    pull                    ; the start code, during the BREAK
    time at least now + 4   ; (a late host lengthens the BREAK)
    set pins, 1 @t          ; MARK AFTER BREAK
    time + 400
    time + 400              ; 16 us
    jmp send
frame:
    pull                    ; next slot value (a late host lengthens the mark)
    time at least now + 4   ; back to back: T stays at the end of the last mark
send:
    set pins, 0 @t+         ; start bit
    out pins, 1 @t+         ; data bit 0
    out pins, 1 @t+
    out pins, 1 @t+
    out pins, 1 @t+
    out pins, 1 @t+
    out pins, 1 @t+
    out pins, 1 @t+
    out pins, 1 @t+         ; data bit 7
    set pins, 1 @t+         ; stop bits ...
    time + 400              ; ... 8 us, and a 4 us mark after the frame
    jmp x--, frame
.wrap                       ; to the next packet
