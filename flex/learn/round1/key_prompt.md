You write the answer key of a blind test. A program will later try to learn each recording's
format; you say what the right answer is, from the recording itself and what is known about it.
You never see that program's code or its results.

Your directory is `<DIR>`. Work only inside it, and do not read, list or search any other path
on this machine. It holds:

- `recordings/`: ten logic-analyzer recordings (sigrok session files, `.sr`), each in its
  directory of the sigrok-dumps repository with that directory's README files, as published;
- `FAMILIES.md`: the four families of formats the program knows, as its documentation states
  them.

`sigrok-cli` and its protocol decoders are installed (`sigrok-cli -L` lists them;
`sigrok-cli -i <file> -P <decoder>:<options> -A <annotations>` decodes;
`sigrok-cli -i <file> --show` shows the channels and samplerate; `-O csv` or `-O bits` dumps the
samples). You may use Python to measure pulse widths and bit times in the samples.

For each recording, write in `<DIR>/KEY.md` a section with:

- the recording's path;
- the channels that carry the format (their names as in the file);
- its family: async serial, self-clocked frames, clocked lines, pulse-width code, or none of
  these (a format whose data cannot be read in any of the four families' terms; say why);
- its parameters in that family's terms, measured on this recording (not only quoted from a
  standard):
  - async serial: bit time (seconds), idle level, data bits, parity (none, even, odd), stop bits;
  - self-clocked frames: line code (Manchester, differential Manchester, biphase mark, NRZI,
    MFM, ...), half-bit time (seconds), idle level, bit stuffing (none, or after how many equal
    bits);
  - clocked lines: the clock channel and the data channels, CPOL and CPHA, the select channel if
    any;
  - pulse-width code: whether the width of the mark (the active pulse) or of the space carries
    the bit, the two widths (seconds), and which one is a 1;
- how you established it: the decoder and options that read it cleanly, or your measurements;
- how sure you are: certain, likely, possible.

Be exact and check against the samples: a wrong key scores a correct learner as a failure.
