; am230x: the host side of an AM2302 (DHT22) reading, on pin 0 (SDA, open drain).
;
; One word from the host (value ignored) starts a reading: SDA low for 2.05 ms, then released.
; Channel A timestamps every edge of SDA; each data bit is the length of its high phase,
; rising edge to falling edge, measured with `time x`. With a unit of 2^15 ticks (128 clocks,
; 2.56 us at 50 MHz), X = high time in units: a 0 (22..30 us) gives 8..11, a 1 (68..75 us)
; gives 26..29, so bit 4 of X is the data bit (threshold 16 units = 40.96 us).
; Out: three words, humidity (16 bits), temperature (16 bits), checksum (bits 7..0).

.program am230x
.clock 50MHz
.unit 15                    ; a unit is 32768 ticks = 128 clocks = 2.56 us
.set_pins 0 1               ; SDA
.in_pins 0
.pin_mask 0
.open_drain 0               ; only pull low or release
.tick_a 0                   ; channel A timestamps SDA's edges
.shift_in left              ; MSB first
.push_thresh 16

    set pins, 1             ; released (the pull-up holds it high)
    set pindirs, 1          ; level is already 1: the pin stays released
.wrap_target
    pull block              ; a request from the host (its value is ignored)
    mov isr, null           ; ISR empty, count 0
    set pins, 0             ; start signal: SDA low
    time now + 400          ; 400 + 400 units = 2.048 ms
    time + 400
    wait until t
    flush a                 ; drop the edges of before (our own falling edge, a last release)
    set pins, 1             ; release
    time now + 4            ; 10.24 us: our release edge is in channel A's queue by then,
    wait until t            ; and the sensor answers 20 us after the release at the earliest
    flush a                 ; drop our release edge
    wait event a            ; sensor pulls low (response, 80 us)
    wait event a            ; sensor releases (80 us high)
    wait event a            ; low of the first bit
    set y, 39               ; 40 bits
bit:
    wait event a            ; rising edge: the bit's high phase starts
    time event + 0          ; T = its instant
    wait event a            ; falling edge: it ends (next bit's low, or the end low)
    time x                  ; X = high time in units
    jmp x 4, one
    in null, 1 auto         ; a 0
    jmp y--, bit
    jmp done
one:
    set x, 1
    in x, 1 auto            ; a 1
    jmp y--, bit
done:
    push                    ; the last 8 bits: the checksum, in bits 7..0
    wait event a            ; the sensor's last release (after its 50 us end low): only then
                            ; may a next request pull SDA again
.wrap
