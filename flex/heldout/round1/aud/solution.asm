; aud.asm - Renesas AUD branch-trace transmitter, AUDCK 10 MHz from a 50 MHz clock.
; Pins: 0 AUDCK, 1 nAUDSYNC, 2..5 AUDATA0..3.
; Host: per message three words: nibble count (1, 2, 4 or 8), address high, address low.
;
; One AUD cycle is 5 clocks (1280 ticks). AUDCK rises on a clock edge R and falls at
; R - 640 (mid-clock, timed output 0 places it). Every cycle starts at its fall instant F
; (T = F): the fall write carries nAUDSYNC, the data write (AUDATA, at T, lands on the next
; clock edge, 40 ns before R) and the rise write at R. `@t+` with S = 640 ticks moves T.
; Paths are unrolled per count (out pc on the count word: addresses 1, 2, 4, 8).
; Constants: X = 3 (idle data), Y = 8 (cmd for 1 nibble), ISR = 9 (cmd for 2 nibbles).
; Back to back, each path ends by taking the next count word and dispatching with no idle
; cycle; from idle (wake) it waits for all three words, then enters the same paths through
; a second table at count + 64.
.program aud
.unit 7                 ; a unit is 128 ticks
.set_pins 0 2           ; SET: AUDCK, nAUDSYNC
.out_pins 2             ; OUT: AUDATA0..3
.timed_out 0            ; AUDCK edges placed to the tick
.pin_mask 0, 1, 2, 3, 4, 5
.shift_out right        ; low nibble first
.pull_thresh 4          ; a cmd nibble out of a constant empties the OSR: autopull the next word
.x 3
.y 8
.start init

    nop                         ; 0: no count is 0
    jmp p1                      ; 1
    jmp p2                      ; 2
    nop                         ; 3
    jmp p4                      ; 4
    nop                         ; 5
    nop                         ; 6
    nop                         ; 7
p8:                             ; 8: OSR = high word (autoloaded by the dispatch)
    set pins, 0b10 @t           ; cmd cycle: AUDCK falls, nAUDSYNC high
    mov y, osr                  ; keep the high word
    set x, 11
    mov osr, x                  ; cmd 0xB
    out pins, 4 auto @t+        ; cmd nibble; the OSR empties: autoload the low word
    set pins, 0b11 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    set x, 3                    ; restore the idle data constant
    set pins, 0b01 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    set pins, 0b01 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    set pins, 0b01 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    set pins, 0b01 @t+
    set pins, 0b00 @t
    mov osr, y                  ; the high word
    out pins, 4 @t+
    set y, 8                    ; restore the 1-nibble cmd constant
    set pins, 0b01 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    set pins, 0b01 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    set pins, 0b01 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    jmp tx_empty, idle_rise     ; no next message
    pull                        ; next count
    set pins, 0b01 @t+
    out pc, 16 auto             ; dispatch, autoload the high word

    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop                         ; (padding up to the wake table)
    jmp m1                      ; 65: wake dispatch, count + 64
    jmp m2                      ; 66
    nop                         ; 67
    jmp m4                      ; 68
    nop                         ; 69
    nop                         ; 70
    nop                         ; 71
    jmp m8                      ; 72
p1:                             ; 10 instructions for 2 cycles (10 clocks)
    set pins, 0b10 @t           ; cmd cycle: AUDCK falls, nAUDSYNC high
    mov osr, y                  ; cmd 0x8 (drops the high word)
    out pins, 4 auto @t+        ; cmd nibble; the OSR empties: autoload the low word
    set pins, 0b11 @t+
    set pins, 0b00 @t
    out pins, 4 auto @t+        ; the nibble empties the OSR: autoload the next count
    set pins, 0b01 @t+
    jmp osr_empty, idle_entry   ; none came
    out pc, 16 auto             ; dispatch, autoload the high word

p2:
    set pins, 0b10 @t           ; cmd cycle: AUDCK falls, nAUDSYNC high
    mov osr, isr                ; cmd 0x9
    out pins, 4 auto @t+        ; cmd nibble; the OSR empties: autoload the low word
    set pins, 0b11 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    set pins, 0b01 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    jmp tx_empty, idle_rise     ; no next message
    pull                        ; next count
    set pins, 0b01 @t+
    out pc, 16 auto             ; dispatch, autoload the high word

p4:
    set pins, 0b10 @t           ; cmd cycle: AUDCK falls, nAUDSYNC high
    set y, 10
    mov osr, y                  ; cmd 0xA
    out pins, 4 auto @t+        ; cmd nibble; the OSR empties: autoload the low word
    set pins, 0b11 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    set y, 8
    set pins, 0b01 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    set pins, 0b01 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    set pins, 0b01 @t+
    set pins, 0b00 @t
    out pins, 4 @t+
    jmp tx_empty, idle_rise     ; no next message
    pull                        ; next count
    set pins, 0b01 @t+
    out pc, 16 auto             ; dispatch, autoload the high word

idle_rise:                      ; the last nibble's rise, then idle
    set pins, 0b01 @t+
idle_entry:                     ; first idle cycle after a message: data back to 3, sync high
    set pins, 0b10 @t
    mov osr, x
    out pins, 4 @t+
    set pins, 0b11 @t+
idle_loop:
    jmp !tx_empty, wake
    set pins, 0b10 @t+
    set pins, 0b11 @t+
    jmp idle_loop
wake:                           ; a word came: take the message's three words as they come,
                                ; idle cycles meanwhile, then dispatch as the fast path would
    set pins, 0b10 @t+
    set pins, 0b11 @t+
    pull                        ; count
    mov isr, osr
wake_h:
    set pins, 0b10 @t+
    set pins, 0b11 @t+
    jmp tx_empty, wake_h        ; wait for the high word
    set pins, 0b10 @t+
    set pins, 0b11 @t+
    pull
    mov x, osr                  ; X = high word
wake_l:
    set pins, 0b10 @t+
    set pins, 0b11 @t+
    jmp tx_empty, wake_l        ; wait for the low word
    set pins, 0b10 @t+
    set y, 64
    mov osr, isr
    set pins, 0b11 @t+
    add osr, y                  ; count + 64
    set y, 9
    set pins, 0b10 @t+
    mov isr, y                  ; ISR = 9 again
    set y, 8                    ; Y = 8 again
    set pins, 0b11 @t+          ; (the low word reaches the TX front meanwhile)
    out pc, 16                  ; to 65, 66, 68 or 72
m1:
    mov osr, x                  ; OSR = high word, as the fast path's autoload leaves it
    set x, 3
    jmp p1
m2:
    mov osr, x
    set x, 3
    jmp p2
m4:
    mov osr, x
    set x, 3
    jmp p4
m8:
    mov osr, x
    set x, 3
    jmp p8

init:
    set pins, 0b10              ; AUDCK low, nAUDSYNC high
    mov osr, x
    out pins, 4                 ; AUDATA = 3
    set x, 0x3f
    mov pindirs, x              ; pins 0..5 outputs
    set x, 9
    mov isr, x
    set x, 3
    time step 5                 ; S = 640 ticks: half an AUD cycle
    time now + 31               ; T = first fall, 15.5 clocks ahead (128 ticks into a clock)
    jmp idle_entry
