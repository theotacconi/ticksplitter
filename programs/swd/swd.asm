.program swd
; SWD host (ARM ADIv5) with timed SWCLK and SWDIO edges.
; Pins: SWCLK = 0 (set_base), SWDIO = 1 (out_base, in_base). PIN_MASK: SWCLK, SWDIO.
; Timed outputs on SWCLK and SWDIO place every edge to a tick. ISR and OSR shift right (LSB first).
; Rate: .unit 4 (1.25 ns/unit), half-period 312.5 ns = 4000 ticks (1.6 MHz SWCLK at 50 MHz, exact
;   0 ppm); overriding .unit scales the rate by 2^(4 - U) for U >= 4 (unit=5 -> 800 kHz). Not
;   faster: at U = 3 the read's first SWCLK edge after the ACK is placed late.
; TX FIFO: request byte (bits 7:0: start, APnDP, RnW, A2, A3, parity, stop, park); for a write,
;   then the data (2 words, LSB first). Even parity is computed on chip via 1-bit PAU CRC feed.
; RX FIFO: ACK (bits 15:13, OK = 0b001); for a read with ACK OK, data (2 words) and parity (bit 15).
; After a WAIT / FAULT ACK, or any ACK but OK (0b111: nothing answered), the data phase is
; skipped (write data is drained from TX FIFO).
; A TX word with bit 0 clear is a raw sequence: N - 1 in bits 15:8, then N words of SWDIO bits
; sent LSB first, one a cycle: the line reset (50 or more 1s, then idle 0s), the JTAG-to-SWD
; switch (0xE79E between two line resets), a dormant wake-up. RX FIFO: nothing.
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
top:
    pull block
    mov y, osr              ; save request (bit 2 = RnW)
    jmp !y 0, raw           ; no start bit: a raw sequence
    set x, 7
    time at least now + 120ns ; >= 6 clocks ahead after idle; back-to-back keeps exact T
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
    push                    ; the ACK in bits 15:13
    mov isr, x
    in null, 13             ; ... and in X's bits 2:0
    mov x, isr
    mov isr, null
    jmp x--, ack_set        ; OK is 0b001 only: WAIT, FAULT and 0b111 (no target answering,
    jmp fail                ;   the pull-up) skip the data phase
ack_set:
    jmp x--, fail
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
raw:                        ; N - 1 in bits 15:8, then N words of SWDIO bits, LSB first
    out null, 8
    out x, 8
rword:
    pull block
    set y, 15
    time at least now + 120ns
rbit:
    out pins, 1 @t
    time + 312.5ns
    set pins, 1 @t
    time + 312.5ns
    set pins, 0 @t
    jmp y--, rbit
    jmp x--, rword
    jmp top
