"""Platform-neutral media player selection, MIDI dispatch helpers, and backend protocol."""

from __future__ import annotations

import importlib
import logging
import sys
from dataclasses import dataclass
from typing import Protocol, cast

from nativmix.utils.midi_binding import KIND_CC, KIND_NOTE, MidiKey, normalize_kind

logger = logging.getLogger(__name__)

ACTION_PLAY_PAUSE = "play_pause"
ACTION_NEXT = "next"
ACTION_PREVIOUS = "previous"
ACTION_STOP = "stop"
MEDIA_ACTIONS = (ACTION_PLAY_PAUSE, ACTION_NEXT, ACTION_PREVIOUS, ACTION_STOP)

MediaBinding = tuple[int, int] | tuple[int, str, int]


def binding_key(binding: MediaBinding | tuple[int, ...] | tuple[int, str, int]) -> MidiKey:
    """Normalize a CC pair or ``(channel, kind, number)`` triple."""
    if len(binding) == 2:
        return (int(binding[0]), KIND_CC, int(binding[1]))
    return (int(binding[0]), normalize_kind(str(binding[1])), int(binding[2]))


def event_is_press(kind: str, value: int) -> bool:
    """CC buttons fire at 127; Note On fires when velocity is above 0."""
    if normalize_kind(kind) == KIND_NOTE:
        return int(value) > 0
    return int(value) == 127


@dataclass(frozen=True)
class Player:
    service: str
    status: str


class MediaBackend(Protocol):
    def list_players(self) -> list[Player]: ...

    def send(self, service: str, action: str) -> bool: ...


def select_player(players: list[Player], previous: str | None) -> Player | None:
    ordered = sorted(players, key=lambda player: player.service)
    playing = [player for player in ordered if player.status == "Playing"]
    pool = playing or ordered
    remembered = next((player for player in pool if player.service == previous), None)
    if remembered is not None:
        return remembered
    paused = [player for player in pool if player.status == "Paused"]
    return next(iter(paused or pool), None)


def media_action_for_cc(
    midi_channel: int,
    cc: int,
    value: int,
    media_bindings: dict[str, MediaBinding],
    kind: str = KIND_CC,
) -> str | None:
    """Return the media action for a press, or None on release or mismatch."""
    kind = normalize_kind(kind)
    if not event_is_press(kind, value):
        return None
    pair = (int(midi_channel), kind, int(cc))
    for action, binding in media_bindings.items():
        if binding_key(binding) == pair:
            return action
    return None


def media_binding_conflict(
    action: str,
    midi_channel: int,
    cc: int,
    media_bindings: dict[str, MediaBinding],
    occupied: set[tuple[int, int] | MidiKey | int],
    kind: str = KIND_CC,
) -> str | None:
    """Return a conflicting media action, ``occupied``, or None.

    Volume, mute, and crossfader occupy exact keys. Profile-switch CCs are
    stored as ints and match any MIDI channel, CC only.
    """
    kind = normalize_kind(kind)
    pair = (int(midi_channel), kind, int(cc))
    for other_action, binding in media_bindings.items():
        if other_action == action:
            continue
        if binding_key(binding) == pair:
            return other_action
    occupied_keys = {_occupied_key(item) for item in occupied}
    if pair in occupied_keys:
        return "occupied"
    if kind == KIND_CC and (int(cc) in occupied or (int(midi_channel), int(cc)) in occupied):
        return "occupied"
    return None


def _occupied_key(item: tuple[int, int] | MidiKey | int) -> tuple[int, int] | MidiKey | int:
    if isinstance(item, int):
        return item
    if len(item) == 2:
        return (int(item[0]), KIND_CC, int(item[1]))
    return (int(item[0]), normalize_kind(str(item[1])), int(item[2]))


def dispatch_media_cc(
    midi_channel: int,
    cc: int,
    value: int,
    media_bindings: dict[str, MediaBinding],
    backend: MediaBackend,
    previous: str | None,
    kind: str = KIND_CC,
) -> str | None:
    """Send the matched media action to the selected player.

    Returns the player service on success so the caller can remember it.
    Release, mismatch, a missing player, or a failed send returns None.
    """
    action = media_action_for_cc(midi_channel, cc, value, media_bindings, kind=kind)
    if action is None:
        return None
    player = select_player(backend.list_players(), previous)
    if player is None:
        logger.debug("No media player available for %s", action)
        return None
    if backend.send(player.service, action):
        return player.service
    logger.debug("Media backend failed to send %s to %s", action, player.service)
    return None


def collect_occupied_media_bindings(
    volume_mappings: dict[tuple[int, int], int] | set[tuple[int, int]],
    mute_mappings: dict[tuple[int, int] | MidiKey, int] | set[tuple[int, int] | MidiKey],
    crossfader_binding: tuple[int | None, int],
    profile_ccs: list[int | None] | tuple[int | None, ...],
) -> set[MidiKey | int]:
    """Build the occupied set used by media Learn conflict checks.

    Volume and crossfader occupy CC keys. Mute keys include message kind.
    Profile-switch CCs are ints and match any MIDI channel.
    """
    occupied: set[MidiKey | int] = set()
    for midi_channel, cc in volume_mappings:
        occupied.add((int(midi_channel), KIND_CC, int(cc)))
    for key in mute_mappings:
        occupied.add(binding_key(key))
    crossfader_cc, crossfader_channel = crossfader_binding
    if crossfader_cc is not None:
        occupied.add((int(crossfader_channel), KIND_CC, int(crossfader_cc)))
    for profile_cc in profile_ccs:
        if profile_cc is not None:
            occupied.add(int(profile_cc))
    return occupied


def media_cc_blocks_other_handlers(
    midi_channel: int,
    cc: int,
    media_bindings: dict[str, MediaBinding],
    learn_active: bool,
    kind: str = KIND_CC,
) -> bool:
    """True when media Learn is waiting or this pair is a media binding."""
    if learn_active:
        return True
    pair = (int(midi_channel), normalize_kind(kind), int(cc))
    return any(binding_key(binding) == pair for binding in media_bindings.values())


def profile_learn_blocked_by_media(
    midi_channel: int,
    cc: int,
    media_bindings: dict[str, MediaBinding],
    learn_active: bool,
    consumed: bool,
) -> bool:
    """True when this CC already finished media Learn/dispatch or is a media key."""
    if consumed:
        return True
    return media_cc_blocks_other_handlers(midi_channel, cc, media_bindings, learn_active)


class NoOpMediaBackend:
    """Fallback backend used when the platform backend is missing."""

    def list_players(self) -> list[Player]:
        return []

    def send(self, service: str, action: str) -> bool:
        logger.debug("No media backend available for %s on %s", action, service)
        return False


def _load_smtc_backend() -> MediaBackend | None:
    try:
        module = importlib.import_module("nativmix.utils.media_smtc")
        backend_cls = getattr(module, "SmtcBackend", None)
        if backend_cls is None:
            logger.debug("SMTC backend class missing")
            return None
        return cast(MediaBackend, backend_cls())
    except Exception as exc:
        logger.debug("SMTC backend unavailable: %s", exc)
        return None


def create_media_backend() -> MediaBackend:
    """Return the platform media backend, or a no-op fallback."""
    if sys.platform.startswith("linux"):
        from nativmix.utils.media_mpris import MprisBackend

        return MprisBackend()
    if sys.platform == "win32":
        backend = _load_smtc_backend()
        if backend is not None:
            return backend
        return NoOpMediaBackend()
    return NoOpMediaBackend()
