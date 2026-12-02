.program i2s_out
.certify 1
; I2S master, 16-bit stereo, Philips format: BCLK, LRCLK (low = left) and SDOUT to a codec's DAC;
; i2s_in on a second SM reads the ADC on the shared timebase; i2s_duplex.asm does both on one.
; Pins: SDOUT = 0 (out_base), BCLK = 1 (set_base), LRCLK = 2 (set_base + 1). PIN_MASK: 0, 1, 2.
; Timed outputs on BCLK and LRCLK place every clock and frame edge to a tick.
; Parameters: .unit 0 (1 tick = 78.125 ps at 50 MHz), Y = BCLK half-period H in ticks (default
;   4167 ticks -> 48 kHz stereo at 50 MHz, 80 ppm; supports H >= 768 ticks / 3 clocks).
; TX FIFO: samples left then right, one word each. Never stalls: an empty FIFO sends 0 (silence)
; while BCLK and LRCLK keep running without drift.
.out_pins 0                 ; SDOUT
.set_pins 1 2               ; bit 0 = BCLK, bit 1 = LRCLK
.pin_mask 0, 1, 2
.timed_out 1, 2             ; tick-exact BCLK and LRCLK
.shift_out left
.pull_thresh 15             ; !osre: 15 bits out, LSB comes after the loop
.unit 0
.y 4167                     ; BCLK half-period H (48 kHz stereo at 50 MHz: 80 ppm)

    set x, 7
    mov pindirs, x          ; SDOUT, BCLK, LRCLK outputs
    set x, 0                ; silence word when TX FIFO is empty
    time now + y            ; T = T_0 (exact shared origin with i2s_in)
    set pins, 0b10 @t       ; LRCLK high, BCLK low: end of dummy right word
    time + y
    set pins, 0b11 @t       ; BCLK high (codec records LRCLK = 1)
    time + y
    set pins, 0b00 @t       ; LRCLK low, BCLK low (left next)
    time + y
.wrap_target
    pull noblock            ; left sample (or X = 0 silence)
    set pins, 0b01 @t       ; BCLK high (codec sees LRCLK 1->0, arms left)
    time + y
left:
    out pins, 1 @t          ; data changes on BCLK falling edge
    set pins, 0b00 @t
    time + y
    set pins, 0b01 @t       ; BCLK rising edge: codec samples SDOUT
    time + y
    jmp !osre, left
    out pins, 1 @t          ; left LSB; LRCLK rises one BCLK before right MSB
    set pins, 0b10 @t
    time + y
    pull noblock            ; right sample (or X = 0 silence)
    set pins, 0b11 @t       ; codec samples left LSB, sees LRCLK 0->1, arms right
    time + y
right:
    out pins, 1 @t
    set pins, 0b10 @t
    time + y
    set pins, 0b11 @t
    time + y
    jmp !osre, right
    out pins, 1 @t          ; right LSB; LRCLK falls one BCLK before left MSB
    set pins, 0b00 @t
    time + y
.wrap
