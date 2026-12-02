.program i2s_in
.certify 1
; I2S input from a codec's ADC, sharing the chip timebase with i2s_out on the peer SM (started by
; the same CTRL write, same .unit and Y = BCLK half-period H).
; Pins: SDIN = 3 (in_base). ISR shifts left.
; Samples SDIN at every BCLK rising edge from T_0 + 5H onward (16 bits left, 16 bits right,
; zero drift; supports H >= 512 ticks = 2 clocks).
; RX FIFO: samples left then right; dropped when full, never stalls.
.in_pins 3                  ; SDIN
.shift_in left
.unit 0
.y 4167                     ; BCLK half-period H (matches i2s_out)

    nop                     ; match i2s_out's 3 setup clocks so time now + y captures
    nop                     ; the exact same T_0 on the same clock
    nop
    time now + y            ; T = T_0
    time + 256ticks         ; +1 clock so wait until t; in pins samples >= s(T) + 512
    time + y                ; T_0 + H
    time + y                ; T_0 + 2H
    time + y                ; T_0 + 3H
    time + y                ; T_0 + 4H
    time + y                ; T_0 + 5H (first left MSB rising edge)
.wrap_target
    wait until t
    in pins, 1              ; sample SDIN after BCLK rising edge
    push iffull noblock     ; every 16 bits, never stalls
    time + y
    time + y                ; next BCLK rising edge (+ 2H)
.wrap
