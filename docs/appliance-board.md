# The appliance: the four-output board

The owner's "appliance" (decisions in `docs/decisions.md`, under
"Voice-controlled wall switches"): one board with the ESP32, the
microphone, the 5 V supply and four switched outputs, to go in a
3D-printed enclosure. It follows the one-channel desk trial in
`docs/switch-trial-circuit.md`, whose circuit each output repeats.

Being built since 24 Dec 2026, one part at a time. Nothing here has
been switched on yet.

## Parts on it

| Part | Note |
|---|---|
| ESP32 board, 30 pins, in female headers | Owner's choice (24 Dec 2026) over the 38-pin one of the desk trial. He also bought an ESP32-S3 board; it is kept for a separate try at recognising the wake word on the chip, not used here |
| Microphone board INMP441 (I2S), 6 pins | As the owner named it. The microphone firmware's notes say ICS-43434: to be cleared up before the firmware is written |
| Hi-Link HLK-PM01, 5 V 3 W | Fed by live and neutral on the board. Bought 24 Dec 2026 |
| Outputs 1 and 2, heavy | MOC3063, BTA16-600B with heatsink (2 x 1.7 cm), 330 ohm 2 W, 330 ohm 1/4 W, and the spike damper: 100 ohm 2 W with the yellow 0.1 uF X2 capacitor across the triac |
| Outputs 3 and 4, lamps | MOC3063, BT134-600E, 330 ohm 2 W, 330 ohm 1/4 W, no damper |
| Fuse holder (3 x 1 cm), varistor 20D471K | One of each for the whole board. The holder's pins do not fit the holes |
| Screw terminals | Mains in (live, neutral), four outputs, four switches and their shared wire |

## The board

A larger unmarked board the owner bought on 24 Dec 2026: 78 columns by
38 rows (about 20 x 10 cm). Chosen so the four outputs get proper space
between their mains points; a later version can be made smaller.

Holes are named (column, row), as the owner looks at it: board lying
wide, component side up, column 1 at the left, row 1 at the top.

## The plan (assistant's, 24 Dec 2026; corrected as parts go on)

Nothing is soldered yet. Sizes of the 5 V supply, the capacitor and the
ESP32's pin rows are guessed and are checked by placing each part
loosely first.

- **Mains strip: rows 1 to 20.** Four outputs side by side, each a
  narrow upright strip: screw terminal at the top edge, chip holder at
  the bottom on row 20.
- **Gap: rows 21 and 22 stay empty** over the whole width. Only the
  four chips and the 5 V supply cross it.
- **Low-voltage strip: rows 23 to 38.** Chip holders' other pins on
  row 23, the 220 ohm resistors on row 24, one GND line along row 25,
  the ESP32 below from row 27, then the microphone and the switch
  terminals along the bottom edge.
- **Live line: one wire under the board along row 12**, from the fuse
  at the right to every output. Each triac's middle leg and each fat
  330 ohm sit directly on it, so nothing has to cross it.
- **Right end (columns 55 to 78):** mains terminal, fuse, varistor and
  the 5 V supply, which stands across the gap.

Outputs are numbered from the left: 1 and 2 are the lamp outputs
(BT134), 3 and 4 the heavy ones (BTA16, heatsink, damper). This is the
other way round from the first sketch.

Each output is placed from one column, c, the left pin of its chip
holder: c = 6, 17, 30, 45 for outputs 1 to 4.

| Part of an output | Holes | Note |
|---|---|---|
| Chip holder | (c,20) to (c+3,20) and (c,23) to (c+3,23) | Notch to the left. MOC3063 in the left six holes, dot at the bottom left: leg 1 (c,23), leg 2 (c+1,23), leg 6 (c,20), leg 4 (c+2,20) |
| 330 ohm 2 W | (c,19) and (c,12) | Upright in column c. Top leg on the live line |
| Triac | (c+4,10) MT1, (c+4,12) MT2, (c+4,14) gate | Legs spread, in one column. Printed side to the left, back (and heatsink) to the right |
| 330 ohm 1/4 W | (c+3,10) and (c+3,14) | Lies over the live line |
| Gate wire | (c+2,20) up to (c+2,17), right to (c+4,17), up to (c+4,14) | Under the board |
| Output terminal | (c+5,2) and (c+7,2) | Openings to the top edge. MT1 runs up column c+4 to row 2 and joins (c+5,2) |
| 220 ohm | (c,24) and (c-4,24) | From (c-4,24) a wire to the ESP32 |
| Chip's leg 2 | (c+1,23) to (c+1,25) | To the GND line |
| Heavy only: yellow capacitor | (c+2,10) and about (c+2,4) | Upright in column c+2; lower leg beside MT1 |
| Heavy only: 100 ohm 2 W | (c-2,12) and (c-2,5) | Lower leg on the live line; top leg by wire to the capacitor's top leg |
| Heavy only: heatsink | columns c+5 to c+8, rows 8 to 16 | Bolted to the triac's back |

Right end:

| Part | Holes | Note |
|---|---|---|
| Mains terminal | (77,12) Live, (77,14) Neutral | Openings to the right |
| Fuse holder | lies over row 12, wires into (74,12) and (62,12) | (74,12) joins (77,12). (62,12) is where the live line starts |
| Varistor | (60,12) and (60,16) | |
| Neutral | (77,14) down to (77,16), along row 16 to (60,16) | Under the board. Neutral exists only at this end |
| HLK-PM01 | AC legs (58,18) and (60,18); 5 V legs near row 29 | Standing across the gap. (58,18) by column 58 from the live line, (60,18) from (60,16) |

Low-voltage strip:

| Part | Holes | Note |
|---|---|---|
| ESP32 in its two 18-hole headers | upper header row 27, columns 2 to 19; lower header row 37 or 38 | USB to the left edge. Wires are soldered on the inner side of the headers, under the ESP32 |
| Microphone | about columns 24 to 30, rows 30 to 36 | Away from the 5 V supply and the triacs |
| Switch terminals, three 2-pin | row 37, columns 36 to 46 | Openings to the bottom edge: four switches, one shared GND, one spare |

ESP32 pins:

| Use | Pin |
|---|---|
| Outputs 1 to 4 | 13, 27, 25, 33 (as wired by the owner, 25 Dec 2026; 12 and 14 were turned down: 12 is read at start-up, 14 is the microphone's clock) |
| Switches 1 to 4 | 16, 17, 18, 19 (inside pull-up, switch to GND) |
| Microphone | SCK 14, WS 15, SD 32, VDD 3V3, L/R and GND to GND, as on the room microphone modules |
| Power | 5 V from the PM01 to VIN, GND to GND |

## Placing, as built

Filled in as each part goes on.

| Part | Holes | Note |
|---|---|---|
| ESP32 headers, 18 holes each | upper (2,27) to (19,27), lower (2,37) to (19,37) | USB to the left edge. The pin rows are 10 holes apart |
| ESP32, 30 pins | plugged into columns 5 to 19 of the headers, so its USB stays inside the board | VIN is at (5,27), 3V3 at (5,37). Expected from there, to be read off the board when wiring: row 27 VIN, GND, 13, 12, 14, 27, 26, 25, 33, 32, 35, 34, VN, VP, EN; row 37 3V3, GND, 15, 2, 4, RX2, TX2, 5, 18, 19, 21, RX0, TX0, 22, 23 |
| Four chip holders | rows 20 and 23; columns 6 to 9, 17 to 20, 30 to 33, 45 to 48 | Notch to the left |
| Four 330 ohm 2 W | rows 12 and 19; columns 6, 17, 30, 45 | Legs left long for the joins |
| Two BT134 (outputs 1 and 2) | rows 10, 12, 14; columns 10 and 21 | Printed side to the left |
| Two BTA16 with heatsink and paste (outputs 3 and 4) | rows 10, 12, 14; columns 34 and 49 | Printed side to the left. Tab to each leg: no beep, so the heatsinks are not live |
| Four 330 ohm 1/4 W | rows 10 and 14; columns 9, 20, 33 and 47 | The fourth is at 47, not 48: at 48 its leg came too close to the heatsink. So output 4's capacitor moves to column 46 |
| Four output terminals | row 2; columns 11 and 13, 22 and 24, 35 and 37, 50 and 52 | Openings to the top edge |
| Two yellow capacitors (outputs 3 and 4) | rows 6 and 10; columns 32 and 46 | Their legs are 4 holes apart, not 6 |
| Two 100 ohm 2 W (outputs 3 and 4) | rows 5 and 12; columns 28 and 42 | Legs left long |
| Mains terminal | (77,12) Live, (77,14) Neutral | Openings to the right |
| Varistor | (60,12) and (60,16) | |
| HLK-PM01 | AC legs (58,19) and (60,19); +Vo (57,32), -Vo (63,32) | One row lower than planned: at row 18 it struck the varistor |
| Fuse holder, on two short wires | wires in (63,12) and (74,12) | Fuse left out for now |
| Four 220 ohm | row 24; columns 2 and 6, 13 and 17, 26 and 30, 41 and 45 | Legs left long |
| Three switch terminals | row 37; columns 36 and 38, 40 and 42, 44 and 46 | Openings to the bottom edge |
| Microphone INMP441, in two 3-hole headers | row 30: L/R (24), WS (25), SCK (26); row 33: SD (24), VDD (25), GND (26) | Read from the owner's photo and confirmed by him on 25 Dec 2026; the first note had the rows the other way. He wired the pins by their labels |

All parts are on (24 Dec 2026). No join is made yet.

## Joins under the board

Named by part, because the underside is the mirror image. Ticked off as
the owner reports each.

Per output (c = 6, 17, 30, 45):

1. Chip holder's upper-left pin (c,20) to the fat 330 ohm's lower leg (c,19).
2. Chip holder's third upper pin (c+2,20) by wire to the triac's bottom leg (row 14), and the thin 330 ohm's lower leg to the same.
3. Thin 330 ohm's upper leg to the triac's top leg (row 10), and from there by wire to the left pin of the output terminal. On outputs 3 and 4 the capacitor's lower leg joins the same point.
4. Outputs 3 and 4: capacitor's upper leg by wire to the 100 ohm's upper leg.
5. Chip holder's lower-left pin (c,23) to the 220 ohm's right leg (c,24).

Whole board:

6. Fuse wire (74,12) to the mains terminal's Live pin (77,12).
7. Live line along row 12, thick wire: fuse wire (63,12), varistor (60,12), column 58 down to the PM01's AC leg (58,19), then for each output the triac's middle leg, the fat 330 ohm's upper leg and, on 3 and 4, the 100 ohm's lower leg.
8. Neutral: mains terminal (77,14) by wire to the varistor (60,16), and on to the PM01's AC leg (60,19).
9. GND: the second lower pin of each chip holder (c+1,23), the PM01's -Vo (63,32), the ESP32's GND, the microphone's GND and L/R, and the switch terminal pin (44,37).
10. 220 ohm left legs to the ESP32: output 1 to pin 13, 2 to 27, 3 to 25, 4 to 33.
11. PM01 +Vo (57,32) to the ESP32's VIN.
12. Microphone: VDD to 3V3, SD to 32, WS to 15, SCK to 14.
13. Switch terminal pins (36,37), (38,37), (40,37), (42,37) to ESP32 pins 16, 17, 18, 19. (46,37) stays free.

Done by 25 Dec 2026, as the owner reported: joins 1 to 5 on all four
outputs, 6, 8, 10 and 11, the PM01's two AC legs (to the varistor's two
legs), and of 9 the four chip holders, -Vo and the ESP32's GND beside
VIN. Still open: the live line to the four outputs (7, left for last at
his wish), the rest of 9, and 12 and 13.

All joins are reported done on 25 Dec 2026, the live line to all four
outputs and the four switch wires included. The fifth and sixth switch
terminal pins are joined and go to the PM01's -Vo (owner's idea: two
screws for the switches' shared wire). The fuse's wire to the live line
had been missed and was added after the owner noticed it. The gate
wires and the wires to the output terminals run on the component side.
Seen in the owner's photos; the single joins could not be checked from
them. Not powered yet.

## Dry tests with the multimeter, no power (25 Dec 2026, all passed)

Done by the owner, fuse in its holder.

- No beep: live to neutral at the mains terminal; +Vo to -Vo; mains
  terminal's live pin to the ESP32's GND; live pin to each output
  terminal (no output stuck on).
- Beep, from the mains terminal's live pin: the middle leg of all four
  triacs, the upper leg of all four fat 330 ohm, the lower leg of both
  100 ohm.
- Beep: each triac's top leg to the left pin of its output terminal.
- Beep, from the ESP32's GND: the second lower pin of all four chip
  holders, -Vo, switch terminal pins 5 and 6, the microphone's GND and
  L/R. +Vo to VIN.
- Beep: switch terminal pins 1 to 4 to RX2 (16), TX2 (17), 18, 19; the
  microphone's SD to 32, SCK to 14, WS to 15, VDD to 3V3.
- About 220 ohm: pins 13, 27, 25, 33 to the lower-left pin of chip
  holders 1 to 4.

Not tested this way: the gate wires, the dampers, the neutral to the
PM01.

## First power (25 Dec 2026)

- By USB, off the mains, with `firmware/appliance`: the typed commands
  `1 on`, `1 off`, `all on`, `all off` work; the ESP32's blue light
  follows.
- On the mains, USB out: the ESP32 starts from the board's own 5 V
  supply, and a lamp on output 1 follows wall switch 1.

Not tried yet: outputs 2, 3 and 4 on the mains, a fan on a heavy
output, heat, the microphone, Wi-Fi.

## Firmware with Wi-Fi and voice (written 25 Dec 2026)

`firmware/appliance` is now the microphone firmware with the switching
added ("appliance-2"). It compiles; it has not run on the board yet.
To check on the board: it joins the Wi-Fi and shows up in the "Over"
tab; the tab's buttons switch each output; the microphone is heard
live; a spoken command switches; the outputs stay as they were through
an update over Wi-Fi.

## On the board, 25 Dec 2026

With `firmware/appliance` ("appliance-2"), tried by the owner:

- It joins the Wi-Fi and shows up in the "Over" tab; the tab's buttons
  switch the outputs.
- Voice commands switch, from near and from the far side of the room,
  off the mains (by USB) and on the mains.
- All four outputs switch a 15 W LED bulb on the mains, and all four
  wall switches work by the rule.
- On the two heavy outputs (3 and 4) the LED bulb glows very dimly
  when off. That is the damper: its capacitor lets about 7 mA pass at
  230 V. Expected, and told beforehand; LED lamps belong on outputs 1
  and 2.

Not tried yet: a fan on a heavy output, heat, the outputs holding
through an update over Wi-Fi.
