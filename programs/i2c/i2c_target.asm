.program i2c_target
.certify 1
; I2C target (peripheral) at a 7-bit address. SCL = pin 2 (in_base, set_base bit 0), SDA = pin 3
; (out_base, set_base bit 1; set_count 2). Both pins in the chip open-drain mask with pull-ups;
; their output latches stay 0, so a direction of 1 pulls a line low and 0 releases it.
; Y = 0x100 | address << 1 (address 0x50 here; the host writes Y to answer at another).
; Rate: .clock 50MHz, .unit 5 (32 ticks = 2.5 ns/unit). Runs at full system clock and answers
; Standard-mode (100 kHz), Fast-mode (400 kHz) and Fast-mode Plus (1 MHz) without rate tuning:
; SDA changes within 9 clocks (180 ns at 50 MHz, 200 ns at 45 MHz) of SCL falling (well within
; FM+ tVD;DAT = 450 ns), and stretched releases hold SCL low for 0.30 us (15 clocks >= SM
; tSU;DAT = 250 ns up to 60 MHz) after setting SDA.
; RX FIFO, one word a byte: the address byte of a START (or repeated START) to this target, bit 8
; set (bits 7:1 the address, bit 0 R/W), then each byte written to it, bit 8 clear.
; TX FIFO: the bytes a controller reads (bits 7:0), loaded before the read or once its address
; byte is in the RX FIFO. SCL is held low (clock stretching) while the TX FIFO is empty on a read
; and while the RX FIFO is full on a write. When the controller NACKs a byte, the read is over
; and the bytes left in the TX FIFO are dropped.
; START and STOP are found anywhere, also inside a byte: the PAU's line state of SDA and SCL
; changes once, so one WAIT sees either line move. Not supported: general call, 10-bit addresses.
.clock 50MHz
.unit 5                  ; 32 ticks = 2.5 ns at 50 MHz (15 clocks = 120 units = 0.30 us)
.in_pins 2               ; SCL
.set_pins 2 2            ; bit 0 = SCL (pin 2), bit 1 = SDA (pin 3)
.out_pins 3              ; SDA
.open_drain 2, 3
.pin_mask 2, 3
.shift_in left
.shift_out left
.y 0x1A0

    mov pins, null              ; latches 0: a direction of 1 pulls the line low
flush:                          ; drop what the TX FIFO holds
    set x, 0
    not x                       ; X = 0xFFFF: what PULL takes from an empty TX FIFO
    pull noblock
    mov x, osr
    not x
    jmp x--, flush
idle:
    set pindirs, 0              ; release SDA and SCL
hunt:
    wait 1 pau line_11          ; SDA and SCL high
    wait 0 pau line_11          ; one of them falls
    jmp !in_base 0, hunt        ; SCL: a bit for another target
start:                          ; SDA fell while SCL was high: a START
    set x, 1
    mov isr, x                  ; bit 8 = 1 after 8 bits: an address byte
    wait 0 in_base 0
byte:
    set x, 7
bit:
    wait 1 in_base 0            ; SCL rises: SDA is the bit
    jmp pau line_11, one
    in null, 1
    wait 0 pau line_01          ; until SCL falls, or SDA rises: a STOP
    jmp !in_base 0, next
    jmp idle
one:
    in pins, 1                  ; a 1 (SCL, high)
    wait 0 pau line_11          ; until SCL falls, or SDA falls: a repeated START
    jmp !in_base 0, next
    jmp start
next:
    jmp x--, bit
    mov x, isr
    jmp !x 8, ack               ; a byte written
    xor x, y                    ; an address byte: 0 ours to write, 1 ours to read
    jmp x--, not_write
ack:
    set pindirs, 3              ; ACK: SDA low, SCL held low until RX FIFO takes byte
    time now + 0.30us           ; >= SM tSU;DAT (250 ns) before releasing stretched SCL
    push block
    wait until t
    set pindirs, 2              ; release SCL, keep SDA low
    wait 1 in_base 0            ; controller clocks the ACK
    wait 0 in_base 0
    set pindirs, 0              ; release SDA
    jmp byte
not_write:
    jmp x--, idle               ; another target's address
    set pindirs, 3              ; ACK the read, SCL held low until RX FIFO takes address
    time now + 0.30us
    push block
    wait until t
    set pindirs, 2              ; release SCL, keep SDA low
    wait 1 in_base 0
    wait 0 in_base 0
send:
    set pindirs, 1              ; hold SCL low, release SDA until host gives the byte
    pull block
    out null, 8                 ; byte is in bits 7:0 (shifting left)
    out x, 1                    ; bit 7
    jmp x--, send_hi
    set pindirs, 3              ; bit 7 = 0: SDA low, SCL still low
    time now + 0.30us           ; tSU;DAT before releasing stretched SCL
    wait until t
    set pindirs, 2              ; release SCL, keep SDA low
    jmp sbit_init
send_hi:
    set pindirs, 1              ; bit 7 = 1: SDA released, SCL still low
    time now + 0.30us
    wait until t
    set pindirs, 0              ; release SCL, keep SDA released
sbit_init:
    not osr                     ; remaining 7 bits: direction = NOT bit
    set x, 7
sbit:
    wait 1 in_base 0
    wait 0 in_base 0
    jmp x--, sout
    set pindirs, 0              ; release SDA: controller's ACK/NACK
    wait 1 in_base 0
    jmp pau line_11, flush      ; NACK: the read is over
    wait 0 in_base 0
    jmp send
sout:
    out pindirs, 1
    jmp sbit
