.program mil1553_bc
; MIL-STD-1553B bus controller on a bus transceiver: TX = pin 0, TXB = pin 1 (complement),
; TXINH = pin 2 (high: transmitter off), RX = pin 3 (bus, high on positive half).
; 1 Mbit/s Manchester II at 50 MHz (.unit 8: 20 ns = 1 clock; half-bit 500 ns, sync 1500 + 1500 ns,
; 0 ppm). Every transmitted edge (sync, 16 data bits, odd parity, TXINH) is timed on cursor T
; (TX, TXB on timed outputs) with zero drift across back-to-back words; TX parity uses a 1-bit CRC.
; Receiving uses channel A events on RX to find each sync's midpoint (14 us no-response timeout;
; a word not following the one before back to back ends the message)
; and arms the PAU's Manchester decoder (INV: 1553's 1 falls mid-bit, baud=1000000) 1.75 us after
; it, checking odd parity with the 1-bit CRC.
; Promises: RT +-1 % rate (measured +-5 %), +-100 ns zero-crossing jitter, 4..12 us response time,
; 1..32 words back to back, zero late writes and zero event overruns.
; TX FIFO, a message: words to send - 1, command word, data words, then words to receive - 1.
; RX FIFO: per received word, the word then STATUS (bit 12: odd parity); at the end Y: 0xFFFF
; when every word came, else words missing - 1.
.clock 50MHz
.unit 8                         ; 256 ticks = 20 ns = 1 clock
.set_pins 0 3                   ; TX, TXB, TXINH
.timed_out 0, 1                 ; TX, TXB exact to a tick
.in_pins 3
.tick_a 3
.pin_mask 0, 1, 2
.shift_out left
.shift_in left
.pull_thresh 16
.pau code=manchester inv baud=1000000
.crc width=1 poly=1 res=1       ; CRC == CRC_RES: XOR of bits is 1 (odd parity)

    set pins, 4                 ; transmitter off (TXINH high)
    set pindirs, 7
msg:
    pull block
    mov y, osr                  ; words to send - 1
    pull block                  ; command word
    time now + 80ns             ; 4 clocks ahead (T aligned to clock grid)
    set pins, 1 @t              ; command sync: high 1.5 bits
    pau crc_reset
    time + 1500ns
    set pins, 2 @t              ; low 1.5 bits
    time + 1500ns
bit:
    out x, 1
    flush a                     ; drop echoed bus edges during TX
    jmp !x, zero
    set pins, 1 @t              ; 1: high then low
    time + 500ns
    set pins, 2 @t
    jmp tail
zero:
    set pins, 2 @t              ; 0: low then high
    time + 500ns
    set pins, 1 @t
tail:
    in x, 1
    pau crc_feed, 1
    time + 500ns
    jmp !osre, bit
    mov osr, status             ; bit 12 = pau crc_ok (1 when data XOR is 1 -> parity 0)
    out null, 3
    out x, 1
    jmp !x, pone
    set pins, 2 @t              ; parity 0: low then high
    time + 500ns
    set pins, 1 @t
    jmp pdone
pone:
    set pins, 1 @t              ; parity 1: high then low
    time + 500ns
    set pins, 2 @t
pdone:
    flush a
    time + 500ns                ; exact end of parity bit (20.0 us from word start)
    jmp y--, more
    set pins, 4 @t              ; transmitter off at exact end of parity bit
    pull block
    mov y, osr                  ; words to receive - 1
    flush a
    time - 500ns                ; mid-parity: flush echoed edges before TX ends
    wait until t
    flush a
    time + 600ns                ; 5 clocks past TX end: last echoed RX edge delivered
    wait until t
    flush a
    time + 6900ns               ; 14 us total from TX end (100 + 6900 + 7000 ns)
    time + 7000ns
wait_rt:
    wait event a until t
    jmp timeout, done
    jmp !event_level, wait_rt   ; rising edge: start of status sync
    wait event a                ; falling edge: middle of status sync
    jmp word
more:
    pull block                  ; next data word, back to back
    set pins, 2 @t              ; data sync: low 1.5 bits
    pau crc_reset
    flush a
    time + 1500ns
    set pins, 1 @t              ; high 1.5 bits
    flush a
    time + 1500ns
    jmp bit
next:
    time + 7000ns               ; the next word's sync midpoint is due at E + 20 us: wait to
    time + 7000ns               ;   E + 22.74 us (words come back to back), then stop
    time + 7000ns
dword:
    wait event a until t
    jmp timeout, done           ; fewer words than expected (a status word alone, say)
    jmp !event_level, dword     ; rising edge: middle of data sync
word:
    time event + 1740ns         ; E + 87 clocks -> set pau_ctl at E + 89 (horizon = E + 1.75 us)
    pau crc_reset
    wait until t
    flush a
    set pau_ctl, rx|crc
    in pins, 16
    push block
    in pins, 1                  ; parity bit
    set pau_ctl, 0
    mov isr, status
    push block
    jmp y--, next
done:
    mov isr, y
    push block
    jmp msg
