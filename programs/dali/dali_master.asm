.program dali_master
.certify 1
; DALI (IEC 62386-101) bus master through an inverting transceiver: pin out_base high pulls the
; bus low, pin in_base reads the bus inverted; INV makes the PAU work with bus levels.
; Manchester (1 = bus rising mid-bit), half-bit Te = Y << U ticks (default: 1200 baud at 50 MHz,
; U = 7, Y = 41667, 8 ppm; override unit and y for any rate with Te >= 16 clocks).
; Forward frames are placed on the tick grid with zero drift. Backward frames are decoded by the
; PAU (align=edge, H = Te), reading half-bits up to 22 % short or 25 % long (IEC 62386-101
; requires +-20 %) and tolerating slow rising edges and jitter.
; TX FIFO: one forward frame a word (address byte, data byte): start bit 1, 16 bits MSB first,
; then the bus idles high (stop condition).
; RX FIFO: one word per forward frame: 0x0100 | answer for a backward frame starting within
; 33 Te (~13.75 ms) of the forward frame's last bit, 0 for no answer. A backward frame that is not
; start bit + 8 bits (two gear answering at once) raises IRQ 0 and is pushed as far as read.
.unit 7
.y 41667                    ; 1200 baud at 50 MHz (Te = 5333376 ticks = 20833.5 clocks, 8 ppm)
.out_pins 0                 ; TX (timed output)
.set_pins 0 1
.timed_out 0
.in_pins 1                  ; RX (inverted bus)
.tick_a 1
.pau code=manchester inv align=edge
.shift_out left
.shift_in left

    set pins, 0             ; the bus idles high
    set pindirs, 1
    time half y             ; PAU half-bit H = Y << U
.wrap_target
    pull block
    mov isr, osr            ; save forward frame
    set x, 1
    rev osr, x              ; 0x8000: start bit 1 (MSB first)
    set pau_ctl, tx         ; encoder starts from pin: bus high
    out pins, 1             ; start bit
    mov osr, isr            ; restore forward frame
    mov isr, null           ; ISR = 0 if no backward frame arrives
    out pins, 16            ; waits for room: the queue holds 16 bits
    set pau_ctl, 0          ; drain: pin returns to latch (bus high) after the last bit
tx_wait:
    flush a                 ; drop echoed forward-frame edges so ev_a never overruns
    jmp !pau tx_idle, tx_wait
    wait 0 in_base 0        ; bus high again (may rise slowly after a trailing 0 bit)
    flush a
    set pau_ctl, rx         ; armed on idle bus (align=edge)
    time now
    set x, 32               ; 33 Te (~13.75 ms at 1200 baud, covers 5.5..10.5 ms window + start)
ans_wait:
    time + y
    wait 1 pau rx_ready until t
    jmp !timeout, got_start
    jmp x--, ans_wait
    jmp none                ; no answer
got_start:
    in pins, 1              ; start bit (becomes bit 8 -> 0x0100 after 8 data bits)
    set x, 7                ; 8 data bits follow
rbit:
    time now
    time + y
    time + y
    time + y
    time + y                ; 4 Te (2 bit times) for next bit
    wait 1 pau rx_ready until t
    jmp !timeout, take_bit
    jmp short               ; frame ended early
take_bit:
    in pins, 1
    jmp x--, rbit
    time now
    time + y
    time + y
    time + y
    time + y                ; 4 Te: expect stop condition (no 10th bit)
    wait 1 pau rx_ready until t
    jmp !timeout, short     ; extra bit: collision / framing error
    jmp done
short:
    irq 0
done:
    time + y                ; +4 Te idle (total >= 7.4 Te > 5.76 Te = 2.4 ms before next frame)
    time + y
    time + y
    time + y
    wait until t
none:
    set pau_ctl, 0
    push                    ; ISR: 0x0100 | answer, or 0
.wrap
