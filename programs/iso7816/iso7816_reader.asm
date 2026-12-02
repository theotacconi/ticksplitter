.program iso7816_reader
; ISO/IEC 7816-3 smart-card reader, character level, direct convention (F = 372, D = 1).
; Pins: I/O = pin 0 (open drain, pull-up, timed output & channel A), RST = pin 2. CLK = pin 1
; comes from iso7816_clk.asm on a second SM or, on a one-SM chip, from the board's
; microcontroller: the ETU is counted in ticks, so CLK only has to be the 5 MHz it assumes.
; Rate: Y << U = 0.5 ETU (default: 372 clocks at 5 MHz -> 1 ETU = 74.4 us, 0.5 ETU = 37.2 us =
; 29760 units at U = 4 = 1.25 ns/unit, 0 ppm).
; Cold reset: RST low for 1.5 ETU (558 card clocks >= 400), then high; half-duplex characters on
; I/O (start, 8 data LSB first, even parity, 2 ETU guard = 12 ETU/character).
; Promises: transmitted I/O edges, 12 ETU back-to-back guard time, and 10.5..12.0 ETU error signals
; on the tick grid with zero drift; RX anchored on start-bit falling edge E (ignoring rising edges
; and blanking edges for 0.5 ETU after stop/error-signal releases); card error signals at
; 11 ETU cause retransmission 2 ETU after release; zero late writes and zero event overruns.
; RX FIFO: data in bits 7:0, parity in bit 8, bit 15 = parity error (signalled and repeated).
; TX FIFO: bytes to send (bits 7:0) when it is the reader's turn.
.clock 50MHz
.unit 4                         ; 16 ticks = 1.25 ns/unit
.y 37.2us                       ; 0.5 ETU at 5 MHz card clock (1860 clocks = 29760 units, 0 ppm)
.set_pins 0 3                   ; I/O, (CLK), RST
.out_pins 0
.in_pins 0
.timed_out 0                    ; I/O falling & release edges exact to a tick
.tick_a 0
.open_drain 0
.pin_mask 0, 2
.shift_in right
.shift_out right
.pull_thresh 8
.crc width=1 poly=1             ; even parity: XOR of bits == 0

    set pins, 1                 ; I/O released, RST low
    set pindirs, 5              ; drive I/O (open drain) and RST
    time now + y
    time + y
    time + y                    ; 1.5 ETU = 558 card clocks (>= 400 needed)
    set pins, 5 @t              ; RST high
    wait until t
    flush a
idle:
    jmp !status tx_empty, send
    jmp in_base 0, idle         ; I/O high: nothing
start_edge:
    wait event a                ; exact start-bit falling edge E
    jmp event_level, start_edge ; take a start bit only as a falling edge
    pau crc_reset
    time event + y              ; E + 0.5 ETU (middle of start bit)
    time + 256ticks             ; +1 clock so wait until t; in pins samples >= s(T) + 512
    set x, 7
rbit:
    time + y
    time + y                    ; E + 1.5 .. 8.5 ETU
    wait until t
    in pins, 1
    flush a                     ; drop data edges so ev_a never overruns
    jmp x--, rbit
    time + y
    time + y                    ; E + 9.5 ETU (parity bit)
    wait until t
    in pins, 1
    flush a
    pau crc_feed, 9             ; even parity: 0
    time - 256ticks
    time + y
    time + y                    ; E + 10.5 ETU
    jmp pau crc_ok, good
    set pins, 4 @t              ; error signal: I/O low at 10.5 ETU
    time + y                    ; E + 11.0 ETU: flush stop-bit rise + error fall
    wait until t
    flush a
    time + y
    time + y                    ; E + 12.0 ETU (1.5 ETU low)
    set pins, 5 @t              ; release I/O
    in null, 6
    in x, 1                     ; X = 0xFFFF -> bit 15 = 1 (parity error flag)
    push block
    time + y                    ; E + 12.5 ETU: blank edges for 0.5 ETU after release
    wait until t
    flush a
    jmp idle
good:
    in null, 7                  ; data in bits 7:0, parity in bit 8
    push block
    wait until t                ; wait to 10.5 ETU (0.5 ETU blanking past stop-bit rise)
    flush a
    jmp idle
send:
    pull block
    mov isr, osr                ; kept for parity and retransmission on card error signal
again:
    pau crc_reset
    pau crc_feed, 16            ; parity of the byte (16 clocks)
    time at least now + 120ns   ; after idle: 6 clocks ahead; back-to-back: keep T = 12.0 ETU
    set pins, 4 @t              ; start bit
    set x, 7
tbit:
    time + y
    time + y
    out pins, 1 @t              ; 8 data bits, LSB first
    flush a
    jmp x--, tbit
    time + y
    time + y                    ; 9.0 ETU: parity bit
    jmp pau crc_ok, even
    set pins, 5 @t              ; parity 1 (release)
    jmp check
even:
    set pins, 4 @t              ; parity 0 (pull low)
check:
    flush a                     ; 5.0 ETU: drop earlier TX edges
    time + y
    time + y                    ; 10.0 ETU: release I/O
    set pins, 5 @t
    flush a                     ; 6.0 ETU: drop edges up to 6.0 ETU
    time - y
    time - y
    time - y
    time - y
    time - y                    ; 7.5 ETU
    set x, 2
tflush:
    wait until t
    flush a                     ; 7.5, 8.5, 9.5 ETU: drain TX edges & slow-rise glitches
    time + y
    time + y
    jmp x--, tflush             ; exits with T = 10.5 ETU
    time + y                    ; 11.0 ETU: check card's error signal
    wait until t
    flush a
    jmp in_base 0, tx_ok        ; I/O high at 11.0 ETU: accepted
    wait 1 in_base 0            ; wait for card's error signal to end
    time now + y
    time + y
    time + y
    time + y                    ; repeat 2.0 ETU after signal ends
    mov osr, isr
    jmp again
tx_ok:
    mov isr, null
    time + y
    time + y                    ; 12.0 ETU: exact start of next character
    jmp idle
