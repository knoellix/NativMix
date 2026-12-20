"""Match, conflict, cooldown, and platform launch helpers for MIDI user commands."""

from __future__ import annotations

import logging
import subprocess
import sys
from collections.abc import Callable

from nativmix.utils.media_control import binding_key, event_is_press
from nativmix.utils.midi_binding import KIND_CC, MidiKey, normalize_kind
from nativmix.utils.paths import is_flatpak

logger = logging.getLogger(__name__)

COMMAND_COOLDOWN_S = 0.5

CommandRunner = Callable[[list[str]], object]


def _as_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise TypeError(f"not an int: {value!r}")
    return int(value)


def _command_binding(entry: dict[str, object]) -> MidiKey | None:
    """Return the command binding key, or None when the command is unbound."""
    if "midi_channel" not in entry or "kind" not in entry or "number" not in entry:
        return None
    try:
        return binding_key((_as_int(entry["midi_channel"]), str(entry["kind"]), _as_int(entry["number"])))
    except (TypeError, ValueError):
        logger.debug("Ignoring malformed command binding: %s", entry)
        return None


def _occupied_key(item: tuple[int, int] | MidiKey | int) -> tuple[int, int] | MidiKey | int:
    if isinstance(item, int):
        return item
    if len(item) == 2:
        return (int(item[0]), KIND_CC, int(item[1]))
    return (int(item[0]), normalize_kind(str(item[1])), int(item[2]))


def _is_occupied(
    midi_channel: int,
    number: int,
    occupied: set,
    kind: str,
) -> bool:
    pair = (int(midi_channel), kind, int(number))
    occupied_keys = {_occupied_key(item) for item in occupied}
    if pair in occupied_keys:
        return True
    if kind == KIND_CC and (int(number) in occupied or (int(midi_channel), int(number)) in occupied):
        return True
    return False


def command_for_event(
    midi_channel: int,
    number: int,
    value: int,
    commands: list[dict[str, object]],
    kind: str = KIND_CC,
) -> str | None:
    """Return the matching command id on a press, or None on release or mismatch."""
    if not event_is_press(kind, value):
        return None
    pair = (int(midi_channel), normalize_kind(kind), int(number))
    for entry in commands:
        binding = _command_binding(entry)
        if binding == pair:
            command_id = entry.get("id")
            if not isinstance(command_id, str) or not command_id:
                logger.debug("Matched command is missing a valid id: %s", entry)
                continue
            return command_id
    return None


def command_binding_conflict(
    command_id: str,
    midi_channel: int,
    number: int,
    commands: list[dict[str, object]],
    occupied: set,
    kind: str = KIND_CC,
) -> str | None:
    """Return another command id, ``occupied``, or None.

    Occupied may contain ``(channel, kind, number)`` triples, legacy
    ``(channel, cc)`` pairs, or profile CC ints. Profile CC ints occupy CC
    only, on any MIDI channel. The same command id learning its current
    binding is not a conflict.
    """
    kind = normalize_kind(kind)
    pair = (int(midi_channel), kind, int(number))
    if _is_occupied(midi_channel, number, occupied, kind):
        return "occupied"
    for entry in commands:
        other_id = entry.get("id")
        if other_id == command_id:
            continue
        if _command_binding(entry) == pair:
            if not isinstance(other_id, str) or not other_id:
                logger.debug("Conflicting command is missing a valid id: %s", entry)
                continue
            return other_id
    return None


class CommandCooldown:
    """Per-command cooldown gate. Ignored presses do not reset the timer."""

    def __init__(self, cooldown_s: float = COMMAND_COOLDOWN_S) -> None:
        self._cooldown_s = float(cooldown_s)
        self._last: dict[str, float] = {}

    def allow(self, command_id: str, now: float) -> bool:
        previous = self._last.get(command_id)
        if previous is not None and (now - previous) < self._cooldown_s:
            return False
        self._last[command_id] = now
        return True


def command_argv(command: str, *, platform: str, flatpak: bool) -> list[str] | None:
    """Return the platform argv for a user command, or None when empty."""
    stripped = command.strip()
    if not stripped:
        return None
    if platform == "win32":
        return ["cmd.exe", "/c", stripped]
    argv = ["/bin/sh", "-c", stripped]
    if flatpak:
        return ["flatpak-spawn", "--host", *argv]
    return argv


def _default_runner(argv: list[str]) -> None:
    subprocess.Popen(argv, start_new_session=True)


def launch_user_command(command: str, *, runner: CommandRunner | None = None) -> bool:
    """Start a user command without waiting. Return False on empty or spawn failure."""
    argv = command_argv(command, platform=sys.platform, flatpak=is_flatpak())
    if argv is None:
        logger.debug("Skipping empty user command")
        return False
    spawn = runner if runner is not None else _default_runner
    try:
        spawn(argv)
    except OSError:
        logger.warning("Failed to start user command: %s", command, exc_info=True)
        return False
    return True
