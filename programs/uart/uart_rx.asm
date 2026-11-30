.program uart_rx
; UART receiver, 8N1, LSB first, with framing check. Pin: in_base = tick_a (RX).
; X = bit duration, Y = half-bit duration, in 2^U ticks (default: 115200 baud at 50 MHz,
; U = 1, X = 55556, Y = 27778). Override unit / x / y for any rate (minimum bit >= 8 clocks).
; Tolerates +-3 % baud error and +-1/16 bit edge jitter back to back: each frame anchors T to
; its start bit's exact tick instant E and samples every data bit and the stop bit at its centre.
; RX FIFO: one byte per word, bits 15:8 (ISR shifts right). A frame with a low stop bit is
; dropped and raises IRQ 0. A falling edge whose line is high again at the start bit's middle
; is a glitch: ignored.
.unit 1
.x 55556                 ; 115200 baud at 50 MHz
.y 27778
.in_pins 3               ; RX
.tick_a 3
.push_thresh 8

    wait 1 in_base 0     ; an idle line first: a low line at start is not a start bit
    flush a
.wrap_target
start:
    wait event a         ; wait indefinitely for an edge (no 167 ms wrap)
    jmp event_level, start          ; ignore rising edges
    time event + y                  ; middle of start bit (E + 0.5 bit)
    time + 256ticks                 ; +1 clock so jmp reads gpio_in of E + 0.5 bit
    wait until t
    jmp in_base 0, false_start      ; high again: a glitch, not a start bit
    time - 256ticks
bit:
    time + x                        ; middle of next data bit
    in pins, 1 @t                   ; sample bit centre
    flush a                         ; drop data edge so channel A never overruns
    jmp !isr_full, bit              ; loop until 8 bits shifted (ISR[15:8])
    time + x                        ; middle of stop bit (E + 9.5 bit)
    time + 256ticks                 ; +1 clock so jmp reads gpio_in of E + 9.5 bit
    wait until t
    jmp in_base 0, good             ; stop bit high?
    mov isr, null                   ; framing error: drop byte
    irq 0
    wait 1 in_base 0                ; wait until line is idle again
    flush a
    jmp start
good:
    push noblock
.wrap
false_start:
    flush a
    jmp start
