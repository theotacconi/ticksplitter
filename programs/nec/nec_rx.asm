.program nec_rx
; NEC infrared remote receiver, on the output of an IR receiver module (active low, idle high).
; IR = in_base = tick_a (pin 0). ISR shifts right, push_thresh 16 (autopush).
; Rate: .unit 7 (128 ticks = 10 ns at 50 MHz, 0.5 us at 1 MHz), Y = NEC base unit 562.5 us
; (56250 units at 50 MHz, 1125 at 1 MHz).
; Leader: burst >= 13*Y (7312.5 us; nominal 9 ms), then space < 6*Y (3375 us) for a repeat code
; (nominal 2.25 ms, raises IRQ 0) or >= 6*Y for a 32-bit frame (nominal 4.5 ms). Shorter bursts
; are ignored. Bits are timed falling-to-falling against 3*Y (1687.5 us; 0 = 1125 us, 1 = 2250 us),
; so receiver pulse-width distortion (mark stretching/shortening) cancels out.
; RX FIFO, a frame: two 16-bit words LSB first: address | ~address << 8, command | ~command << 8.
.clock 50MHz
.unit 7                  ; 128 ticks = 10 ns at 50 MHz (0.5 us at 1 MHz)
.y 562.5us               ; NEC base unit (562.5 us)
.in_pins 0
.tick_a 0
.shift_in right
.push_thresh 16

    mov osr, null
    not osr                 ; OSR = 0xFFFF (`in osr, 1` shifts a 1)
.wrap_target
idle:
    wait event a            ; wait indefinitely for an edge
    jmp event_level, idle   ; ignore rising edges
    time event + y          ; T = E + 13*Y (7312.5 us)
    set x, 11
lead:
    time + y
    jmp x--, lead
    wait event a until t    ; burst ended early?
    jmp !timeout, idle      ; yes -> short glitch, ignore
    wait event a            ; end of leader burst (rising edge)
    time event + y          ; T = E + 6*Y (3375 us)
    set x, 4
spc:
    time + y
    jmp x--, spc
    wait event a until t    ; burst started within 3375 us?
    jmp !timeout, repeat    ; yes -> repeat code
    wait event a            ; first bit's falling edge
    set x, 31
bit:                        ; E = falling edge of current bit
    time event + y
    time + y
    time + y                ; T = E + 3*Y (1687.5 us)
b_edge:
    wait event a until t
    jmp timeout, bit1       ; no falling edge within 1687.5 us -> 1
    jmp event_level, b_edge ; ignore rising edge (end of 562.5 us mark)
    in null, 1 auto         ; 0 bit (E is already the next bit's falling edge)
    jmp x--, bit
    jmp idle                ; 32nd bit done (E is the trailing burst's falling edge)
bit1:
    in osr, 1 auto          ; 1 bit
b_next:
    wait event a            ; wait for next bit's falling edge
    jmp event_level, b_next
    jmp x--, bit
    jmp idle
repeat:
    irq 0
.wrap
