"""Shared MIDI binding identity: channel + message kind + number."""

from __future__ import annotations

KIND_CC = "cc"
KIND_NOTE = "note"

MidiKey = tuple[int, str, int]


def normalize_kind(kind: str | None) -> str:
    """Return ``note`` only for an explicit note kind; everything else is CC."""
    return KIND_NOTE if kind == KIND_NOTE else KIND_CC


def cc_key(midi_channel: int, cc: int) -> MidiKey:
    """Build a Control Change binding key."""
    return (int(midi_channel), KIND_CC, int(cc))
