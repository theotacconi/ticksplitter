.program ps2_host
; PS/2 host (keyboard, mouse). DATA = in_base = out_base = set_base (pin 2), CLK = DATA + 1
; (pin 3, set_count 2), both in the chip open-drain mask with pull-ups; PIN_MASK: DATA, CLK.
; Timed input channel A on CLK; timed outputs on DATA and CLK. OSR and ISR shift right.
; Rate: .unit 6 (64 ticks = 5 ns at 50 MHz), Y = inhibit duration (>= 100 us; default 105 us =
; 21000 units at 50 MHz, 420 at 1 MHz). The device clocks every bit; the host samples DATA on
; CLK falling edges (channel A events) and, sending, changes DATA after each CLK falling edge.
; After every accepted CLK edge and RTS release, edges within Y >> 4 (~6.5 us, a safe fraction
; of the 30 us shortest legal half-period) are ignored so a slow CLK rise crossing the input
; threshold more than once cannot slip a frame.
; RX FIFO, a received frame: bits 15 stop, 14 parity, 13:6 data, 5 start; bit 0 set on a parity
;   error (odd parity, checked with CRC feed: a 1-bit CRC).
; TX FIFO: a byte to send (bits 7:0). RX FIFO then gets bit 15 = the device's ACK (0 = ACK).
.clock 50MHz
.unit 6                  ; 64 ticks = 5 ns at 50 MHz
.y 105us                 ; inhibit duration (>= 100 us)
.set_pins 2 2            ; DATA, CLK
.out_pins 2
.in_pins 2
.tick_a 3                ; CLK events
.timed_out 2, 3
.open_drain 2, 3
.pin_mask 2, 3
.shift_in right
.shift_out right
.crc width=1 poly=1

    set pins, 3             ; release CLK and DATA
    set pindirs, 3
idle:
    jmp !status tx_empty, send
    jmp in_base 1, idle     ; CLK high: nothing
    flush a                 ; drop start bit's falling edge (already delivered)
    in pins, 1              ; CLK low: sample start bit
    mov osr, y
    out null, 4             ; OSR = Y >> 4 (~6.5 us blanking window)
    time now + osr          ; ignore any bounce on start bit's falling edge
    pau crc_reset
    set x, 8
    jmp rbit
rbit_e:
    time event + osr        ; ignore glitches for Y >> 4 after each CLK edge
rbit:
    wait event a after t
    jmp event_level, rbit_e ; wait for CLK falling edge (blank after rising edge)
    in pins, 1              ; data bits and parity
    jmp x--, rbit_e
    pau crc_feed, 9         ; odd parity: the XOR of data and parity is 1
rstop_e:
    time event + osr
rstop:
    wait event a after t
    jmp event_level, rstop_e
    in pins, 1              ; stop bit
    jmp !pau crc_ok, good
    set x, 1
    or isr, x               ; bit 0: parity error
good:
    push block
end_frame:
    time event + osr        ; ignore bounce on stop/ACK falling edge
end_wait:
    wait event a after t    ; wait for final CLK rising edge
    jmp event_level, end_hi
    time event + osr
    jmp end_wait
end_hi:
    time event + osr        ; wait past any slow-rise glitch on final CLK rise
    wait until t
    flush a
    jmp idle
send:
    pull block
    mov isr, osr
    pau crc_reset
    pau crc_feed, 16        ; the byte's parity
    time now + 24           ; 6 clocks ahead (on time)
    set pins, 1 @t          ; inhibit: CLK low, DATA released
    time + y                ; +inhibit duration (>= 100 us)
    set pins, 0 @t          ; DATA low (start bit)
    time + 16               ; 4 clocks later: DATA settled
    set pins, 2 @t          ; release CLK: request to send
    mov x, osr              ; save TX byte while deriving blanking window
    mov isr, y              ; save Y (inhibit duration) across TX
    mov osr, y
    out null, 4             ; OSR = Y >> 4 (~6.5 us)
    mov y, osr              ; Y = blanking window during TX
    mov osr, x              ; restore TX byte
    time + y                ; ignore RTS rising edge and any glitch on it
    flush a                 ; drop any stale idle edges
    set x, 7
    jmp tbit
tbit_e:
    time event + y          ; ignore glitches for Y >> 4 after each CLK edge
tbit:
    wait event a after t
    jmp event_level, tbit_e ; CLK falling edge: next bit while CLK is low
    out pins, 1
    jmp x--, tbit_e
tpar_e:
    time event + y
tpar:
    wait event a after t
    jmp event_level, tpar_e
    jmp !pau crc_ok, par0
    set pins, 3             ; parity 1 (even number of ones)
    jmp tstop_e
par0:
    set pins, 2             ; parity 0
tstop_e:
    time event + y
tstop:
    wait event a after t
    jmp event_level, tstop_e
    set pins, 3             ; stop bit: release DATA
tack_e:
    time event + y
tack:
    wait event a after t
    jmp event_level, tack_e ; ACK pulse
    mov osr, y              ; OSR = blanking window for end_frame
    mov y, isr              ; restore Y (inhibit duration)
    mov isr, null
    in pins, 1              ; DATA: 0 = ACK
    push block
    jmp end_frame
