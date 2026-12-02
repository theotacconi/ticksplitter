# Task: stepper_motor, a step/direction controller

Role: the controller that drives a stepper motor driver (step and direction inputs, as on a
TI DRV8825 or Allegro A4988).

## Pins

- pin 0: STEP, output. A step is a rising edge.
- pin 1: DIR, output. Its level at a rising edge of STEP is the step's direction.

## Host interface

Each move is four words, pushed in order:

1. the number of steps, 1 to 65535;
2. the direction: 0 or 1, the level DIR must have for this move's steps;
3. and 4. the step period P in ticks (1/256 of a 20 ns clock), high word first, from 51200 ticks
   (4 us, a 250 kHz step rate, the DRV8825's maximum) to 2^31 - 1.

The program sends nothing to the host.

## Timing

- Within a move, each STEP rising edge comes exactly P ticks after the move's previous one
  (within 2 ticks).
- If the host's next move is already in the TX FIFO when a move's last step is made, the next
  move's first rising edge comes exactly its own P after that last step (within 2 ticks). A
  move that arrives while the program waits starts with no fixed delay.
- STEP high at least 1.9 us and low at least 1.9 us (DRV8825 datasheet, tWH and tWL).
- DIR settles at least 650 ns before a STEP rising edge and holds at least 650 ns after it
  (DRV8825, tSU(DIR) and tH(DIR)).

## Judges

sigrok's `stepper_motor` decoder (unit steps): its Position annotations must be the running
sum of the host's moves (+1 per step with DIR = 1, -1 with DIR = 0, from 0), and every Speed
annotation within 0.5 % of 1 / P. The timing above is checked on the pins' tick instants.
