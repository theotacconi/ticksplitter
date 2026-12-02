.program logic_analyzer
.certify 1
; Logic analyzer with a trigger the host picks at run time: any condition of ISA.md (a pin, an
; in_base pin, an IRQ flag, a bit of X or Y, an SM or PAU status; inverted with bit 7), taken
; when it becomes true; then n samples of the 16 pins, one every Y units (default: U = 8 = 1
; clock, Y = 3 clocks; override y / unit for any sample rate >= 3 clocks/sample).
; TX FIFO: the trigger condition (byte, in slot 0), then n - 1. RX FIFO: samples, bit i = pin i.
; Up to 133 samples (the RX FIFO) at any rate; more when the host reads them as they come.
.unit 8                  ; 1 clock (256 ticks) per unit
.y 3                     ; default: 1 sample every 3 clocks (16.67 MHz at 50 MHz)
.in_pins 0

.wrap_target
    pull block
    mov cond, osr        ; COND slot 0 = the trigger (OSR bits 9:8 = 0)
    pull block
    mov x, osr           ; samples - 1
    wait 0 cond0         ; wait for trigger to become true (false then true)
    wait 1 cond0
    time now + 0         ; anchor T to the trigger clock
sample:
    in pins, 16 auto @t  ; sample pins 0..15 at exact instant T
    time + y             ; advance cursor by sample period Y
    jmp x--, sample
.wrap
