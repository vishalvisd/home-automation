# The appliance's enclosure

Agreed with the owner on 25 Dec 2026. He prints it at home (Ender-3 V3
KE, bed 220 x 220 mm) and has another tool draw the STL files from the
instruction below. Printed and installed; the appliance works in it
(told by the owner).

## What the owner decided

- Two pieces: a base (floor and four walls in one piece) and a flat
  cover held by screws.
- The base is screwed to the wall first, through four holes in its
  floor. Then the wired board goes in, then the cover.
- The board rests on four solid blocks, one under each corner, 10 mm
  along the board's long side and 20 mm along its short side. He drives
  screws through the board's own corner holes into the blocks; the
  holes are not at even distances, so the blocks have no holes.
- One big wire opening, in the right short wall. The wires run inside
  the box to their terminals, so there is room for them beside the
  board's two long edges.
- Small holes in the cover above the microphone: 70 mm from the
  board's left edge, 22 mm from its long edge on the ESP32's side.
- As thin as the parts allow, walls thin.

## Measured by the owner

Board 206 x 100 mm. Tallest part about 30 mm above the board. Joints
and wires up to about 10 mm under it.

## Instruction for the drawing tool

Design a two-part enclosure for a circuit board, for FDM printing, and
give two STL files: `base.stl` and `cover.stl`. All sizes in mm.

Axes: X along the long side, Y along the short side, Z up. Origin at
the outer bottom-left corner of the base, on the surface that lies on
the print bed.

BASE (one piece: floor and four walls)
- Outer size: X 218, Y 136, Z 47.
- Floor 2 thick. Walls 2 thick. So the cavity is X 2 to 216, Y 2 to
  134, and 45 high (Z 2 to 47).
- Outer vertical corners rounded, radius 3.
- The circuit board is 206 x 100 x 1.6 and will lie flat at X 3 to
  209, Y 16 to 116, with its underside at Z 13. Do not model the
  board. This leaves a wire channel 14 wide along the low-Y wall
  (Y 2 to 16), a wire channel 18 wide along the high-Y wall (Y 116 to
  134) and a 7 gap at the high-X end.
- Four board blocks: solid boxes rising from the floor, Z 2 to 13,
  each 10 in X and 20 in Y, one under each corner of the board and
  flush with the board's two edges at that corner:
    X 3 to 13,    Y 16 to 36
    X 3 to 13,    Y 96 to 116
    X 199 to 209, Y 16 to 36
    X 199 to 209, Y 96 to 116
  No holes in them.
- Wire opening: a rectangular notch through the high-X wall (the wall
  at X 216 to 218), from Y 11 to Y 125, from Z 10 up to the top rim
  (open at the top, the cover closes it).
- Six cover posts: vertical cylinders, diameter 8, from the floor to
  the rim (Z 2 to 47), merged into the nearest wall, each with a
  centred pilot hole of diameter 2.6, 14 deep from the top. Centres:
    (6, 6), (6, 130), (212, 6), (212, 130), (107, 6), (107, 130)
- Four wall-fixing holes through the floor, diameter 4.5, centres:
    (45, 9), (175, 9), (45, 125), (175, 125)
- No other holes, no vents, no text.

COVER (flat plate)
- X 218, Y 136, 2 thick, same rounded corners as the base, so it lies
  on the base's rim.
- Six through holes of diameter 3.4 at the six cover post centres
  given above, each countersunk on the outer face to diameter 6.5.
- Microphone holes: seven through holes of diameter 2, one at
  (73, 38) and six evenly on a circle of radius 5 around it.
- Give the cover in the same X and Y as the base (not mirrored), lying
  flat for printing with its outer face up.

PRINTING
- Both parts print without supports: the base floor down, the cover
  flat.
- Check: both meshes watertight, the base 218 x 136 x 47, the cover
  218 x 136 x 2.

## Why these numbers

- 218 mm long is the most the 220 mm bed takes. With a 206 mm board
  that leaves 7 mm at the opening's end, so the room for wires is
  beside the long edges instead.
- Height: 2 floor, 11 under the board, 1.6 board, 30 parts, about 2
  spare, 2 cover: 49 mm with the cover on.
- Cover screws: 3 mm self-tapping, into 2.6 mm pilot holes.
- No vents: with the 3 A fuse the triacs and the supply give off a
  few watts at most.

Assumed, to be checked on the board: the output terminals' wire
openings face the board's top edge, the switch terminals' the bottom
edge, the mains terminal's the right edge.
