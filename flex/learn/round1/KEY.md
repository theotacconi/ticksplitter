# Answer key: ten recordings

All timings are measured on the samples of each file: run lengths of each level, edge positions
fitted to a bit grid, and decodes checked against the protocol's checksums or the value the
README or file name gives. Channels not listed are unused: constant, or not in the file.

---

## 1. recordings/caliper/caliper100mm.sr

- **Channels:** `CLK` (clock), `DATA` (data). Sample rate 1 MHz.
- **Family:** clocked lines.
- **Parameters:**
  - clock channel `CLK`, data channel `DATA`;
  - **CPOL = 1** (CLK idles high), **CPHA = 1** (data sampled on the rising, trailing edge);
  - no select channel: frames are delimited by pauses, with CLK held high for about 66.3 to 66.7 ms
    between frames;
  - 24 bits a frame, LSB first, sent as 6 groups of 4 clocks. Within a group CLK is low for
    121 to 142 us and high for 45 to 59 us (period about 183 us). Between groups CLK stays high for
    about 210 to 280 us;
  - DATA idles high. DATA rises about 25 us after a CLK falling edge and falls about 105 us after
    one, which is about 27 us before the rising edge. So DATA is stable from about 27 us before
    each rising edge to about 75 us after it.
- **How established:** the edge timing above, on 532 DATA edges against 672 CLK edges. Sampling on
  the rising edge, LSB first, gives the same 24-bit frame 14 times: 0x002710 = 10000, which is
  100.00 mm in units of 0.01 mm and matches the file name. Sampling on the falling edge shifts the
  frame by one bit and gives 20001. The `caliper` decoder is not installed, so the check was
  `spi:clk=CLK:mosi=DATA:cpol=1:cpha=1:wordsize=24:bitorder=lsb-first`, which gives 0x2710 14 times.
  With `cpol=1:cpha=0` it gives 0x4E21.
- **Certainty:** certain.

## 2. recordings/caliper/caliper-123.45mm.sr

- **Channels:** `CLK`, `DATA`. Sample rate 1 MHz.
- **Family:** clocked lines.
- **Parameters:** the same as recording 1:
  - CPOL = 1, CPHA = 1 (data sampled on the rising edge of CLK);
  - no select channel; frames delimited by pauses of about 66 ms with CLK high;
  - 24 bits LSB first, in groups of 4 clocks;
  - DATA changes only while CLK is low.
- **How established:** the same timing measurements. Sampling on rising edges and splitting the
  frames at pauses longer than 5 ms gives 14 full frames of 24 bits, all equal to
  `100111000000110000001000`, plus one 7-bit fragment where the capture is cut off. Read LSB first,
  the low 20 bits are 12345 and bit 20 (the sign) is set: -123.45 mm, which matches the file name.
  Sampling on falling edges gives 24691, which is wrong.
- **Certainty:** certain.

## 3. recordings/dcc/easycontrol/decoder_140.sr

- **Channels:** `Data`. Sample rate 1 MHz.
- **Family:** pulse-width code (NMRA DCC).
- **Parameters:**
  - **Both the mark and the space carry the bit.** Every bit is one high half and one low half of
    the same width, so reading either the high pulses alone or the low pulses alone gives the bit
    stream.
  - **1:** half-width 58 us (measured 58 to 59 us; bit period about 116 us).
  - **0:** half-width 100 us (measured 99 to 101 us; bit period about 200 us).
  - **The short pulse is a 1.**
  - There is no idle: the line toggles continuously.
  - In this file each bit starts with its low half: pairing the runs as (low, high) gives 0
    mismatched pairs out of 59,317. The other pairing gives 19,061 mismatched pairs.
  - Framing: a preamble of 19 to 23 ones, then a 0, then bytes each followed by a separator bit
    (0 between bytes, 1 at the end), with an XOR check byte.
- **How established:** run-length histogram (low: 58/59 and 100/101 us; high: 58/59 and 99/100 us,
  nothing else). Decoding the packets gives accessory packets `a3 fe 5d`, `a3 f6 55`, `a3 ff 5c` and
  `a3 f7 54` (decoder 140), and loco packets `2d 60 4d`, `2d b0 9d` and `2d 80 ad`. The XOR check
  is correct for every packet. There is no `dcc` decoder installed, so my own decoder did this.
- **Certainty:** certain about the widths and the bit values. The family fits: a mark and a space
  a bit. The one point to note is that the two halves are equal, so "mark or space" is answered by
  "both".

## 4. recordings/dcc/easycontrol/decoder_45_light.sr

- **Channels:** `Data`. Sample rate 1 MHz.
- **Family:** pulse-width code (NMRA DCC).
- **Parameters:**
  - Both halves carry the bit, as in recording 3.
  - **1:** 57 to 60 us a half (nominal 58 us).
  - **0:** 99 to 101 us a half (nominal 100 us).
  - **The short pulse is a 1.**
  - In this file each bit starts with its high half (0 mismatched pairs out of 66,071).
  - There are a few glitches: 14 one-sample low spikes and about 30 broken high runs (1 to 91 us).
    Merging runs shorter than 20 us removes them.
- **How established:** the same method as recording 3. All packets pass the XOR check. They
  include `2d b0 9d` and `2d 80 ad` (loco 45), and `16 60 76`, `10 40 50`, `02 60 62` and
  `04 60 64` (other locos the controller keeps refreshing).
- **Certainty:** certain.

## 5. recordings/am230x/am2322/am2322_1mhz.sr

- **Channels:** `SDA`. Sample rate 1 MHz.
- **Family:** pulse-width code.
- **Parameters:**
  - Idle level high (open drain); the active level is low.
  - **The space (the high time) carries the bit.** The mark (the low pulse) has a fixed width: about
    54 to 55 us, about 65 to 68 us before the first bit of each byte, and 48 us after the last bit.
  - **0:** high for 26 us (measured 25 to 29 us).
  - **1:** high for 74 us (measured 73 to 74 us).
  - **The long high time is a 1.** Each bit is a low pulse followed by its high time.
  - Leader: the host pulls the line low for 963 us, releases it for 29 us, then the sensor answers
    low for 82 us and high for 83 us.
  - Then 40 bits, MSB first (5 bytes, the last one a checksum).
- **How established:** run sequence and histogram. The decoder `am230x:sda=SDA` reads one
  transaction: 02 BF 80 4E 8F, 70.3 %RH, -7.8 °C, "Checksum: OK". My own decoding (long high time
  = 1) gives the same bytes.
- **Certainty:** certain.

## 6. recordings/am230x/am2302/tests/am2302_1mhz_delay2000us_1ms_low.sr

- **Channels:** `SDA`. Sample rate 1 MHz.
- **Family:** pulse-width code.
- **Parameters:**
  - Idle level high; the active level is low.
  - **The space (the high time) carries the bit.** The low mark is 53 to 54 us, 63 to 67 us before
    each byte, and 47 us at the end.
  - **0:** high for 26 us (measured 25 to 27 us).
  - **1:** high for 73 us (measured 72 to 74 us).
  - **The long high time is a 1.**
  - Leader: the host pulls the line low for 1011 to 1012 us, releases it for 44 to 45 us, then the
    sensor answers low for 63 us and high for 81 us.
  - Three transactions of 40 bits, about 2.0 s apart.
- **How established:** the decoder `am230x:sda=SDA` decodes all three transactions with "Checksum:
  OK" (45.9 %RH, 25.3 °C; 45.6 %RH, 25.3 °C; ...). The histogram shows only these widths.
- **Certainty:** certain.

## 7. recordings/dcf77/pollin_dcf1_module/dcf77_480s_interrupted.sr

- **Channels:** `DATA`. `PON` is constant low throughout.
- **Family:** pulse-width code (DCF77 time code, from the Pollin DCF1 receiver).
- **Parameters:**
  - Idle (space) level low.
  - **The mark (the high pulse) carries the bit.** There is one mark a second (rising edge to
    rising edge: median 1.00 s).
  - **0:** mark about 0.100 s (median 101 ms over 282 clean marks).
  - **1:** mark about 0.200 s (median 203 ms over 118 clean marks).
  - **The long mark is a 1.**
  - The space is the rest of the second: about 0.90 s after a 0 and 0.80 s after a 1. The minute
    marker is a missing mark (a low of about 1.8 s), followed by 59 bits.
- **How established:**
  - Run lengths after merging spikes shorter than 10 ms.
  - My own decoding of the minute that starts at t = 299.8 s gives 00:22 CET, Tuesday 10 January
    2012, with the minute, hour and date parities all even. That matches the README (the dumps
    were made in the night of 9 to 10 January 2012).
  - `sigrok-cli -P dcf77:data=DATA` (active-high pulses) also decodes Day 10, Tuesday, January,
    year 12, hours 0, with "Date parity: OK".
- **Caveat:** this recording is very noisy. It has many spikes, marks of 20 to 80 ms and gaps
  broken up by noise. The module also loses power: there is a gap of 64 s, and other gaps of 1.5 s
  and 3.5 s. The decoder reports "Invalid bit timing" 114 times, and most minutes fail a parity
  check. Only a learner that merges spikes and tolerates bad seconds will read it. The parameters
  above are not in doubt.
- **Certainty:** certain about the format and the widths. The data is only partly readable.

## 8. recordings/flexray/arbitrary_traffic/flexray_2s16_1d2_one_cycle.sr

- **Channels:** `A` (FlexRay channel A, transceiver RxD). This is the only channel in the file.
  Sample rate 100 MHz.
- **Family:** async serial. FlexRay's coding is NRZ characters: each byte is preceded by a byte
  start sequence (BSS: one high bit, then one low bit), and the receiver resyncs on the BSS's
  falling edge. In UART terms the BSS's low bit is the start bit and its high bit is the stop bit of
  the byte before.
- **Parameters:**
  - **bit time 100 ns.** A least-squares fit of every edge to the bit grid gives 9.998 samples =
    99.98 ns, with the worst residual 1 sample;
  - **idle level high**;
  - **8 data bits, MSB first**;
  - **parity none**;
  - **1 stop bit**.
  - Frame delimiters:
    - TSS: low for 2 bits (20 samples; truncated by the transceiver; configured as 4).
    - FSS: one high bit.
    - FES: the last byte is followed by one low bit, then one high bit. A strict UART therefore
      reports a framing error after the last byte of every frame.
    - The dynamic frame also ends with a DTS: low for about 13 bits, then high.
  - Frames: two static frames of 24 bytes (5 header, 16 payload, 3 CRC) and one dynamic frame of
    10 bytes.
- **How established:**
  - `sigrok-cli -P flexray:channel=A` (decoder defaults: channel_type A, bitrate 10000000) decodes 3 frames:
    IDs 1, 2 and 4. Every header CRC and frame CRC is OK. The payloads are `00 01 02 03 00…` and
    `23 42`, as the README says.
  - `uart:rx=A:baudrate=10000000:bit_order=msb-first` (8N1) reads the payload and CRC bytes
    exactly (`00 01 02 03 00 … 3E 72 92`). It gets framing errors only at the TSS/FSS header start
    and at each FES.
- **Certainty:** likely on the family, certain on the numbers. The four families have no exact
  slot for FlexRay. Async serial (100 ns, idle high, 8 data bits MSB first, no parity, 1 stop bit,
  with TSS/FSS/FES around each frame) is the reading that recovers the bytes.
- **Also correct:** a learner that reports self-clocked frames with line code NRZ, bit time 100 ns,
  idle high and no bit stuffing has read the line correctly too. In that reading the BSS bits sit
  every 8 bits as fixed bits, not as stuffing.

## 9. recordings/usb_power_delivery/pixel_2015/power_supply_20V.sr

- **Channels:** `CC1`. `CC2` makes one transition at sample 125 and then stays high, so it carries
  nothing. Sample rate 2.4 MHz.
- **Family:** self-clocked frames (USB Power Delivery BMC).
- **Parameters:**
  - **Line code:** biphase mark (BMC). There is a transition at every bit boundary, and a 1 has an
    extra transition at mid-bit.
  - **Half-bit time 1.709 us.** The fit over 42 packets gives 4.1007 samples at 2.4 MHz; the
    per-packet values are 4.099 to 4.105 samples. The unit interval is 3.417 us, about 292.7 kbit/s.
  - **Idle level low** between packets. The first 1.28 s of the capture is high, before the
    connection is made.
  - **Bit stuffing: none.** PD uses 4b5b symbols instead.
  - Each frame starts with a 64-bit preamble of alternating 0 and 1, starting with 0, then a SOP
    ordered set (Sync-1, Sync-1, Sync-1, Sync-2), 4b5b-coded data, a CRC-32 and EOP.
- **How established:** `sigrok-cli -P usb_power_delivery:cc1=CC1` decodes 42 packets with no
  warnings (Source Capabilities 5 V/12 V/20 V 3 A, GoodCRC, Request, Accept, PS_RDY, …). The run
  histogram on CC1 shows lows of 3 to 5 and 7 to 9 samples, and highs of 4 to 5 and 8 to 11
  samples, which are the half-bit and the full bit.
- **Certainty:** certain.

## 10. recordings/wiegand/36bit/wiegand-8a640910.sr

- **Channels:** `0` (D0) and `1` (D1). Sample rate 20 kHz.
- **Family:** none of these.
- **Why:** Wiegand sends each bit as one low pulse on either D0 (a 0) or D1 (a 1). The value is
  which wire pulses, not the pulse's width, a timing or a clock edge:
  - All pulses have the same width.
  - There is no clock pin; the pulses on each wire are irregular strobes.
  - There is no single-wire line code.
  - On either wire alone the data is not readable.
- **Measured:**
  - Both lines idle high.
  - Pulses are low for 7 to 8 samples (350 to 400 us).
  - The bit period is 46 to 47 samples (2.30 to 2.35 ms).
  - There are two identical frames of 34 bits: `0010001010011001000000100100010000`. Bits 2 to 33
    are 0x8A640910, as in the file name.
  - D0 and D1 never pulse at the same time.
- **How established:** my own merge of the low pulses on both lines in time order. The decoder
  `wiegand:d0=0:d1=1` agrees: "34 bits 0010001010011001000000100100010000", twice.
- **Certainty:** certain about the signal. On the family: likely. Treating D0 OR D1 as a clock and
  D1 as data would make it look like clocked lines, but no channel is a clock.
