"""
Join MP4 clips by merging their indexes, without ffmpeg.

An MP4 clip is a small index (which picture and sound piece lies where,
and when it is shown) followed by the pictures and the sound. This reads
only the index of each clip, writes one index for all of them, and then
passes on the pictures and sound of every clip as they are. Nothing is
decoded or converted, so it costs the Pi no more than sending the clips
one by one.

Because the new index is made before anything is sent, the size of the
joined file is known in advance, and the file can be sent piece by
piece as it is read.

A clip is read through a small "reader" (its name, its size, and a way
to get bytes from it), so the same code joins clips on the USB disk and
clips in Backblaze.

Tried on 29 Nov 2026 against ffmpeg's own join of real clips of three
cameras: the same pictures and sound, with the same times. Checked by
tests/check_recordings.py.
"""

import struct
import sys
from array import array
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Protocol


# How much of a clip is read to find its index. The cameras' clips have
# the index at the front and it is 25 to 70 KB for three minutes.
HEAD_BYTES = 256 * 1024

COPY_BYTES = 1024 * 1024
FOUR_GB = 0xFFFFFFFF


class ClipError(Exception):
    """This clip cannot be read."""


class JoinError(Exception):
    """These clips cannot be joined."""


class ClipReader(Protocol):
    """Where a clip's bytes come from."""

    name: str
    size: int

    def read(self, start: int, count: int) -> bytes:
        """count bytes from start, all at once."""

    def pieces(self, start: int, count: int) -> Iterator[bytes]:
        """The same bytes, piece by piece."""


class FileClip:
    """A clip in a file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.name = path.name
        self.size = path.stat().st_size

    def read(self, start: int, count: int) -> bytes:
        with self.path.open("rb") as handle:
            handle.seek(start)
            return handle.read(count)

    def pieces(self, start: int, count: int) -> Iterator[bytes]:
        with self.path.open("rb") as handle:
            handle.seek(start)

            while count:
                piece = handle.read(min(COPY_BYTES, count))

                if not piece:
                    return

                count -= len(piece)
                yield piece


# ----------------------------------------------------------------------
# Reading boxes
# ----------------------------------------------------------------------

def _whole_boxes(data: bytes, start: int, end: int):
    """The boxes inside data[start:end]: (name, where the box starts,
    where its content starts, where the box ends)."""

    position = start

    while position + 8 <= end:
        size, name = struct.unpack_from(">I4s", data, position)
        header = 8

        if size == 1:
            size = struct.unpack_from(">Q", data, position + 8)[0]
            header = 16
        elif size == 0:
            size = end - position

        if size < header or position + size > end:
            raise ClipError("the index is damaged")

        yield name, position, position + header, position + size
        position += size


def _boxes(data: bytes, start: int, end: int):
    """The same without the start of the box."""

    for name, _start, content, box_end in _whole_boxes(data, start, end):
        yield name, content, box_end


def _find(data: bytes, start: int, end: int, name: bytes):
    """Content range of the first box with this name, or None."""

    for found, content, box_end in _boxes(data, start, end):
        if found == name:
            return content, box_end

    return None


def _need(data: bytes, start: int, end: int, name: bytes):
    found = _find(data, start, end, name)

    if found is None:
        raise ClipError(f"the index has no '{name.decode()}' part")

    return found


def _numbers(data: bytes, start: int, count: int, code: str) -> array:
    """count big-endian numbers from data, as an array."""

    numbers = array(code)
    numbers.frombytes(data[start:start + count * numbers.itemsize])

    if len(numbers) != count:
        raise ClipError("the index is damaged")

    if sys.byteorder == "little":
        numbers.byteswap()

    return numbers


def _packed(numbers: array) -> bytes:
    """The array as big-endian bytes."""

    if sys.byteorder == "little":
        numbers = array(numbers.typecode, numbers)
        numbers.byteswap()

    return numbers.tobytes()


def _pairs(data: bytes, start: int, count: int, width: int) -> list[tuple]:
    values = _numbers(data, start, count * width, "I")
    return [tuple(values[i:i + width]) for i in range(0, len(values), width)]


def _box(name: bytes, *parts: bytes) -> bytes:
    content = b"".join(parts)
    return struct.pack(">I4s", 8 + len(content), name) + content


# ----------------------------------------------------------------------
# One clip
# ----------------------------------------------------------------------

@dataclass
class Track:
    """The index of the picture or the sound of one clip."""

    kind: bytes                        # b"vide" or b"soun"
    timescale: int                     # time units in a second
    descriptions: list[bytes]          # how the pictures or sound are coded
    durations: list[tuple[int, int]]   # (how many pieces, length of each)
    shifts: list[tuple[int, int]] | None   # shown later than decoded
    shifts_version: int
    key_pieces: array | None           # pieces a player can start from
    chunk_runs: list[tuple[int, int, int]]
    sizes: array                       # bytes of every piece
    offsets: array                     # where every chunk lies in the file
    group_description: bytes | None    # sound only: "roll" group
    group_type: bytes
    groups: list[tuple[int, int]] | None
    delay: Fraction                    # seconds before the first piece
    skip: int                          # time units left out at the front

    @property
    def pieces(self) -> int:
        return len(self.sizes)

    @property
    def length(self) -> int:
        return sum(count * each for count, each in self.durations)


@dataclass
class Clip:
    reader: ClipReader
    file_type: bytes        # the "ftyp" box
    index: bytes            # the "moov" box content
    movie_timescale: int
    tracks: list[Track]
    data_start: int         # where the pictures and sound start
    data_bytes: int

    @property
    def seconds(self) -> Fraction:
        """Length of the clip: the longest of its tracks."""

        return max(
            track.delay + Fraction(track.length - track.skip, track.timescale)
            for track in self.tracks
        )


def _read_track(index: bytes, start: int, end: int, movie_timescale: int) -> Track:
    media = _need(index, start, end, b"mdia")

    header, _ = _need(index, *media, b"mdhd")
    timescale = struct.unpack_from(">I", index, header + (20 if index[header] else 12))[0]

    handler, _ = _need(index, *media, b"hdlr")
    kind = index[handler + 8:handler + 12]

    table = _need(index, *_need(index, *media, b"minf"), b"stbl")

    # How the pictures or sound are coded.
    content, box_end = _need(index, *table, b"stsd")
    descriptions = [
        index[entry_start:entry_end]
        for _name, entry_start, _content, entry_end
        in _whole_boxes(index, content + 8, box_end)
    ]

    content, _ = _need(index, *table, b"stts")
    count = struct.unpack_from(">I", index, content + 4)[0]
    durations = _pairs(index, content + 8, count, 2)

    shifts = None
    shifts_version = 0
    found = _find(index, *table, b"ctts")

    if found is not None:
        content = found[0]
        shifts_version = index[content]
        count = struct.unpack_from(">I", index, content + 4)[0]
        shifts = _pairs(index, content + 8, count, 2)

    key_pieces = None
    found = _find(index, *table, b"stss")

    if found is not None:
        content = found[0]
        count = struct.unpack_from(">I", index, content + 4)[0]
        key_pieces = _numbers(index, content + 8, count, "I")

    content, _ = _need(index, *table, b"stsc")
    count = struct.unpack_from(">I", index, content + 4)[0]
    chunk_runs = _pairs(index, content + 8, count, 3)

    content, _ = _need(index, *table, b"stsz")
    same_size, count = struct.unpack_from(">II", index, content + 4)

    if same_size:
        sizes = array("I", [same_size]) * count
    else:
        sizes = _numbers(index, content + 12, count, "I")

    found = _find(index, *table, b"co64")

    if found is not None:
        content = found[0]
        count = struct.unpack_from(">I", index, content + 4)[0]
        offsets = _numbers(index, content + 8, count, "Q")
    else:
        content, _ = _need(index, *table, b"stco")
        count = struct.unpack_from(">I", index, content + 4)[0]
        offsets = array("Q", _numbers(index, content + 8, count, "I"))

    # Sound only: ffmpeg marks every sound piece as needing the one
    # before it ("roll" group). Kept when it has the simple shape.
    group_description = None
    group_type = b""
    groups = None
    assignment = _find(index, *table, b"sbgp")

    for name, box_start, _content, box_end in _whole_boxes(index, *table):
        if name == b"sgpd" and assignment is not None and index[assignment[0]] == 0:
            content = assignment[0]
            count = struct.unpack_from(">I", index, content + 8)[0]
            group_description = index[box_start:box_end]
            group_type = index[content + 4:content + 8]
            groups = _pairs(index, content + 12, count, 2)
            break

    # The edit list: an empty edit is a wait before the first piece, and
    # the first real edit says where in the track to start.
    delay = Fraction(0)
    skip = 0
    edits = _find(index, start, end, b"edts")

    if edits is not None:
        found = _find(index, *edits, b"elst")

        if found is not None:
            content = found[0]
            version = index[content]
            count = struct.unpack_from(">I", index, content + 4)[0]
            position = content + 8

            for _ in range(count):
                if version == 1:
                    length, media_time = struct.unpack_from(">Qq", index, position)
                    position += 20
                else:
                    length, media_time = struct.unpack_from(">Ii", index, position)
                    position += 12

                if media_time == -1:
                    delay += Fraction(length, movie_timescale)
                else:
                    skip = media_time
                    break

    return Track(
        kind=kind,
        timescale=timescale,
        descriptions=descriptions,
        durations=durations,
        shifts=shifts,
        shifts_version=shifts_version,
        key_pieces=key_pieces,
        chunk_runs=chunk_runs,
        sizes=sizes,
        offsets=offsets,
        group_description=group_description,
        group_type=group_type,
        groups=groups,
        delay=delay,
        skip=skip,
    )


def read_clip(reader: ClipReader) -> Clip:
    """Read the index of one clip. Raises ClipError if it has none."""

    try:
        return _read_clip(reader)
    except (struct.error, IndexError) as error:
        raise ClipError("the index is damaged") from error


def _read_clip(reader: ClipReader) -> Clip:
    file_bytes = reader.size
    head = reader.read(0, min(file_bytes, HEAD_BYTES))

    def at(position: int, count: int) -> bytes:
        """Bytes of the clip: from what is read already, or fetched."""

        if position + count <= len(head):
            return head[position:position + count]

        return reader.read(position, count)

    # The outer boxes of the file: name -> [(position, header, size)].
    outer: dict[bytes, list[tuple[int, int, int]]] = {}
    position = 0

    while position + 8 <= file_bytes:
        start = at(position, min(16, file_bytes - position))
        size, name = struct.unpack_from(">I4s", start)
        header = 8

        if size == 1:
            size = struct.unpack_from(">Q", start, 8)[0]
            header = 16
        elif size == 0:
            size = file_bytes - position

        if size < header or position + size > file_bytes:
            raise ClipError("the file is cut short")

        outer.setdefault(name, []).append((position, header, size))
        position += size

    if b"moov" not in outer or b"mdat" not in outer or b"ftyp" not in outer:
        raise ClipError("the file has no index")

    position, header, size = outer[b"ftyp"][0]
    file_type = at(position, size)

    position, header, size = outer[b"moov"][0]
    index = at(position + header, size - header)

    if len(index) != size - header:
        raise ClipError("the file is cut short")

    movie_header, _ = _need(index, 0, len(index), b"mvhd")
    movie_timescale = struct.unpack_from(
        ">I", index, movie_header + (20 if index[movie_header] else 12)
    )[0]

    tracks = [
        _read_track(index, content, box_end, movie_timescale)
        for name, content, box_end in _boxes(index, 0, len(index))
        if name == b"trak"
    ]

    if not tracks or not any(track.pieces for track in tracks):
        raise ClipError("the file has no picture or sound")

    # Everything from the start of the first data box to the end of the
    # last one is passed on as it is.
    data_boxes = outer[b"mdat"]
    data_start = data_boxes[0][0] + data_boxes[0][1]
    data_end = data_boxes[-1][0] + data_boxes[-1][2]

    for track in tracks:
        if track.offsets and not (
            data_start <= min(track.offsets) and max(track.offsets) < data_end
        ):
            raise ClipError("the index points outside the file")

    return Clip(
        reader=reader,
        file_type=file_type,
        index=index,
        movie_timescale=movie_timescale,
        tracks=tracks,
        data_start=data_start,
        data_bytes=data_end - data_start,
    )


# ----------------------------------------------------------------------
# The joined index
# ----------------------------------------------------------------------

def _after_length(data: bytes, position: int) -> int:
    """Step over the length of a descriptor (one to four bytes)."""

    for _ in range(4):
        position += 1
        if not data[position - 1] & 0x80:
            break

    return position


def _coding(description: bytes, kind: bytes) -> bytes:
    """
    The description without its bitrate figures. ffmpeg works those out
    for every clip, so two clips of the same stream never have the very
    same description, though they are coded the same way.
    """

    try:
        if kind == b"vide":
            fixed = 8 + 78
        elif kind == b"soun":
            version = struct.unpack_from(">H", description, 16)[0]
            fixed = 8 + 28 + {0: 0, 1: 16, 2: 36}[version]
        else:
            return description

        blank = bytearray(description)

        for name, _start, content, box_end in _whole_boxes(description, fixed, len(description)):
            if name == b"btrt":
                blank[content:box_end] = bytes(box_end - content)

            elif name == b"esds" and description[content + 4] == 3:
                position = _after_length(description, content + 5)
                flags = description[position + 2]
                position += 3
                if flags & 0x80:
                    position += 2
                if flags & 0x40:
                    position += 1 + description[position]
                if flags & 0x20:
                    position += 2

                if description[position] == 4:
                    position = _after_length(description, position + 1)
                    # buffer size, highest bitrate, average bitrate
                    blank[position + 2:position + 13] = bytes(11)

        return bytes(blank)

    except (ClipError, IndexError, KeyError, struct.error):
        return description


def _append_run(runs: list[list[int]], count: int, value: int) -> None:
    if runs and runs[-1][1] == value:
        runs[-1][0] += count
    else:
        runs.append([count, value])


def _stretch_last(runs: list[list[int]], by: int) -> int:
    """Make the last piece longer (or shorter) by this much; it stays
    at least one time unit long. Returns the change really made."""

    count, each = runs[-1]
    new = max(1, each + by)

    if new == each:
        return 0

    if count > 1:
        runs[-1][0] -= 1
        runs.append([1, new])
    else:
        runs[-1][1] = new

    return new - each


@dataclass
class _Joined:
    """One track of the joined file, collected over all clips."""

    descriptions: list[bytes]
    codings: list[bytes]
    durations: list[list[int]]
    shifts: list[list[int]] | None
    shifts_version: int
    key_pieces: array | None
    chunk_runs: list[tuple[int, int, int]]
    sizes: array
    offsets: array
    group_description: bytes | None
    groups: list[list[int]] | None
    group_type: bytes
    length: int


def _join_track(clips: list[Clip], number: int, data_starts: list[int]) -> _Joined:
    first = clips[0].tracks[number]
    parts = [clip.tracks[number] for clip in clips]

    has_shifts = any(part.shifts is not None for part in parts)
    has_keys = any(part.key_pieces is not None for part in parts)
    same_groups = all(
        part.groups is not None and part.group_description == first.group_description
        for part in parts
    )

    joined = _Joined(
        descriptions=[],
        codings=[],
        durations=[],
        shifts=[] if has_shifts else None,
        shifts_version=max(part.shifts_version for part in parts),
        key_pieces=array("I") if has_keys else None,
        chunk_runs=[],
        sizes=array("I"),
        offsets=array("Q"),
        group_description=first.group_description if same_groups else None,
        groups=[] if same_groups else None,
        group_type=first.group_type,
        length=0,
    )

    clip_start = Fraction(0)    # where this clip starts in the joined file
    pieces = 0
    chunks = 0

    for clip, part, data_start in zip(clips, parts, data_starts):
        # Where this clip's first piece belongs on the joined track, so
        # that picture and sound stay together in every clip. The
        # difference to where the track has got to is given to the last
        # piece of the clip before.
        if joined.durations:
            wanted = (
                round((clip_start + part.delay - first.delay) * part.timescale)
                - part.skip + first.skip
            )
            joined.length += _stretch_last(joined.durations, wanted - joined.length)

        for count, each in part.durations:
            _append_run(joined.durations, count, each)

        joined.length += part.length

        if joined.shifts is not None:
            for count, shift in part.shifts or [(part.pieces, 0)]:
                _append_run(joined.shifts, count, shift)

        if joined.key_pieces is not None:
            keys = part.key_pieces
            if keys is None:
                keys = range(1, part.pieces + 1)
            joined.key_pieces.extend(key + pieces for key in keys)

        # A clip coded differently from the ones before (a camera
        # setting changed) gets a description of its own.
        description_numbers = []

        for description in part.descriptions:
            coding = _coding(description, part.kind)
            if coding not in joined.codings:
                joined.codings.append(coding)
                joined.descriptions.append(description)
            description_numbers.append(joined.codings.index(coding) + 1)

        for first_chunk, per_chunk, description in part.chunk_runs:
            run = (first_chunk + chunks, per_chunk, description_numbers[description - 1])

            if not joined.chunk_runs or joined.chunk_runs[-1][1:] != run[1:]:
                joined.chunk_runs.append(run)

        joined.sizes.extend(part.sizes)
        move = data_start - clip.data_start
        joined.offsets.extend(offset + move for offset in part.offsets)

        if joined.groups is not None:
            for count, group in part.groups:
                _append_run(joined.groups, count, group)

        pieces += part.pieces
        chunks += len(part.offsets)
        clip_start += clip.seconds

    return joined


def _with_length(name: bytes, content: bytes, length: int) -> bytes:
    """A movie, track or media header with a new length. It is written
    in the wide form when the length needs it."""

    wide = content[0] == 1
    width = 8 if wide else 4
    times = content[4:4 + 2 * width]
    position = 4 + 2 * width
    between = 8 if name == b"tkhd" else 4      # track id + reserved, or timescale
    middle = content[position:position + between]
    rest = content[position + between + width:]

    if wide or length > FOUR_GB:
        if not wide:
            times = b"\0\0\0\0" + times[:4] + b"\0\0\0\0" + times[4:]
        return _box(name, b"\x01", content[1:4], times, middle, struct.pack(">Q", length), rest)

    return _box(name, content[:4], times, middle, struct.pack(">I", length), rest)


def _edit_list(delay: int, skip: int, shown: int) -> bytes:
    """Edit list in movie time units: wait, then play from 'skip'."""

    edits = []

    if delay:
        edits.append((delay, -1))

    edits.append((shown, skip))

    if max(delay, skip, shown) > 0x7FFFFFFF:
        body = b"".join(struct.pack(">QqI", length, start, 0x10000) for length, start in edits)
        version = 1
    else:
        body = b"".join(struct.pack(">IiI", length, start, 0x10000) for length, start in edits)
        version = 0

    return _box(b"edts", _box(b"elst", struct.pack(">II", version << 24, len(edits)), body))


def _table(joined: _Joined, wide_offsets: bool) -> bytes:
    def runs(name: bytes, version: int, entries, code: str = ">II") -> bytes:
        return _box(
            name,
            struct.pack(">II", version << 24, len(entries)),
            b"".join(struct.pack(code, *entry) for entry in entries),
        )

    parts = [
        _box(b"stsd", struct.pack(">II", 0, len(joined.descriptions)), *joined.descriptions),
        runs(b"stts", 0, joined.durations),
    ]

    if joined.key_pieces is not None:
        parts.append(_box(
            b"stss",
            struct.pack(">II", 0, len(joined.key_pieces)),
            _packed(joined.key_pieces),
        ))

    if joined.shifts is not None:
        code = ">Ii" if joined.shifts_version == 1 else ">II"
        parts.append(runs(b"ctts", joined.shifts_version, joined.shifts, code))

    parts.append(runs(b"stsc", 0, joined.chunk_runs, ">III"))
    parts.append(_box(
        b"stsz",
        struct.pack(">III", 0, 0, len(joined.sizes)),
        _packed(joined.sizes),
    ))

    if wide_offsets:
        parts.append(_box(
            b"co64",
            struct.pack(">II", 0, len(joined.offsets)),
            _packed(joined.offsets),
        ))
    else:
        parts.append(_box(
            b"stco",
            struct.pack(">II", 0, len(joined.offsets)),
            _packed(array("I", joined.offsets)),
        ))

    if joined.groups is not None:
        parts.append(joined.group_description)
        parts.append(_box(
            b"sbgp",
            struct.pack(">I", 0), joined.group_type,
            struct.pack(">I", len(joined.groups)),
            b"".join(struct.pack(">II", *entry) for entry in joined.groups),
        ))

    return _box(b"stbl", *parts)


def _rebuild(data: bytes, start: int, end: int, change: dict) -> bytes:
    """The boxes of data[start:end] again, each one either copied or
    made new by change[name](content start, box end). A change that
    returns b"" removes the box."""

    parts = []

    for name, box_start, content, box_end in _whole_boxes(data, start, end):
        if name in change:
            parts.append(change[name](content, box_end))
        else:
            parts.append(data[box_start:box_end])

    return b"".join(parts)


def _index(clips: list[Clip], tracks: list[_Joined], wide_offsets: bool) -> bytes:
    """The index ("moov" box) of the joined file, made from the first
    clip's index with new tables and lengths."""

    first = clips[0]
    index = first.index
    movie_timescale = first.movie_timescale

    shown = []      # length of every track on the screen, movie time units
    for part, joined in zip(first.tracks, tracks):
        seconds = Fraction(joined.length - part.skip, part.timescale)
        shown.append(round(seconds * movie_timescale))

    delays = [round(part.delay * movie_timescale) for part in first.tracks]
    movie_length = max(delay + length for delay, length in zip(delays, shown))

    track_number = -1

    def track(content: int, box_end: int) -> bytes:
        nonlocal track_number
        track_number += 1
        number = track_number
        part = first.tracks[number]
        joined = tracks[number]

        def media(content: int, box_end: int) -> bytes:
            def information(content: int, box_end: int) -> bytes:
                return _box(b"minf", _rebuild(index, content, box_end, {
                    b"stbl": lambda _content, _end: _table(joined, wide_offsets),
                }))

            return _box(b"mdia", _rebuild(index, content, box_end, {
                b"mdhd": lambda content, box_end: _with_length(
                    b"mdhd", index[content:box_end], joined.length),
                b"minf": information,
            }))

        edit_list = b""
        if delays[number] or part.skip:
            edit_list = _edit_list(delays[number], part.skip, shown[number])

        return _box(b"trak", _rebuild(index, content, box_end, {
            b"tkhd": lambda content, box_end: _with_length(
                b"tkhd", index[content:box_end], delays[number] + shown[number]) + edit_list,
            b"edts": lambda _content, _end: b"",
            b"mdia": media,
        }))

    return _box(b"moov", _rebuild(index, 0, len(index), {
        b"mvhd": lambda content, box_end: _with_length(
            b"mvhd", index[content:box_end], movie_length),
        b"trak": track,
    }))


# ----------------------------------------------------------------------
# The plan for one joined file
# ----------------------------------------------------------------------

@dataclass
class JoinPlan:
    head: bytes                                  # file type, index, data header
    parts: list[tuple[ClipReader, int, int]]     # (clip, from, how many bytes)
    total_bytes: int
    seconds: float | None                        # None when it is not known
    left_out: list[tuple[str, str]]              # (clip name, why)

    def pieces(self) -> Iterator[bytes]:
        """The joined file, piece by piece."""

        if self.head:
            yield self.head

        for reader, start, count in self.parts:
            for piece in reader.pieces(start, count):
                count -= len(piece)
                yield piece

            if count:
                raise JoinError(f"{reader.name} could not be read to its end")


def read_clips(readers: list[ClipReader]) -> tuple[list[Clip], list[tuple[str, str]]]:
    """The indexes of these clips, and the clips that have none."""

    clips: list[Clip] = []
    left_out: list[tuple[str, str]] = []

    for reader in readers:
        try:
            clips.append(read_clip(reader))
        except ClipError as error:
            left_out.append((reader.name, str(error)))

    return clips, left_out


def plan_join(
    clips: list[Clip],
    left_out: list[tuple[str, str]] | None = None,
) -> JoinPlan:
    """Work out the joined file of these clips, in the order given."""

    if not clips:
        raise JoinError("No clip in this time can be read")

    first = clips[0]

    for clip in clips[1:]:
        same = len(clip.tracks) == len(first.tracks) and all(
            mine.kind == theirs.kind and mine.timescale == theirs.timescale
            for mine, theirs in zip(clip.tracks, first.tracks)
        )

        if not same:
            raise JoinError(
                f"{clip.reader.name} has other tracks than {first.reader.name}: "
                "picture or sound was added or removed in between. "
                "Pick a time on one side of that change."
            )

    data_bytes = sum(clip.data_bytes for clip in clips)

    # The index is made twice: its size decides where the data starts.
    # Files over 4 GB need the wide kind of offsets, which is larger.
    wide = False

    while True:
        tracks = [
            _join_track(clips, number, [0] * len(clips))
            for number in range(len(first.tracks))
        ]
        index_bytes = len(_index(clips, tracks, wide))
        data_header = 16 if data_bytes + 8 > FOUR_GB else 8
        first_data = len(first.file_type) + index_bytes + data_header

        if wide or first_data + data_bytes <= FOUR_GB:
            break

        wide = True

    data_starts = []
    position = first_data

    for clip in clips:
        data_starts.append(position)
        position += clip.data_bytes

    tracks = [
        _join_track(clips, number, data_starts)
        for number in range(len(first.tracks))
    ]
    index = _index(clips, tracks, wide)

    if len(index) != index_bytes:
        raise JoinError("The joined index came out with another size")

    if data_header == 16:
        header = struct.pack(">I4sQ", 1, b"mdat", data_bytes + 16)
    else:
        header = struct.pack(">I4s", data_bytes + 8, b"mdat")

    return JoinPlan(
        head=first.file_type + index + header,
        parts=[(clip.reader, clip.data_start, clip.data_bytes) for clip in clips],
        total_bytes=first_data + data_bytes,
        seconds=float(sum(clip.seconds for clip in clips)),
        left_out=list(left_out or []),
    )


def plan_plain_join(readers: list[ClipReader]) -> JoinPlan:
    """
    Clips that may simply be put one after the other: the MPEG-TS
    (.ts) clips of the retired ESP32 cameras.
    """

    if not readers:
        raise JoinError("No clip in this time can be read")

    return JoinPlan(
        head=b"",
        parts=[(reader, 0, reader.size) for reader in readers],
        total_bytes=sum(reader.size for reader in readers),
        seconds=None,
        left_out=[],
    )
