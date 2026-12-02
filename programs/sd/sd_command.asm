.program sd_command
.certify 1
; SD card commands in SPI mode through the PAU: NRZ on MOSI, bit clock on SCK (PAU pin2), CRC-7
; (0x09) appended by the PAU, then the end bit 1, CS_N framing each command.
; Pins: MOSI = 0 (out_base), SCK = 1 (out_base + 1), CS_N = 2 (set_base + 2).
; Timed outputs on MOSI and SCK place every edge to a tick; rate set by .pau baud=/half=
; (default 4 MHz = 1600 ticks/half-bit at 50 MHz, exact; CPOL/CPHA in PAU_MODE give all 4 modes).
; TX FIFO: 5 words per command, byte in bits 15:8 (0x40 | index, 32-bit arg MSB first).
; The PAU transmits from the start so SCK rests at CPOL between commands.
.out_pins 0                 ; MOSI; SCK on pin 1 (PAU pin2)
.set_pins 0 3               ; MOSI, SCK, CS_N
.pin_mask 0, 1, 2
.timed_out 0, 1             ; tick-exact MOSI and SCK
.pau code=nrz pin2=clock baud=4000000
.crc width=7 poly=0x09
.shift_out left

    set pins, 0b100         ; CS_N high
    set pau_ctl, tx         ; PAU drives MOSI and SCK; SCK rests at CPOL
    set pindirs, 0b111
.wrap_target
    pull block              ; first byte (0x40 | index)
    set pins, 0             ; CS_N low
    pau crc_reset
    set pau_ctl, tx|crc
    out pins, 8
    set x, 3
arg:
    pull block
    out pins, 8
    jmp x--, arg
    set pau_ctl, tx
    pau crc_append          ; CRC-7 of the 40 bits
    set y, 1
    mov osr, y
    out null, 15
    out pins, 1             ; end bit 1
    wait 1 pau tx_idle      ; last bit sent, SCK back at CPOL
    set pins, 0b100         ; CS_N high
.wrap
