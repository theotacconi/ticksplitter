.program swd
; SWD host (ARM ADIv5) with timed SWCLK and SWDIO edges.
; Pins: SWCLK = 0 (set_base), SWDIO = 1 (out_base, in_base). PIN_MASK: SWCLK, SWDIO.
; Timed outputs on SWCLK and SWDIO place every edge to a tick. ISR and OSR shift right (LSB first).
; Rate: .unit 4 (1.25 ns/unit), half-period 312.5 ns = 4000 ticks (1.6 MHz SWCLK at 50 MHz, exact
;   0 ppm); overriding .unit scales the rate by 2^(4 - U) (e.g. unit=5 -> 800 kHz).
; TX FIFO: request byte (bits 7:0: start, APnDP, RnW, A2, A3, parity, stop, park); for a write,
;   then the data (2 words, LSB first). Even parity is computed on chip via 1-bit PAU CRC feed.
; RX FIFO: ACK (bits 15:13, OK = 0b001); for a read with ACK OK, data (2 words) and parity (bit 15).
; After a WAIT / FAULT ACK the data phase is skipped (write data is drained from TX FIFO).
.set_pins 0 1               ; SWCLK
.out_pins 1                 ; SWDIO
.in_pins 1                  ; SWDIO
.pin_mask 0, 1
.timed_out 0, 1             ; tick-exact SWCLK and SWDIO
.crc width=1 poly=1
.unit 4                     ; 16 ticks = 1.25 ns/unit at 50 MHz

    set x, 3
    mov pindirs, x          ; SWCLK, SWDIO outputs
    set pins, 0             ; SWCLK idle low
.wrap_target
    pull block
    mov y, osr              ; save request (bit 2 = RnW)
    time at least now + 80ns ; >= 4 clocks ahead after idle; back-to-back keeps exact T
    set x, 7
req:
    out pins, 1 @t          ; SWDIO bit at falling edge
    time + 312.5ns          ; rising edge
    set pins, 1 @t          ; SWCLK high: target samples SWDIO
    time + 312.5ns          ; next falling edge
    set pins, 0 @t          ; SWCLK low
    jmp x--, req
    mov osr, null
    out pindirs, 1 @t       ; turnaround: release SWDIO
    time + 312.5ns
    set pins, 1 @t          ; turnaround rising edge
    time + 312.5ns
    set pins, 0 @t
    set x, 2
ack:
    time + 312.5ns          ; ACK rising edge
    set pins, 1 @t
    time + 312.5ns          ; schedule falling edge ahead
    set pins, 0 @t
    time - 312.5ns          ; back to rising edge
    in pins, 1 @t           ; sample ACK bit
    time + 312.5ns          ; advance to falling edge
    jmp x--, ack
    mov x, isr
    push
    jmp !x 13, fail         ; ACK bit 0 = 0: WAIT or FAULT
    jmp y 2, read
    time + 312.5ns          ; write turnaround
    set pins, 1 @t
    time + 312.5ns
    set pins, 0 @t
    set x, 1
    mov osr, x
    time + 1.25ns           ; drive SWDIO from the clock edge after its level is placed
    out pindirs, 1 @t       ;   (never with it: the level comes through its line)
    time - 1.25ns
    pau crc_reset           ; X is 1 (2 data words)
word:
    pull block
    mov isr, osr
    pau crc_feed, 16        ; feed word into even parity
    set y, 15
wr:
    out pins, 1 @t
    time + 312.5ns
    set pins, 1 @t
    time + 312.5ns
    set pins, 0 @t
    jmp y--, wr
    jmp x--, word
    mov osr, null           ; even parity = 0
    jmp pau crc_ok, par_out
    set x, 1
    mov osr, x              ; odd parity = 1
par_out:
    out pins, 1 @t          ; write parity bit
    time + 312.5ns
    set pins, 1 @t
    time + 312.5ns
    set pins, 0 @t
    mov isr, null           ; drop the copy
    jmp idle
read:
    set x, 31
rd:
    time + 312.5ns          ; data rising edge
    set pins, 1 @t
    time + 312.5ns
    set pins, 0 @t
    time - 312.5ns
    in pins, 1 auto @t      ; sample data bit, pushed every 16 bits
    time + 312.5ns
    jmp x--, rd
    time + 312.5ns          ; read parity rising edge
    set pins, 1 @t
    time + 312.5ns
    set pins, 0 @t
    time - 312.5ns
    in pins, 1 @t           ; sample parity bit
    push
    time + 312.5ns          ; advance to falling edge
    time + 312.5ns          ; turnaround rising edge
    set pins, 1 @t
    time + 312.5ns
    set pins, 0 @t
    set x, 1
    mov osr, x
    time + 1.25ns           ; drive SWDIO from the clock edge after its level is placed
    out pindirs, 1 @t       ;   (never with it: the level comes through its line)
    time - 1.25ns
idle:
    mov osr, null
    out pins, 1 @t          ; one idle cycle, SWDIO low
    time + 312.5ns
    set pins, 1 @t
    time + 312.5ns
    set pins, 0 @t
.wrap
fail:
    time + 312.5ns          ; turnaround
    set pins, 1 @t
    time + 312.5ns
    set pins, 0 @t
    set x, 1
    mov osr, x
    time + 1.25ns           ; drive SWDIO from the clock edge after its level is placed
    out pindirs, 1 @t       ;   (never with it: the level comes through its line)
    time - 1.25ns
    jmp y 2, idle
    pull block              ; drop write data
    pull block
    jmp idle
