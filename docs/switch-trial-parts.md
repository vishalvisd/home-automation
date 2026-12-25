# Switch trial on the desk: parts and compromises

The parts for the first trial of a silent wall-switch module (one
channel on a desk, see `docs/decisions.md`, "Voice-controlled wall
switches"). The owner orders online, one part at a time, and wants a
record of every place where the part found is not the part first asked
for. Started 8 Dec 2026. Nothing is ordered until the list is complete.

## In the cart

| Shop | Qty | Part as listed | Used for |
|---|---|---|---|
| Quartz Components | 4 | MOC3063 Zero Cross Triac Optocoupler, DIP-6 | Between the ESP32 and the mains |
| Quartz Components | 4 | BT134 600V 4A TRIAC, TO-220 | The switch for lights |
| Quartz Components | 3 | BTA16 TRIAC 1000V 16A | The switch for the fan and the load tests |
| Quartz Components | 6 | 8 Pin DIP IC Base/Socket | Holds an opto-coupler so it can be swapped |
| Quartz Components | 6 | 330E ohm 2 Watt Resistor | Mains side of the opto-coupler |
| Quartz Components | 1 pack of 10 | 330 ohm, 1/4 Watt Resistor, 1% | Triac gate |
| Quartz Components | 2 packs of 4 | 100 Ohm 2 Watt Resistor | Spike damper |
| Quartz Components | 6 | 0.1uF 310V AC Polyester Box Capacitor (X2-104K) | Spike damper for the fan. Two in a row make 0.05 uF, for a test in between |
| Quartz Components | 4 | VCRR 20D471K 300VAC RMS 20mm Metal Oxide MOV Varistor | Swallows mains spikes before they reach the triac |
| Quartz Components | 10 | 3A 250V Glass Cartridge Fuse - 5x20mm | Cuts the mains when something goes wrong; several will blow in the trial |
| Quartz Components | 3 | Fuse Holder PCB Mountable 20x5mm Fuse Clip with Hinged Cap | Holds the fuse on the board, with a cap over the live metal |
| Quartz Components | 3 | TO-220 Aluminum Heatsink | Carries the triac's heat away, for finding the load limit |
| Quartz Components | 1 pack of 4 | M3 x 10mm Phillips Head Bolt | Fixes the triac to the heatsink |
| Quartz Components | 1 pack of 4 | M3 Hex Nut with 2mm height | Same, in case the heatsink's hole has no thread |
| Quartz Components | 10 | EL817C Optocoupler/Phototransistor IC - DIP-4 Package | Tells the ESP32 that a wall switch on mains wiring was flipped; needed from the second step of the trial on |
| Quartz Components | 2 packs of 10 | 100K ohm, 1/4 Watt Resistor with 1% tolerance | Brings the mains down to the tiny current the EL817C needs; three in a row for each switch |
| Quartz Components | 12 | 2 Pin PCB Mount Terminal Block (Screw type) - 5mm Pitch | Fixes the mains wires to the board, and lets them be taken off again |
| Quartz Components | 2 | 9x15cm Double Sided Universal PCB Prototype Board | The board the circuit is soldered on; mains never goes on a plug-in breadboard |
| Quartz Components | 1 pack of 10 | 220 ohm, 1/4 Watt Resistor with 5% tolerance | Between the ESP32 and the MOC3063 |
| Quartz Components | 2 packs of 5 | 1N4007 Diode | Spares; the owner has about 20 at home and restocks |
| Quartz Components | 1 | Heat Sink Paste - Thermal Compound 10gms box | Spare; the owner has some at home and restocks |

The owner showed his Quartz cart on 9 Dec 2026. It holds everything
above except the fuse holder (3 pieces), which was not in it yet; he
was told.

## From the local electrical shop, unless already at home

The owner buys common electrical items nearby, not online, where they
cost more (9 Dec 2026). He is checking which of these he has; the
"State" column is filled in as he says.

| Qty | Item | Used for | State |
|---|---|---|---|
| 2 | Batten lamp holder, the kind his bulbs fit (B22 pin type or E27 screw type) | Holds the lamp under test | Has at least what the first mains test needs (22 Dec 2026) |
| 1 | Filament bulb, 40 or 60 W | The simplest first load | Has at least what the first mains test needs (22 Dec 2026) |
| 1 | Filament bulb, 100 or 200 W | A larger plain load, for the first heat readings | To check |
| 1 each | LED bulbs: the smallest he uses (a 0.5 W night lamp if he has one) and a 9 W | The flicker and glow test | To check |
| 5 m each | Flexible mains wire, 1 sq mm, red and black | All mains wiring on the desk | Has at least what the first mains test needs (22 Dec 2026) |
| 2 | 3-pin plug top, 6 A | Mains in, and a spare | Has at least what the first mains test needs (22 Dec 2026) |
| 2 | Plastic junction box, about 4 x 4 inch, with lid | Covers the mains part of the board | Has at least what the first mains test needs (22 Dec 2026) |
| 1 | Extension board with its own switch | One switch that kills the whole trial | Has at least what the first mains test needs (22 Dec 2026) |
| 1 | Bell push of the same make as his wall switches | To try a push-button style of control; can wait | To check |
| 1 | 30 mA RCCB (earth-leakage breaker), 2-pole, 25 A, with a small box, only if the distribution board has none | Cuts the power if current flows through a person. Protects him, not the circuit | The owner thinks one was fitted with the rooftop solar (9 Dec 2026). Not confirmed that it is a 30 mA one or that it covers the desk's socket: to be tried with its Test button and a lamp in that socket |
| 1 roll | Insulation tape | | Has it (22 Dec 2026) |

Tools and other things to have at hand: a spare ESP32 board; a phone
charger or power bank with its cable, to power the ESP32 (never the
Mac's USB while the mains is connected); jumper wires; a multimeter; no
thermometer (owner, 9 Dec 2026: he will not buy one; the triac's heat
is judged by switching the power off and touching it); a table fan or other spare fan as the fan load;
soldering iron, wire stripper, insulated screwdriver, line tester.

## Compromises

Where the part in the cart is not the part first asked for.

| Asked for | In the cart | What it may cost | To do about it |
|---|---|---|---|
| BT136-600 (sold out at Quartz) | BT134 600V 4A. Arrived marked "PH 600E BT134" (22 Dec 2026): a BT134-600E, the kind with a sensitive gate, which the MOC3063 drives easily | Same 4 A, 600 V class. The body has no metal tab with a hole, so no heatsink can be screwed on. Not needed for lights. Its bare metal back is at mains voltage | None for the trial. For the real module choose by what the trial shows |
| BTA16-600B | "BTA16 TRIAC 1000V 16A", brand generic. Arrived marked "BTA16 600B" with the ST mark (22 Dec 2026): the part first asked for | None left on paper: 600 V, not the 1000 V of the title, which is enough. It is the kind that needs the spike damper with a fan, as planned. Bought as generic, so the insulated tab is still to be checked with the multimeter beeper | Beeper between the metal tab and each leg: no beep means the tab is insulated |
| 6-pin IC socket | 8-pin IC socket | Nothing. Two holes stay empty | None |
| 47 ohm 1 W resistor | 100 ohm 2 W | Inside the range given (39 to 100 ohm), at its top | None |
| 0.01 uF 275 VAC X2 capacitor, the spike damper for lights | Nothing: the trial goes without it (owner, 9 Dec 2026) | Quartz sells X2 capacitors only as 0.1 uF, and its "10nF 1KV ceramic" is not an X2 safety capacitor, so it is not taken. A 0.1 uF damper lets about 7 mA pass while the switch is off, which can make a small LED lamp glow; 0.01 uF lets a tenth of that pass | Lights are tried with no damper first, then with two 0.1 uF in a row (0.05 uF, about 3.5 mA) or three (0.033 uF, about 2.4 mA). Buy the 0.01 uF X2 for the real module, or sooner if another shop is needed anyway |
| Varistor 10D471K or 14D471K (10 or 14 mm disc) | 20D471K (20 mm disc), maker VCRR | Same voltage. The larger disc takes larger spikes, so nothing is lost electrically; it only needs more room | None for the trial. For the enclosure, look for the 10 or 14 mm disc |
| Glass fuse 5x20 mm, 2 A, 250 V, fast | "3A 250V Glass Cartridge Fuse - 5x20mm", brand generic, described as fast acting. The shop's 2 A fuse is the slow kind ("T", anti-surge) and was taken out again; the owner found the 3 A one | 3 A instead of 2 A: it lets a little more through before it melts, and leaves room for load tests up to about 2.5 A. A fast fuse saves the BTA16 in a short circuit; the small BT134 will most likely still die first, with any glass fuse. A glass fuse is also not made to cut a hard short across the mains; the house's own breaker stands behind it | Read the stamp on the metal cap when it arrives: "F3A" or "F3.15A" is fast. For the real module a fast fuse with a ceramic body (high breaking capacity), from a named maker |
| PC817 opto-coupler (sold out at Quartz) | EL817C. Arrived marked "PC817" (22 Dec 2026) | Nothing: it is the same part under either name. The shop's description was read on 9 Dec 2026: DIP-4, 5000 V between its two sides. Which grade arrived is not known; it does not matter for reading a switch | None |
| 100 kilo-ohm 1 W resistor, one for each switch | 100K 1/4 W, three in a row for each switch | Not a step down. One 1/4 W resistor is not made to stand the full mains voltage; three in a row share it, about 77 V and 0.06 W each, well inside what each can take. Spreading the voltage over several resistors is the usual way | None |
| Screw terminal rated 250 V or more, 10 A or more | "2 Pin PCB Mount Terminal Block (Screw type) - 5mm Pitch", brand generic | The listing gives no voltage or current rating. Blocks of this shape are commonly rated 300 V and 10 A or more, but that is not confirmed for this one | Fine for the trial's small loads. For the real module, a terminal with its rating printed in a datasheet |
| Single-sided dot board, about 10 x 15 cm, 3 pieces (every brown one is sold out at Quartz) | Green double-sided prototype board, 9 x 15 cm, 2 pieces | The material is the better one (glass epoxy). But every hole has a copper ring on both sides, joined through the hole, and the rings sit close together. So the gap between two mains points is small unless holes are left empty between them, and a soldered part is harder to take out again. Two boards instead of three, as they cost Rs. 108 each | On the mains part, leave at least two empty holes (about 7 mm) between points that are not meant to be joined. The circuit drawing will show the placing |

Every part so far is sold as "generic", with no maker named. That is
acceptable on a desk. For a module that goes into a wall, and for
anything sold to a customer, the parts that touch the mains (triac,
opto-coupler, safety capacitors, fuse) should come from a distributor
that names the maker and gives the datasheet.

## Already at home

- Thermal paste for the heatsink (owner, 9 Dec 2026).
- Heat-shrink tube (owner, 9 Dec 2026).
- Spare wall switches of the kind in his boards (owner, 9 Dec 2026). The manual input for the trial.
- Diode 1N4007, about 20 pieces (owner, 9 Dec 2026). It protects the opto-coupler that reads the wall switch.
- 20 A 2-way screw terminal strip, about 10 pieces (owner, 9 Dec 2026). It joins two mains wires off the board.

## Not found yet

Nothing at the moment.

## Dropped from the first list

| Part | Why it is not needed any more |
|---|---|
| Insulating pad and bush for the heatsink | The BTA16's tab is insulated by itself, and the BT134 in the cart has no tab to mount |
| Transistor BC547 | Only needed with MOC3061 or MOC3041. The MOC3063 found is driven by the ESP32 directly |
