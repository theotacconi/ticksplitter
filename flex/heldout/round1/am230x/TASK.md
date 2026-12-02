# Task: am230x, reading an AM2302 (DHT22) humidity and temperature sensor

Role: the host, which starts every exchange; the sensor answers on the same wire.

## Pins

- pin 0: SDA, the single data wire, open drain: the chip may only pull it low or release it. A
  pull-up (about 5 kohm) holds it high.

## Host interface

The host pushes one word (its value is ignored) to ask for a reading. The program pushes three
words: the first 16 bits received (relative humidity, raw), the next 16 (temperature, raw), then
the checksum byte (bits 7..0), each as received, most significant bit first. It does not check
the checksum. The host leaves at least 2 s between requests (the sensor's minimum); the hidden
test's sensor does not enforce it.

## Timing (Aosong AM2302 datasheet)

- The host's start signal: SDA low for 1 ms to 20 ms (T_be: 0.8 ms minimum, 1 ms typical,
  20 ms maximum), then released.
- The sensor answers 20 to 200 us after the release (T_go): low 75 to 85 us, high 75 to 85 us,
  then 40 bits: each low 48 to 55 us, then high 22 to 30 us for a 0 or 68 to 75 us for a 1.
  After the last bit it pulls low 45 to 55 us and releases. Every one of these times is drawn at
  random within its range, edge by edge, by the hidden test's sensor.
- The program must not pull SDA low from the release until the sensor's last release.

## Judges

sigrok's `am230x` decoder (device am230x): its five Byte annotations per reading must equal what
the sensor sent, and the program's three words must equal them. The start signal's length and
the open drain are checked on the pin.
