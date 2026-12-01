.program spi_log
; Two protocols on one SM by scheduling: an SPI master (mode 0, 8 bits per word, MSB first, CS_N
; framing each word) that logs every byte it reads on a UART (8N1, LSB first) through the PAU.
; The SPI edges are timed writes; the PAU sends the log with its own bit clock, so the UART keeps
; exact bit timing while the program is already on the next word.
; Pins: UART TX = 0 (out_base, PAU TX, timed output), SCK = 1 (set_base, timed output), MOSI = 2,
;   CS_N = 3, MISO = 4 (in_base). TX is the PAU's alone: a timed write to it would share its placer
;   (agents/KNOWLEDGE.md, hazards).
; Parameters: Y = SCK half-period H in ticks (default 2560: 2.5 MHz SCK at 50 MHz, exact; H >= 2304
;   ticks, 9 clocks: a sample of MISO comes 2 to 3 clocks after its edge, and the next bit's MOSI
;   is chosen by a branch); the PAU half-bit sets the UART rate (default 1 Mbaud at 50 MHz).
; TX FIFO: SPI byte in bits 15:8. RX FIFO: the byte read, bits 7:0, as it goes to the log.
; The PAU's 16-bit queue holds a frame while the next word runs; a log slower than that stalls
; the program at OUT PINS until there is room, spacing the words.
.out_pins 0                 ; UART TX (PAU)
.set_pins 1 3               ; bit 0 = SCK, bit 1 = MOSI, bit 2 = CS_N
.in_pins 4                  ; MISO
.pin_mask 0, 1, 2, 3
.timed_out 0, 1             ; tick-exact UART TX and SCK
.shift_in left
.shift_out left
.pull_thresh 8
.unit 0
.y 2560                     ; 200 ns half-period -> 2.5 MHz SCK at 50 MHz (exact)
.pau code=nrz baud=1000000

    set x, 0b1001
    mov pins, x             ; TX idle high, CS_N high, SCK low
    set x, 15
    mov pindirs, x          ; UART TX, SCK, MOSI, CS_N outputs
    set pau_ctl, tx         ; the PAU drives TX from its level, 1
.wrap_target
    pull block
    time at least now + y   ; after idle: H ahead; back to back: keep T
bit:
    out x, 1
    jmp x 0, one
    set pins, 0b000 @t      ; CS_N low, MOSI 0, SCK falls
    time + y
    set pins, 0b001 @t      ; SCK rises: the target samples MOSI
    jmp sample
one:
    set pins, 0b010 @t      ; CS_N low, MOSI 1, SCK falls
    time + y
    set pins, 0b011 @t
sample:
    in pins, 1 @t           ; MISO as SCK rises
    time + y
    jmp !osre, bit
    set pins, 0b000 @t      ; SCK low after the last bit
    time + y
    set pins, 0b100 @t      ; CS_N high one half-period later
    time + y                ; CS_N high gap
    mov osr, null
    out pins, 1             ; the log's start bit
    rev osr, isr            ; the byte, LSB first (bit 15) for OUT
    out pins, 8
    xnor osr, osr
    out pins, 1             ; stop bit
    push                    ; and the byte to the host
.wrap
