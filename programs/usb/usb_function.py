"""usb_function.py - the host side of usb_dev.asm: what a USB device does that can wait
milliseconds. The SM receives every packet, ACKs data and NAKs an IN until a packet is loaded;
this answers the control requests a PC sends to enumerate a device, one packet at a time.

    fn = UsbFunction()
    for word in words_from_the_rx_fifo:
        fn.feed(word)
    if not irq0_set and fn.ready():
        tx_fifo.write(fn.next_words()); set IRQ 0

Used by programs/usb/test_usb.py (the bench plays the PC) and board/usb_device.py (a PC
enumerates the board). Descriptors: vendor class, no endpoints but endpoint 0, VID:PID
0x1209:0x0001 (pid.codes, for private tests). A vendor request 0x01 OUT stores up to 64 bytes,
0x02 IN reads them back: a round trip through the chip from a PC program (pyusb).
"""
from __future__ import annotations

DATA0, DATA1, SETUP, OUT = 0xC3, 0x4B, 0x2D, 0xE1


def _string(text: str) -> list[int]:
    b = list(text.encode("utf-16-le"))
    return [2 + len(b), 3] + b


DEVICE = [18, 1, 0x10, 0x01, 0xFF, 0, 0, 8, 0x09, 0x12, 0x01, 0x00, 0x00, 0x01, 1, 2, 0, 1]
CONFIG = [9, 2, 18, 0, 1, 1, 0, 0x80, 50,           # one configuration, bus powered, 100 mA
          9, 4, 0, 0, 0, 0xFF, 0, 0, 0]             # one interface, vendor class, no endpoints
STRINGS = {0: [4, 3, 0x09, 0x04], 1: _string("Ticksplitter"),
           2: _string("Low-speed USB device on one state machine")}


class UsbFunction:
    """Parses usb_dev.asm's RX FIFO words and queues the packets of the answers."""

    def __init__(self) -> None:
        self.address = 0
        self.configuration = 0
        self.echo: list[int] = []
        self.requests: list[tuple[int, int, int, int, int]] = []   # every SETUP, decoded
        self._queue: list[tuple[int, list[int]]] = []
        self._token: int | None = None
        self._pid: int | None = None
        self._bytes: list[int] = []
        self._out: tuple[int, int] | None = None                    # an OUT data stage: request, length

    # ------------------------------------------------------------------ RX FIFO words
    def feed(self, word: int) -> None:
        lo, hi = word & 0xFF, word >> 8
        if lo == 0x80:                              # a PID
            if hi in (SETUP, OUT):
                self._token = hi
            else:
                self._pid, self._bytes = hi, []
        elif lo == 0:
            self._bytes.append(hi)
        elif lo in (1, 2):                          # the end of a data packet: CRC right / wrong
            if lo == 1 and self._pid in (DATA0, DATA1):
                payload = self._bytes[:-2]
                if self._token == SETUP and len(payload) == 8:
                    self._setup(payload)
                elif self._token == OUT and self._out:
                    self.echo += payload
            self._pid, self._bytes = None, []

    def ready(self) -> bool:
        return bool(self._queue)

    def next_words(self) -> list[int]:
        """The TX FIFO words of the next packet (usb_dev.asm: SYNC | PID << 8, N, N bytes)."""
        pid, payload = self._queue.pop(0)
        return [0x80 | pid << 8, len(payload)] + payload

    # ------------------------------------------------------------------ control requests
    def _setup(self, s: list[int]) -> None:
        req_type, req, value, index, length = s[0], s[1], s[2] | s[3] << 8, s[4] | s[5] << 8, s[6] | s[7] << 8
        self.requests.append((req_type, req, value, index, length))
        self._queue, self._out = [], None           # a SETUP ends whatever came before
        if req_type == 0x80 and req == 6:           # GET_DESCRIPTOR
            kind, i = value >> 8, value & 0xFF
            desc = {1: DEVICE, 2: CONFIG}.get(kind, STRINGS.get(i) if kind == 3 else None)
            self._data_in(desc or [], length)
        elif req_type == 0x00 and req == 5:         # SET_ADDRESS: the SM answers every address
            self.address = value & 0x7F
            self._queue = [(DATA1, [])]
        elif req_type == 0x00 and req == 9:         # SET_CONFIGURATION
            self.configuration = value & 0xFF
            self._queue = [(DATA1, [])]
        elif req_type == 0x80 and req == 8:         # GET_CONFIGURATION
            self._data_in([self.configuration], length)
        elif req_type == 0x80 and req == 0:         # GET_STATUS
            self._data_in([0, 0], length)
        elif req_type == 0x40 and req == 1:         # vendor: store the OUT data stage
            self.echo, self._out = [], (req, length)
            self._queue = [(DATA1, [])]             # its status stage, an IN
        elif req_type == 0xC0 and req == 2:         # vendor: read it back
            self._data_in(self.echo, length)
        else:                                       # no STALL from the SM: an empty answer
            self._queue = [(DATA1, [])]

    def _data_in(self, data: list[int], length: int) -> None:
        data = data[:length]
        packets = [data[i:i + 8] for i in range(0, len(data), 8)]
        if len(data) % 8 == 0 and len(data) < length:
            packets.append([])                      # a full last packet: a zero-length one ends it
        self._queue = [(DATA1 if k % 2 == 0 else DATA0, p) for k, p in enumerate(packets)]
