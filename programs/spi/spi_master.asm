.program spi_master
; SPI master, all 4 modes, 8 bits per word, MSB first, CS_N framing each word.
; Pins: MOSI = 0 (out_base), SCK = 1 (set_base), CS_N = 2 (set_base + 1), MISO = 3 (in_base).
; Timed outputs on MOSI and SCK place every edge to a tick.
; Parameters: X = mode (bit 1 CPOL, bit 0 CPHA), Y = SCK half-period H in 2^U ticks (default
;   .unit 0, .y 1600 -> 125 ns half-period = 4 MHz SCK at 50 MHz, exact; supports H >= 1280
;   ticks = 5 clocks / 5 MHz SCK, or >= 1408 ticks for arbitrary fractional periods, zero late).
; TX FIFO: byte in bits 15:8, bit 7 = 1 keeps CS_N low into the next word (a multi-byte transfer:
;   a flash or register read); RX FIFO: byte in bits 7:0.
.out_pins 0                 ; MOSI
.set_pins 1 2               ; bit 0 = SCK, bit 1 = CS_N
.in_pins 3                  ; MISO
.pin_mask 0, 1, 2
.timed_out 0, 1             ; tick-exact MOSI and SCK
.shift_in left
.shift_out left
.push_thresh 8
.unit 0
.y 1600                     ; 125 ns half-period -> 4 MHz SCK at 50 MHz (exact)

    mov osr, x              ; preserve mode while configuring pins and pindirs
    jmp x 1, init_cpol1
    set pins, 0b10          ; CPOL 0: CS_N high, SCK low (before enabling outputs)
    set x, 7
    mov pindirs, x          ; MOSI, SCK, CS_N outputs
    mov x, osr
    jmp x 0, m1

; ---- Mode 0: CPOL 0, CPHA 0 (sample rising, shift falling) ----
m0_word:
    pull block
    time at least now + y   ; after idle: H ahead (>= 5 clocks); back-to-back: keep T
    set pins, 0b00 @t       ; CS_N low, SCK low
    out pins, 1 @t          ; MSB on MOSI
    set x, 7
m0_bit:
    time + y                ; leading (sampling) edge
    set pins, 0b01 @t       ; SCK high
    time + y                ; trailing (shift) edge
    set pins, 0b00 @t       ; SCK low
    jmp !x, m0_last
    out pins, 1 @t          ; next bit MOSI at trailing edge
m0_last:
    time - y                ; back to leading edge
    in pins, 1 auto @t      ; sample MISO at leading edge
    time + y                ; advance to trailing edge
    jmp x--, m0_bit
    out x, 1                ; bit 7: the transfer goes on
    jmp x 0, m0_word
    time + y                ; hold CS_N low for one half-period
    set pins, 0b10 @t       ; CS_N high, SCK low
    time + y                ; CS_N high gap
    jmp m0_word

; ---- Mode 1: CPOL 0, CPHA 1 (shift rising, sample falling) ----
m1:
m1_word:
    pull block
    time at least now + y
    set pins, 0b00 @t       ; CS_N low, SCK low
    time + y                ; leading (shift) edge
    set pins, 0b01 @t       ; SCK high
    out pins, 1 @t          ; MSB on MOSI
    set x, 7
m1_bit:
    time + y                ; trailing (sampling) edge
    set pins, 0b00 @t       ; SCK low
    jmp !x, m1_last
    time + y                ; next leading (shift) edge
    set pins, 0b01 @t       ; SCK high
    out pins, 1 @t          ; next bit MOSI
    time - y                ; back to trailing edge
    in pins, 1 auto @t      ; sample MISO at trailing edge
    time + y                ; advance to next leading edge
    jmp x--, m1_bit
m1_last:
    in pins, 1 auto @t      ; sample last MISO bit
    out x, 1                ; bit 7: the transfer goes on
    jmp x 0, m1_word
    time + y
    time + y                ; CS_N high a period after the last trailing edge
    set pins, 0b10 @t       ; CS_N high, SCK low
    time + y                ; CS_N high gap
    jmp m1_word

init_cpol1:
    set pins, 0b11          ; CPOL 1: CS_N high, SCK high (before enabling outputs)
    set x, 7
    mov pindirs, x          ; MOSI, SCK, CS_N outputs
    mov x, osr
    jmp x 0, m3

; ---- Mode 2: CPOL 1, CPHA 0 (sample falling, shift rising) ----
m2_word:
    pull block
    time at least now + y
    set pins, 0b01 @t       ; CS_N low, SCK high
    out pins, 1 @t          ; MSB on MOSI
    set x, 7
m2_bit:
    time + y                ; leading (sampling) edge
    set pins, 0b00 @t       ; SCK low
    time + y                ; trailing (shift) edge
    set pins, 0b01 @t       ; SCK high
    jmp !x, m2_last
    out pins, 1 @t          ; next bit MOSI at trailing edge
m2_last:
    time - y                ; back to leading edge
    in pins, 1 auto @t      ; sample MISO at leading edge
    time + y                ; advance to trailing edge
    jmp x--, m2_bit
    out x, 1                ; bit 7: the transfer goes on
    jmp x 0, m2_word
    time + y
    set pins, 0b11 @t       ; CS_N high, SCK high
    time + y
    jmp m2_word

; ---- Mode 3: CPOL 1, CPHA 1 (shift falling, sample rising) ----
m3:
m3_word:
    pull block
    time at least now + y
    set pins, 0b01 @t       ; CS_N low, SCK high
    time + y                ; leading (shift) edge
    set pins, 0b00 @t       ; SCK low
    out pins, 1 @t          ; MSB on MOSI
    set x, 7
m3_bit:
    time + y                ; trailing (sampling) edge
    set pins, 0b01 @t       ; SCK high
    jmp !x, m3_last
    time + y                ; next leading (shift) edge
    set pins, 0b00 @t       ; SCK low
    out pins, 1 @t          ; next bit MOSI
    time - y                ; back to trailing edge
    in pins, 1 auto @t      ; sample MISO at trailing edge
    time + y                ; advance to next leading edge
    jmp x--, m3_bit
m3_last:
    in pins, 1 auto @t      ; sample last MISO bit
    out x, 1                ; bit 7: the transfer goes on
    jmp x 0, m3_word
    time + y
    time + y                ; CS_N high a period after the last trailing edge
    set pins, 0b11 @t       ; CS_N high, SCK high
    time + y                ; CS_N high gap
    jmp m3_word
