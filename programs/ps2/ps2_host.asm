.program ps2_host
; PS/2 host (keyboard, mouse). DATA = in_base = out_base = set_base (pin 2), CLK = DATA + 1
; (pin 3, set_count 2), both in the chip open-drain mask with pull-ups; PIN_MASK: DATA, CLK.
; Timed input channel A on CLK; timed outputs on DATA and CLK. OSR and ISR shift right.
; Rate: .unit 6 (64 ticks = 5 ns at 50 MHz), Y = inhibit duration (>= 100 us; default 105 us =
; 21000 units at 50 MHz, 420 at 1 MHz). The device clocks every bit; the host samples DATA on
; CLK falling edges (channel A events) and, sending, changes DATA after each CLK falling edge.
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
    pau crc_reset
    set x, 8
rbit:
    wait event a
    jmp event_level, rbit   ; wait for CLK falling edge
    in pins, 1              ; data bits and parity
    jmp x--, rbit
    pau crc_feed, 9         ; odd parity: the XOR of data and parity is 1
rstop:
    wait event a
    jmp event_level, rstop
    in pins, 1              ; stop bit
    jmp !pau crc_ok, good
    set x, 1
    or isr, x               ; bit 0: parity error
good:
    push block
    wait 1 in_base 1
    flush a
    jmp idle
send:
    pull block
    mov isr, osr
    pau crc_reset
    pau crc_feed, 16        ; the byte's parity
    time now + 16           ; 4 clocks ahead (on time)
    set pins, 1 @t          ; inhibit: CLK low, DATA released
    time + y                ; +inhibit duration (>= 100 us)
    set pins, 0 @t          ; DATA low (start bit)
    time + 16               ; 4 clocks later: DATA settled
    set pins, 2 @t          ; release CLK: request to send
    time + 16               ; wait past RTS edge delivery before flushing A
    wait until t
    flush a
    set x, 7
tbit:
    wait event a
    jmp event_level, tbit   ; CLK falling edge: next bit while CLK is low
    out pins, 1
    jmp x--, tbit
tpar:
    wait event a
    jmp event_level, tpar
    jmp !pau crc_ok, par0
    set pins, 3             ; parity 1 (even number of ones)
    jmp tstop
par0:
    set pins, 2             ; parity 0
tstop:
    wait event a
    jmp event_level, tstop
    set pins, 3             ; stop bit: release DATA
tack:
    wait event a
    jmp event_level, tack   ; ACK pulse
    mov isr, null
    in pins, 1              ; DATA: 0 = ACK
    push block
    wait 1 in_base 1
    flush a
    jmp idle
