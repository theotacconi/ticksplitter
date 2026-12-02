.program lin_master
; LIN 2.x master (commander). TX = set_base = out_base (0, timed output),
; RX = in_base = tick_a (1).
; Y = half-bit duration in 16-tick units (U = 4; default: 19200 baud at 50 MHz, Y = 20833,
; 16 ppm; minimum bit >= 16 clocks, Y >= 128: LIN goes to 20 kbaud, 2500 clocks a bit).
; TX FIFO: header word: [7:0] protected ID (ID and parity, from the host), [11:8] n = response
;   bytes (data + checksum), [15] 1: the master sends the response, whose n bytes follow, one a
;   word (bits 7:0); 0: a slave sends it and the program receives it.
; RX FIFO: the received bytes (bits 15:8). The host computes the checksum (a sum with carry).
;   A byte that has not started 14 bits after the middle of the stop bit before it (the slave
;   absent or short) ends the frame with a word 0x0001; the next header follows. A falling edge
;   is a start bit if no edge follows it within half a bit (a glitch is not).
; Every transmitted edge (break, sync, PID, master response) is placed on the tick grid with zero
; drift; receiver anchors each byte to its start edge E and tolerates +-2 % slave rate error with
; zero or positive response and inter-byte spaces.
.unit 4
.y 20833                    ; 19200 baud at 50 MHz (half-bit = 333328 ticks, 16 ppm)
.set_pins 0 1               ; TX
.out_pins 0
.timed_out 0
.in_pins 1                  ; RX
.tick_a 1
.pull_thresh 8
.push_thresh 8

    set pins, 1             ; recessive
    set pindirs, 1
.wrap_target
start:
    pull block
    mov isr, osr            ; save header
    time at least now + 1536ticks   ; 6 clocks ahead after idle, else keep T
    set pins, 0 @t          ; break: 14 bits dominant (28 half-bits; LIN requires >= 13)
    set x, 27
brk:
    time + y
    jmp x--, brk
    flush a
    set pins, 1 @t          ; break delimiter: 2 bits recessive (4 half-bits)
    time + y
    time + y
    time + y
    time + y
    set x, 0x55             ; sync byte 0x55
    mov osr, x
    set pins, 0 @t          ; sync start bit
sbit:
    wait until t            ; one bit ahead of the line, not four: the flushes keep up with
    time + y                ;   the echoes
    time + y
    out pins, 1 @t
    flush a
    jmp !osre, sbit
    time + y
    time + y
    set pins, 1 @t          ; sync stop bit
    time + y
    time + y
    mov osr, isr            ; protected ID (header bits 7:0)
    set pins, 0 @t          ; PID start bit
idbit:
    wait until t
    time + y
    time + y
    out pins, 1 @t
    flush a
    jmp !osre, idbit
    time + y
    time + y
    set pins, 1 @t          ; PID stop bit
    mov osr, isr            ; decode header while stop bit is queued
    out null, 8
    out x, 8                ; X[3:0] = n, X[7] = dir
    jmp x 7, pub            ; dir == 1: master sends response
    time + y                ; middle of PID stop bit (0.5 bit: past RX delay & rise glitch)
    mov isr, null
    jmp rnext
rbyte:                      ; T = middle of the stop bit before (the PID's or a byte's)
    wait until t
    flush a                 ; drop own PID / prev stop edges
rquiet:
    mov osr, y              ; while waiting Y counts and the OSR holds the half bit
    set y, 27               ; a start bit within 14 bits, else no (more) response
rtmo:
    time + osr
rwait:
    wait event a until t
    jmp timeout, rtick
    jmp event_level, rwait  ; ignore rising edges (and one past a glitch)
    mov y, osr
    time event + y          ; E + 0.5 bit: a start bit if no edge comes before
    mov osr, null           ; the OSR counts the 8 bits
    wait event a until t
    jmp timeout, rbit_go
    jmp rquiet              ; a glitch: wait again, from it
rtmo_pad:
    jmp rbit_go             ; unreachable; keeps rbit_go label outside rtick
rtick:
    jmp y--, rtmo
    mov y, osr
    set x, 1                ; no response, or a short one: word 0x0001, then the next header
    mov isr, x
    push block
    jmp start
rbit_go:
    time + 256ticks         ; +1 clock so wait until t; in pins samples >= s(T) + 512
rbit:
    time + y
    time + y                ; middle of next data bit
    wait until t
    in pins, 1              ; sample bit centre
    flush a                 ; drop data edge so ev_a never overruns
    out null, 1
    jmp !osre, rbit         ; 8 bits -> ISR[15:8]
    push block
    time - 256ticks
    time + y
    time + y                ; E + 9.5 bit (middle of stop bit)
rnext:
    jmp x--, rbyte
    time + y                ; past last byte's stop bit (E + 10.5 bit) before next break
    time + y
    wait until t
    flush a
    jmp start
pub:
    time + y                ; end of PID stop bit (2 half-bits)
    time + y
    mov osr, isr
    out null, 8
    out x, 4                ; n
    jmp pnext
pbyte:
    pull block
    time at least now + 1536ticks
    set pins, 0 @t          ; start bit
pbit:
    wait until t            ; one bit ahead of the line, as sbit
    time + y
    time + y
    out pins, 1 @t
    flush a
    jmp !osre, pbit
    time + y
    time + y
    set pins, 1 @t          ; stop bit
    time + y
    time + y
pnext:
    jmp x--, pbyte
    wait until t            ; end of the last stop bit: its echo and the last bits' come after
    flush a                 ;   the last flush
.wrap
