.program iso7816_reader
; ISO/IEC 7816-3 smart-card reader, character level, direct convention (F = 372, D = 1).
; Pins: I/O = pin 0 (open drain, pull-up, timed output & channel A), RST = pin 2 (CLK = pin 1
; belongs to iso7816_clk.asm).
; Rate: Y << U = 0.5 ETU (default: 372 clocks at 5 MHz -> 1 ETU = 74.4 us, 0.5 ETU = 37.2 us =
; 29760 units at U = 4 = 1.25 ns/unit, 0 ppm).
; Cold reset: RST low for 1.5 ETU (558 card clocks >= 400), then high; half-duplex characters on
; I/O (start, 8 data LSB first, even parity, 2 ETU guard = 12 ETU/character).
; Promises: transmitted I/O edges, 12 ETU back-to-back guard time, and 10.5..12.0 ETU error signals
; exact to 0 ticks with zero drift; RX anchored on start-bit falling edge E; card error signals at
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
    wait event a                ; exact start-bit falling edge E
    pau crc_reset
    time event + y              ; E + 0.5 ETU (middle of start bit)
    set x, 7
rbit:
    time + y
    time + y                    ; E + 1.5 .. 8.5 ETU
    in pins, 1 @t
    flush a                     ; drop data edges so ev_a never overruns
    jmp x--, rbit
    time + y
    time + y                    ; E + 9.5 ETU (parity bit)
    in pins, 1 @t
    flush a
    pau crc_feed, 9             ; even parity: 0
    time + y
    time + y                    ; E + 10.5 ETU
    jmp pau crc_ok, good
    set pins, 4 @t              ; error signal: I/O low at 10.5 ETU
    time + y
    time + y
    time + y                    ; E + 12.0 ETU (1.5 ETU low)
    set pins, 5 @t              ; release I/O
    in null, 6
    in x, 1                     ; X = 0xFFFF -> bit 15 = 1 (parity error flag)
    push block
    time + 100ns                ; 5 clocks past 12.0 ETU: own release edge delivered
    wait until t
    flush a
    jmp idle
good:
    in null, 7                  ; data in bits 7:0, parity in bit 8
    push block
    wait until t                ; wait to 10.5 ETU (past parity bit end at 10.0 ETU)
    flush a
    jmp idle
send:
    pull block
    mov x, osr                  ; kept for retransmission on card error signal
again:
    mov isr, osr
    pau crc_reset
    pau crc_feed, 16            ; parity of the byte (16 clocks)
    time at least now + 60ns    ; after idle: 3 clocks ahead; back-to-back: keep T = 12.0 ETU
    set pins, 4 @t              ; start bit
tbit:
    time + y
    time + y
    out pins, 1 @t              ; 8 data bits, LSB first
    flush a
    jmp !osre, tbit
    time + y
    time + y                    ; 9.0 ETU: parity bit
    jmp pau crc_ok, even
    set pins, 5 @t              ; parity 1 (release)
    jmp check
even:
    set pins, 4 @t              ; parity 0 (pull low)
check:
    time + y
    time + y                    ; 10.0 ETU: release I/O
    set pins, 5 @t
    time + y
    time + y                    ; 11.0 ETU: check card's error signal
    wait until t
    flush a
    jmp in_base 0, tx_ok        ; I/O high at 11.0 ETU: accepted
    wait 1 in_base 0            ; wait for card's error signal to end
    time now + y
    time + y
    time + y
    time + y                    ; repeat 2.0 ETU after signal ends
    mov osr, x
    jmp again
tx_ok:
    time + y
    time + y                    ; 12.0 ETU: exact start of next character
    jmp idle
