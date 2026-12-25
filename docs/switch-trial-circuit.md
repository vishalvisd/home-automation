# Switch trial on the desk: the circuit

The first-step circuit of the silent wall-switch trial: one channel,
one lamp, the wall switch read at low voltage. Drawn for the owner on
9 Dec 2026, before the parts arrived. Nothing is built or tried yet.
The parts are in `docs/switch-trial-parts.md`, the decisions in
`docs/decisions.md` under "Voice-controlled wall switches".

The values are from the standard circuit in the MOC306x datasheet,
written from memory. The leg order of the triacs is the usual one and
must be read off the real parts when they arrive, before soldering.

## The two sides

The MOC3063 opto-coupler is the border. Its legs 1 and 2 belong to the
low-voltage side, its legs 4 and 6 to the mains. Nothing else may join
the two sides: no wire, no shared ground, and on the board at least
two empty holes between them.

## Low-voltage side (3.3 V)

| From | Through | To |
|---|---|---|
| ESP32 GPIO 26 | 220 ohm, 1/4 W | MOC3063 leg 1 |
| MOC3063 leg 2 | | ESP32 GND |
| ESP32 GPIO 27 | the wall switch | ESP32 GND |

GPIO 27 uses the ESP32's own pull-up, so the switch needs no resistor.
GPIO 26 high switches the lamp on.

The firmware's rule is the owner's (9 Dec 2026): the switch stays true
to its position. When it is moved to on, the lamp goes on; when it is
moved to off, the lamp goes off. Moving it to on never switches the
lamp off, and moving it to off never switches it on. A voice command
will later set the lamp whatever the switch's position; the next move
of the switch then sets the lamp to the position the switch is moved
to. The first drawing's rule, any flip reverses the lamp, was
rejected. The wiring is the same for both rules.

At start, and so after a power cut, the lamp takes the switch's
position (owner, 22 Dec 2026).

The sketch for the low-voltage step is `firmware/switch_trial/`
(22 Dec 2026). It has no Wi-Fi: a command typed in Arduino IDE's Serial
Monitor (`on`, `off`, `?`) stands in for the voice command, and the
board's own light shows the lamp. The owner tried it on 22 Dec 2026 on
a bare ESP32 with one wall switch on GPIO 27: the switch, the typed
commands and the restart all behaved by the rule. GPIO 26 itself has
not been tried yet. Before the mains step it must take its command over Wi-Fi
instead, because the Mac's USB cable may not be in the ESP32 then.

GPIO 26 and 27 are chosen because the microphone firmware uses neither
(it has 14, 15 and 32 for the microphone and 2 for the LED), so the
two can later live in one module.

## Mains side (230 V)

| From | Through | To |
|---|---|---|
| Live in | fuse, 3 A | point A |
| Point A | | triac MT2 |
| Point A | 330 ohm, 2 W | MOC3063 leg 6 |
| MOC3063 leg 4 | | triac gate |
| Triac gate | 330 ohm, 1/4 W | triac MT1 |
| Triac MT1 | the lamp | Neutral in |
| Point A | varistor 20D471K | Neutral in |

MOC3063 legs 3 and 5 stay unconnected.

Not in the first step: the spike damper (100 ohm 2 W and 0.1 uF X2 in
a row, across triac MT2 and MT1). Lights are tried without it first;
it is added for the fan.

## Placing on the board (22 Dec 2026)

Proposed, not built yet. The 9 x 15 cm board lies wide, component side
up. Holes are counted from the top-left corner hole: column 1 is the
leftmost, row 1 the topmost. Low voltage is on the left, mains on the
right. Columns 18 and 19 stay empty over the whole board: they are the
gap between the two sides, under the MOC3063.

| Part | Holes (column, row) | Notes |
|---|---|---|
| Screw terminal "ESP32" | (6,8) and (6,10) | Openings to the left edge. Row 8 is GPIO 26, row 10 is GND |
| 220 ohm 1/4 W | (12,8) and (16,8) | |
| 8-pin socket | left legs (17,8) to (17,11), right legs (20,8) to (20,11) | Notch towards the top edge |
| MOC3063 | the upper six holes of the socket | Dot at the top left. Leg 1 is then (17,8), leg 2 (17,9), leg 6 (20,8), leg 4 (20,10) |
| 330 ohm 2 W | (22,8) and (30,8) | |
| Varistor 20D471K | (31,8) and (31,4) | |
| Fuse holder | first leg (34,8), the other along row 8 to the right | Where the second leg lands depends on the holder |
| Screw terminal "MAINS" | three holes right of the fuse holder's far leg: row 8 Live, row 6 Neutral | Openings to the right edge |
| BT134 | (22,14) gate, (24,14) MT2, (26,14) MT1 | Legs spread to every second hole. Printed side towards the top edge, metal back towards the owner |
| 330 ohm 1/4 W | (22,18) and (26,18) | |
| Screw terminal "LAMP" | (26,21) and (28,21) | Opening to the bottom edge. Only (26,21) is used |

The board takes the neutral only for the varistor. The lamp's own
neutral wire does not pass through the board: it meets the mains
neutral in a screw terminal strip beside it. This keeps the neutral
from crossing the live side on the board.

The joins under the board are decided after the owner has placed the
parts loosely and sent a photo, because the real leg spacing of the
fuse holder and the varistor is not known yet.

## Placing on the small board (owner's choice, 22 Dec 2026)

The owner builds the first test on a 30 x 20 hole prototype board he
had, not on the 9 x 15 cm one; the placing above is kept for later.
Only the mains part and the MOC3063 are soldered. The ESP32, the wall
switch and the 220 ohm resistor stay on a breadboard, and two wires run
from it to the board. He goes one part at a time; this table is the
plan and is corrected as parts go in.

Board lying wide, component side up, holes counted from the top-left
corner (column 1 to 30, row 1 to 20). Columns 5 and 6 stay empty.

| Part | Holes (column, row) | Notes |
|---|---|---|
| 8-pin socket | left legs (4,5) to (4,8), right legs (7,5) to (7,8) | Notch to the top edge. MOC3063 in the upper six holes: leg 1 (4,5), leg 2 (4,6), leg 6 (7,5), leg 4 (7,7) |
| Screw terminal "ESP32" | (1,5) and (1,7) | Openings to the left. (1,5) is GPIO 26 through the 220 ohm on the breadboard, (1,7) is GND |
| 330 ohm 2 W | (9,5) and (16,5) | Moved one hole wider on the board: the part is that long |
| Varistor | (17,5) and (17,1) | |
| Fuse holder | first leg (20,5), the other along row 5, about (29,5) | |
| Screw terminal "MAINS" | (30,5) Live and (30,3) Neutral | Openings to the right |
| BT134 | (9,11) gate, (11,11) MT2, (13,11) MT1 | Legs spread, printed side to the top edge |
| 330 ohm 1/4 W | (9,15) and (13,15) | |
| Screw terminal "LAMP" | (13,18) and (15,18) | Opening to the bottom. Only (13,18) is used |

As built on 23 Dec 2026 (photo checked): all parts sit as in the table
and face the right way. One difference: the fuse holder's pins were too
wide for the holes, so the owner left the fuse out and put a wire in
its place. The trial board therefore has no fuse of its own; only the
house's breaker stands behind it. The owner accepts this for the trial.
A fuse can still go in the live wire outside the board.

First mains test, 24 Dec 2026: it works. The bulb was a 15 W LED bulb (the owner has no filament bulb). With the bulb on the board
and the board on the mains, the wall switch and the typed `on` and
`off` commands both switch the bulb, by the owner's rule. The triac is
the BT134, with no heatsink and no spike damper. The owner ran the
ESP32 from the laptop through a USB hub, not from a phone charger, and
left the test LED off the breadboard: side by side with the chip's own
LED behind one resistor it stayed dark, because the chip's LED needs
less voltage. The 15 W LED bulb is fully dark when off and steady when on (seen in a dim room). Not tried yet: smaller LED lamps, the fan, heat at larger loads.

## Finding the legs

- MOC3063: a dot or notch marks leg 1. With the dot at the top left,
  legs 1, 2, 3 run down the left side and 4, 5, 6 up the right side,
  so leg 6 faces leg 1. In the 8-pin socket the chip sits at one end
  and the two holes at the other end stay empty.
- Triac (BT134 and BTA16), printed side facing you, legs down: left is
  MT1, middle is MT2, right is the gate. The parts that arrived are
  marked "PH 600E BT134" (BT134-600E) and "BTA16 600B" (22 Dec 2026),
  and both types have this leg order.
- How to tell them apart: the BTA16 is the larger one with a metal tab
  and a hole at the top. The BT134 is the small one with no hole.
- The BT134's bare metal back is joined to MT2, so it is at mains
  voltage. The BTA16's tab is insulated by its type; these were bought
  as generic parts, so check it once with the multimeter beeper (tab to
  each leg, no beep) before a heatsink is screwed on.

## Order of the first tests

1. Low-voltage side alone, no mains anywhere near: an ordinary LED
   and the 220 ohm resistor in place of the MOC3063, to see that
   GPIO 26 follows the switch: on when it is moved to on, off when it
   is moved to off.
2. The whole board, still unplugged: checked against the tables above
   with the multimeter's beeper, and that the two sides do not beep
   to each other.
3. Mains, with the filament bulb as the lamp, the board in its box,
   the ESP32 powered from a phone charger and never from the Mac.
4. Then the LED lamps (glow when off, flicker when on), then the fan
   with the spike damper.
