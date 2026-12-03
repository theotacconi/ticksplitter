; stepper_motor: a step/direction controller (DRV8825 / A4988 style).
;
; Pins: 0 STEP (timed output 0: every edge lands on its tick), 1 DIR.
; Host: per move 4 words: steps N (1..65535), direction (0/1), period P high word, low word
; (P in ticks, 51200 .. 2^31 - 1).
;
; Time is in ticks (.unit 0), so P is a 32-bit count. T advances by P as
;     T += 65536 * HI (HI times: a dummy timed write marked @t+ with S = 0xFFFF, then +1)
;     T += LO
; STEP is high for H = 25600 ticks (2.0 us) from each rising edge; the low time is then
; P - H >= 2.0 us. The rising edges of one move are exactly P apart (T only ever moves by exact
; amounts). The dummy writes are `set pindirs, 1 @t+` on STEP, whose direction is already 1:
; they change nothing on the pins, and they ride the timed-write queue in instant order.
;
; Registers during a move: X = LO, ISR = HI, OSR = steps left after the current one,
; Y scratch, S = 0xFFFF.
;
; Between moves: after the last step's fall at F = T_last + H, T is set to F - 2044 and the
; program pulls the next move. If it has the whole move before that instant (the move was
; queued, or came within ~92 clocks after the last rising edge), DIR changes at F and the first
; step comes exactly P after the last one. Otherwise (it waited) DIR changes ~8 clocks after
; the move is in and the first step comes H (2 us) after DIR.

.program stepper_motor
.unit 0
.set_pins 0 1                   ; SET: STEP
.out_pins 1                     ; OUT: DIR
.timed_out 0                    ; STEP's edges placed to the tick
.shift_out left                 ; out pins, 1 takes OSR bit 15
.pin_mask 0, 1

    set y, 3
    mov pindirs, y              ; STEP and DIR outputs, both low
    mov y, null
    not y
    time step y                 ; S = 0xFFFF: a dummy @t+ write moves T by 65535 ticks
    jmp entry

; ---------------------------------------------------------------- a step: T = its rising edge
step:
    set pins, 1 @t              ; STEP rises at T
    mov y, osr
    jmp y--, more               ; steps left after this one?
    ; the move's last step
    set y, 0x26
    rev y, y                    ; Y = 0x6400 = H
    time + y
    set pins, 0 @t              ; STEP falls at F = T_last + H
    time - 511
    time - 511
    time - 511
    time - 511                  ; T = F - 2044: the deadline of a chained start
entry:
    pull
    mov y, osr
    jmp y--, n1                 ; Y = N - 1
n1:
    pull
    rev x, osr                  ; X = DIR << 15
    pull
    or x, osr                   ; X = DIR << 15 | HI   (HI <= 0x7FFF)
    pull
    mov isr, osr                ; ISR = LO
    mov osr, x                  ; OSR bit 15 = DIR
    jmp passed, fresh
    ; chained: the move was in before F - 2044 (T has not passed)
    time + 511
    time + 511
    time + 511
    time + 511                  ; T = F
    out pins, 1 @t              ; DIR at F: 2 us after the last rising edge
    mov osr, y                  ; OSR = N - 1
    mov y, isr
    mov isr, x
    mov x, y                    ; X = LO, ISR = DIR << 15 | HI
    set y, 1
    rev y, y
    not y                       ; Y = 0x7FFF
    and isr, y                  ; ISR = HI
    jmp adv                     ; first step at F + P - H = T_last + P

fresh:                          ; the program waited for this move: start now
    time now + 511
    time + 511
    time + 511
    time + 511                  ; T = now + 2044 (after F)
    out pins, 1 @t              ; DIR
    mov osr, y                  ; OSR = N - 1
    mov y, isr
    mov isr, x
    mov x, y                    ; X = LO
    set y, 1
    rev y, y
    not y
    and isr, y                  ; ISR = HI
    set y, 0x26
    rev y, y                    ; Y = H
    time + y                    ; first step 2 us after DIR
    jmp step

; ---------------------------------------------------------------- not the last step
more:
    mov osr, y                  ; steps left
    set y, 0x26
    rev y, y                    ; Y = H
    time + y
    set pins, 0 @t              ; STEP falls at T_k + H
; ---------------------------------------------------------------- T = A (an instant just
; written): move T to A + P - H, the next rising edge.
; (the dummy writes start at A + H, so that the first is issued well before its instant even
; when A itself is only a few clocks ahead, as on a chained start)
adv:
    set y, 0x26
    rev y, y                    ; Y = H
    time + y                    ; T = A + H
    mov y, isr                  ; Y = HI
hi_loop:
    jmp y--, hi_add
    set y, 0x26
    rev y, y                    ; Y = H
    time - y
    time - y
    time + x                    ; T = A + H + 65536 HI - 2 H + LO = A + P - H
    jmp step
hi_add:
    set pindirs, 1 @t+          ; changes nothing; T += 65535
    time + 1
    jmp hi_loop
