"""Standard MIDI file writing, without extra libraries."""

import struct

TICKS_PER_BEAT = 480


def _variable_length(value):
    data = [value & 0x7F]
    value >>= 7
    while value:
        data.insert(0, (value & 0x7F) | 0x80)
        value >>= 7
    return bytes(data)


def write_midi(path, notes, bpm=None, channel=0, per_bar=4, origin=None, power=2):
    """Write notes given as (start seconds, end seconds, midi note, velocity 1-127)."""
    bpm = bpm or 120.0
    ticks_per_second = TICKS_PER_BEAT * bpm / 60.0
    events = []
    if origin is None:
        origin = min((note[0] for note in notes), default=0.0)
    for start, end, midi, velocity in notes:
        on = int(round((start - origin) * ticks_per_second))
        off = max(on + 1, int(round((end - origin) * ticks_per_second)))
        events.append((on, 1, bytes([0x90 | channel, midi, max(1, min(127, int(velocity)))])))
        events.append((off, 0, bytes([0x80 | channel, midi, 0])))
    events.sort(key=lambda event: (event[0], event[1]))
    track = bytearray()
    track += _variable_length(0) + b"\xff\x51\x03" + int(60_000_000 / bpm).to_bytes(3, "big")
    track += _variable_length(0) + b"\xff\x58\x04" + bytes([per_bar, power, 24, 8])
    position = 0
    for tick, _order, message in events:
        track += _variable_length(tick - position) + message
        position = tick
    track += _variable_length(0) + b"\xff\x2f\x00"
    with open(path, "wb") as handle:
        handle.write(b"MThd" + struct.pack(">IHHH", 6, 0, 1, TICKS_PER_BEAT))
        handle.write(b"MTrk" + struct.pack(">I", len(track)) + track)
