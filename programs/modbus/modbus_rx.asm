.program modbus_rx
.certify 1
; Modbus RTU receiver: 11-bit characters (start, 8 data bits LSB first, 2 stop bits: RTU without
; parity), a frame ends after 2.86 characters of silence, CRC-16/MODBUS checked on the chip. The
; next frame may start 3.5 characters after the last (the least Modbus allows), from a
; transmitter up to 2 % fast or slow with +-1/16 bit jitter; characters inside a frame up to 1.5
; characters apart.
; Pin: in_base = tick_a (0, RX).
; Y = half-bit duration in 2^U ticks (default: 9600 baud at 50 MHz, U = 4, Y = 41667, 8 ppm).
; Override unit and y for any rate (minimum bit >= 16 clocks).
; RX FIFO: each byte in bits 15:8 (low byte 0), then 0x0001 after a frame with a good CRC,
; 0x0003 after one with a bad CRC. A low stop bit raises IRQ 0. A bus monitor; modbus_slave.asm
; is the same receiver with the reply after it.
.unit 4
.y 41667                    ; 9600 baud at 50 MHz (half-bit = 666672 ticks, 8 ppm)
.in_pins 0                  ; RX
.tick_a 0
.crc width=16 poly=0x8005 init=ones     ; bits LSB first: CRC-16/MODBUS, 0 after a good CRC

    wait 1 in_base 0        ; an idle line first
    flush a
.wrap_target
    pau crc_reset
first:
    wait event a            ; first start bit of a frame: wait indefinitely (no 167 ms wrap)
    jmp !event_level, got_start
    jmp first
got_start:
    time event + y          ; E + 0.5 bit (middle of start bit)
    time + 256ticks         ; +1 clock so wait until t; in pins samples >= s(T) + 512
    mov isr, null
    set x, 7                ; 8 data bits
bit:
    time + y
    time + y                ; middle of next data bit (E + 1.5 .. E + 8.5)
    wait until t
    in pins, 1              ; sample bit centre
    flush a                 ; drop data edge so ev_a never overruns
    jmp x--, bit
    pau crc_feed 8          ; feed the 8 bits (LSB first) into CRC16
    push                    ; push byte in bits 15:8 (clears ISR)
    time + y
    time + y                ; middle of first stop bit (E + 9.5)
    wait until t
    in pins, 1              ; sample stop bit -> ISR[15]
    time - 256ticks
    mov x, isr
    mov isr, null
    jmp x--, next           ; non-zero (stop bit 1): good
    irq 0                   ; framing error (stop bit 0)
    wait 1 in_base 0
    flush a
    time now
next:
    set x, 32               ; 33 bits after E + 9.5 = 31.5 bits (2.86 chars) after char end
wait_start:
    time + y
    time + y                ; advance deadline by 1 bit
ev_loop:
    wait event a until t    ; next edge, or 1 bit of silence elapsed
    jmp timeout, sil_step
    jmp !event_level, got_start     ; falling edge -> next character's start bit
    jmp ev_loop             ; rising edge (e.g. bit 7 -> stop): ignore, keep deadline
sil_step:
    jmp x--, wait_start
    set x, 1
    jmp pau crc_ok, mark
    set x, 3
mark:
    mov isr, x
    push
.wrap
