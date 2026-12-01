| recording | family (key) | learn.py's result | verdict |
|---|---|---|---|
| `caliper/caliper100mm.sr` | clocked | ValueError: no pin changes while the clock is at one level | failed: no result |
| `caliper/caliper-123.45mm.sr` | clocked | ValueError: no pin changes while the clock is at one level | failed: no result |
| `dcc/easycontrol/decoder_140.sr` | pulses | ValueError: no pauses between frames: no idle width far past the others | failed: no result |
| `dcc/easycontrol/decoder_45_light.sr` | pulses | ValueError: no pauses between frames: no idle width far past the others | failed: no result |
| `am230x/am2322/am2322_1mhz.sr` | pulses | ValueError: fewer than two frames | failed: no result |
| `am230x/am2302/tests/am2302_1mhz_delay2000us_1ms_low.sr` | pulses | pulse distance, idle high, spaces of 1301.4 / 3687.5 clocks (a long one is a 1), leader 50550 2200, sync 1000000011100, no CRC | learned |
| `dcf77/pollin_dcf1_module/dcf77_480s_interrupted.sr` | pulses | ValueError: fewer than two frames | failed: no result |
| `flexray/arbitrary_traffic/flexray_2s16_1d2_one_cycle.sr` | async | ValueError: no asynchronous format explains the recording (bit 4.79 or 5.07 clocks) | failed: no result |
| `usb_power_delivery/pixel_2015/power_supply_20V.sr` | frames | ValueError: no line code explains every burst of the recording | failed: no result |
| `wiegand/36bit/wiegand-8a640910.sr` | none of the four | not run | not scored |

1 / 9 learned (prediction: 5 of 10, 3 to 7 at 80 %); 1 outside the four families.
