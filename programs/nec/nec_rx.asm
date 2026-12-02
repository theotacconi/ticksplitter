.program nec_rx
.certify 1
; NEC infrared remote receiver, on the output of an IR receiver module (active low, idle high).
; IR = in_base = tick_a (pin 0). ISR shifts right, push_thresh 16 (autopush).
; Rate: .unit 7 (128 ticks = 10 ns at 50 MHz, 0.5 us at 1 MHz), Y = NEC base unit 562.5 us
; (56250 units at 50 MHz, 1125 at 1 MHz).
; Leader: burst >= 13*Y (7312.5 us; nominal 9 ms), then space < 6*Y (3375 us) for a repeat code
; (nominal 2.25 ms, raises IRQ 0) or >= 6*Y for a 32-bit frame (nominal 4.5 ms). Shorter bursts
; are ignored. Bits are timed falling-to-falling against 3*Y (1687.5 us; 0 = 1125 us, 1 = 2250 us),
; so receiver pulse-width distortion (mark stretching/shortening) cancels out.
; RX FIFO, a frame: two 16-bit words LSB first: address | ~address << 8, command | ~command << 8.
; Every waited edge is level-checked, and rising edges are blanked for ~35 us (Y / 16, a safe
; fraction of the shortest 262.5 us distorted mark/space) while flushing channel A so a slow
; open-collector rise crossing the input threshold twice cannot trigger a repeat or corrupt a bit.
.clock 50MHz
.unit 7                  ; 128 ticks = 10 ns at 50 MHz (0.5 us at 1 MHz)
.y 562.5us               ; NEC base unit (562.5 us)
.in_pins 0
.tick_a 0
.shift_in right
.push_thresh 16
.crc width=1 poly=1

    mov osr, y
    out null, 6             ; OSR = Y >> 6 (~17 at 1 MHz, ~878 at 50 MHz)
    set x, 1
    or osr, x               ; OSR = (Y >> 6) | 1: bit 0 = 1 (`in osr, 1`), loop count for ~35 us
    flush a                 ; drop power-up idle edge
.wrap_target
idle:
    wait event a            ; wait indefinitely for an edge
    jmp event_level, idle_r ; rising edge: blank slow-rise glitches
    time event + y          ; T = E + 13*Y (7312.5 us)
    set x, 11
lead:
    time + y
    jmp x--, lead
    wait event a until t    ; burst ended early?
    jmp timeout, lead_end
    jmp event_level, idle_r ; short burst ended: blank its rising edge and return to idle
    jmp idle
idle_r:
    mov x, osr              ; ~35 us blanking (2 * (Y >> 6) clocks = Y / 16)
idle_blk:
    flush a
    jmp x--, idle_blk
    jmp idle
lead_end:
    wait event a            ; end of leader burst (rising edge)
    jmp event_level, lead_hi
    jmp lead_end
lead_hi:
    mov x, osr              ; blank ~35 us after leader rising edge (preserves E)
lead_blk:
    flush a
    jmp x--, lead_blk
    time event + y          ; T = E + 6*Y (3375 us)
    set x, 4
spc:
    time + y
    jmp x--, spc
spc_e:
    wait event a until t    ; burst started within 3375 us?
    jmp timeout, frame_wait
    jmp event_level, spc_e  ; ignore rising edges
    jmp repeat              ; falling edge within 3375 us -> repeat code
frame_wait:
    wait event a            ; first bit's falling edge
    jmp event_level, fw_r
    pau crc_reset           ; CRC = 0 (first 16-bit word)
    mov isr, null
    jmp bit
fw_r:
    mov x, osr
fw_blk:
    flush a
    jmp x--, fw_blk
    jmp frame_wait
bit:                        ; E = falling edge of current bit
    time event + y
    time + y
    time + y                ; T = E + 3*Y (1687.5 us)
b_edge:
    wait event a until t
    jmp timeout, bit1       ; no falling edge within 1687.5 us -> 1
    jmp event_level, b_rise ; rising edge (end of mark): blank without touching T
    in null, 1              ; 0 bit (E is already the next bit's falling edge)
    jmp !isr_full, bit
    jmp word_done
b_rise:
    mov x, osr              ; ~35 us blanking, flushing ev_a, preserving T = E + 3*Y
b_blk:
    flush a
    jmp x--, b_blk
    jmp b_edge
bit1:
    in osr, 1               ; 1 bit (OSR bit 0 == 1)
b_next:
    wait event a            ; wait for next bit's falling edge
    jmp event_level, bn_r
    jmp !isr_full, bit
    jmp word_done
bn_r:
    mov x, osr
bn_blk:
    flush a
    jmp x--, bn_blk
    jmp b_next
word_done:
    push block              ; push 16-bit word (clears ISR and isr_count)
    jmp !pau crc_ok, idle   ; second word done -> idle (E is trailing burst's falling edge)
    in osr, 1               ; flip 1-bit CRC to 1 for second word
    pau crc_feed, 1
    mov isr, null
    jmp bit
repeat:
    irq 0
.wrap
