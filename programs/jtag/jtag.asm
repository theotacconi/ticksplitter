.program jtag
; JTAG (IEEE 1149.1) cycle engine: the host walks the TAP; every TCK cycle shifts out TDI and TMS
; from the TX FIFO and returns TDO in the RX FIFO.
; Pins: TDI = 0 (out_base), TMS = 1 (out_base + 1), TCK = 2 (set_base, timed output), TDO = 3
;   (in_base). PIN_MASK: TDI, TMS, TCK. ISR and OSR shift right.
; Parameters: .unit 4 (1.25 ns/unit), X = TCK half-period H in units (default 250 ns = 200 units =
;   3200 ticks = 2 MHz TCK at 50 MHz, exact 0 ppm; H >= 10 clocks keeps zero gap across 8-cycle
;   word boundaries, and H >= 5 clocks runs without late writes).
; TX FIFO: 8 cycles per word, cycle k in bits 2k (TDI) and 2k + 1 (TMS).
; RX FIFO: 8 TDO bits in bits 15:8 (cycle 0 in bit 8).
.out_pins 0                 ; TDI, TMS
.set_pins 2 1               ; TCK
.in_pins 3                  ; TDO
.pin_mask 0, 1, 2
.timed_out 2                ; tick-exact TCK
.push_thresh 8
.unit 4                     ; 16 ticks = 1.25 ns/unit at 50 MHz
.x 250ns                    ; TCK half-period H = 3200 ticks (2 MHz exact)

    set y, 7
    mov pindirs, y          ; TDI, TMS, TCK outputs
    set pins, 0             ; TCK idle low
word:
    pull block              ; 8 cycles in OSR
    jmp !status passed, bt_back
    time now + 200ns        ; after idle: 10 clocks ahead
bt_back:
    time at least now + 60ns ; back-to-back: keep exact T (>= 3 clocks ahead)
    out pins, 2 @t          ; cycle 0 TDI/TMS while TCK is low
    set y, 7
cycle:
    time + x                ; T = rising edge
    set pins, 1 @t          ; TCK high: target samples TDI, TMS
    time + x                ; T = falling edge
    set pins, 0 @t          ; TCK low: target updates TDO
    jmp !y, last            ; cycle 7: next TDI/TMS comes from next word
    out pins, 2 @t          ; next cycle TDI/TMS at falling edge
last:
    time - x                ; back to rising edge
    in pins, 1 auto @t      ; sample TDO at rising edge (updated on previous fall)
    time + x                ; advance to falling edge
    jmp y--, cycle
    jmp word
