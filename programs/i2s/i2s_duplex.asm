.program i2s_duplex
.certify 2
; I2S master, full duplex on one SM: 16-bit stereo, Philips format, BCLK and LRCLK (low = left)
; to a codec, SDOUT to its DAC and SDIN from its ADC. Every bit is one instant on the timeline:
; the program places SDOUT and BCLK's falling edge at it, BCLK's rising edge half a period later,
; and samples SDIN there, so sending and receiving need no second state machine.
; Pins: SDOUT = 0 (out_base), BCLK = 1 (set_base), LRCLK = 2 (set_base + 1), SDIN = 3 (in_base).
; PIN_MASK: 0, 1, 2. Timed outputs on BCLK and LRCLK place every clock and frame edge to a tick.
; Parameters: .unit 0, Y = BCLK half-period H in ticks (default 4167 ticks -> 48 kHz stereo at
; 50 MHz, 80 ppm; H >= 2304 ticks / 9 clocks: below, timed writes issue late, measured).
; TX FIFO: samples left then right, one word each; an empty FIFO sends 0 (silence) while BCLK and
; LRCLK keep running without drift. RX FIFO: samples left then right; dropped when full, never
; stalls.
.out_pins 0                 ; SDOUT
.set_pins 1 2               ; bit 0 = BCLK, bit 1 = LRCLK
.in_pins 3                  ; SDIN
.pin_mask 0, 1, 2
.timed_out 1, 2             ; tick-exact BCLK and LRCLK
.shift_out left
.shift_in left
.pull_thresh 15             ; !osre: 15 bits out, LSB comes after the loop
.unit 0
.y 4167                     ; BCLK half-period H (48 kHz stereo at 50 MHz: 80 ppm)

    set x, 7
    mov pindirs, x          ; SDOUT, BCLK, LRCLK outputs
    set x, 0                ; silence word when TX FIFO is empty
    time now + y
    set pins, 0b10 @t       ; LRCLK high, BCLK low: end of a dummy right word
    time + y
    set pins, 0b11 @t       ; BCLK high (codec records LRCLK = 1)
    time + y
    set pins, 0b00 @t       ; LRCLK low, BCLK low (left next)
    time + y
    set pins, 0b01 @t       ; BCLK high: the codec sees LRCLK 1->0, arms left
    time + y
.wrap_target
    pull noblock            ; left sample (or X = 0: silence)
left:
    out pins, 1 @t          ; data changes on BCLK's falling edge
    set pins, 0b00 @t
    time + y
    set pins, 0b01 @t       ; BCLK's rising edge: the codec samples SDOUT,
    in pins, 1 @t           ; we sample SDIN
    push iffull noblock
    time + y
    jmp !osre, left
    out pins, 1 @t          ; left LSB; LRCLK rises one BCLK before right MSB
    set pins, 0b10 @t
    time + y
    pull noblock            ; right sample (or X = 0: silence)
    set pins, 0b11 @t
    in pins, 1 @t           ; left LSB in
    push iffull noblock
    time + y
right:
    out pins, 1 @t
    set pins, 0b10 @t
    time + y
    set pins, 0b11 @t
    in pins, 1 @t
    push iffull noblock
    time + y
    jmp !osre, right
    out pins, 1 @t          ; right LSB; LRCLK falls one BCLK before left MSB
    set pins, 0b00 @t
    time + y
    set pins, 0b01 @t       ; the codec samples right LSB and arms left
    in pins, 1 @t           ; right LSB in
    push iffull noblock
    time + y
.wrap
