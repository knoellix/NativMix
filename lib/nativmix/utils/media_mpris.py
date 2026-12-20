"""Linux and Flatpak MPRIS media backend via the session bus."""

from __future__ import annotations

import logging
from typing import Protocol

from PyQt6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

from nativmix.utils.media_control import (
    ACTION_NEXT,
    ACTION_PLAY_PAUSE,
    ACTION_PREVIOUS,
    ACTION_STOP,
    Player,
)

logger = logging.getLogger(__name__)

# Keep GUI-thread MPRIS calls short so a hung player cannot freeze the mixer.
MPRIS_DBUS_TIMEOUT_MS = 500

MPRIS_PREFIX = "org.mpris.MediaPlayer2."
MPRIS_PATH = "/org/mpris/MediaPlayer2"
MPRIS_PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
_PROPERTIES_IFACE = "org.freedesktop.DBus.Properties"
_PLAYBACK_STATUS = "PlaybackStatus"

_ACTION_METHODS = {
    ACTION_PLAY_PAUSE: "PlayPause",
    ACTION_NEXT: "Next",
    ACTION_PREVIOUS: "Previous",
    ACTION_STOP: "Stop",
}


class MprisBus(Protocol):
    def is_connected(self) -> bool: ...

    def list_names(self) -> list[str]: ...

    def get_playback_status(self, service: str) -> str | None: ...

    def call_player_method(self, service: str, method: str) -> bool: ...


def _unwrap_dbus_value(raw: object) -> object:
    value = raw.variant() if hasattr(raw, "variant") else raw
    return value.variant() if hasattr(value, "variant") else value


def apply_mpris_dbus_timeout(iface: object) -> None:
    """Bound a QtDBus interface to ``MPRIS_DBUS_TIMEOUT_MS`` when supported."""
    setter = getattr(iface, "setTimeout", None)
    if not callable(setter):
        logger.debug("MPRIS D-Bus interface has no setTimeout")
        return
    setter(MPRIS_DBUS_TIMEOUT_MS)


class QtMprisBus:
    """Session-bus adapter that talks to MPRIS players through QtDBus."""

    def is_connected(self) -> bool:
        return bool(QDBusConnection.sessionBus().isConnected())

    def list_names(self) -> list[str]:
        bus = QDBusConnection.sessionBus()
        iface = bus.interface()
        if iface is None:
            raise RuntimeError("session bus interface unavailable")
        apply_mpris_dbus_timeout(iface)
        reply = iface.registeredServiceNames()
        if not reply.isValid():
            logger.debug("MPRIS registeredServiceNames failed: %s", reply.error().message())
            raise RuntimeError(reply.error().message())
        return [str(name) for name in reply.value()]

    def get_playback_status(self, service: str) -> str | None:
        bus = QDBusConnection.sessionBus()
        props = QDBusInterface(service, MPRIS_PATH, _PROPERTIES_IFACE, bus)
        apply_mpris_dbus_timeout(props)
        reply: QDBusMessage = props.call("Get", MPRIS_PLAYER_IFACE, _PLAYBACK_STATUS)
        if reply.type() == QDBusMessage.MessageType.ErrorMessage:
            logger.debug("MPRIS PlaybackStatus error for %s: %s", service, reply.errorMessage())
            return None
        args = reply.arguments()
        if not args:
            return None
        value = _unwrap_dbus_value(args[0])
        if value is None:
            return None
        return str(value)

    def call_player_method(self, service: str, method: str) -> bool:
        bus = QDBusConnection.sessionBus()
        player = QDBusInterface(service, MPRIS_PATH, MPRIS_PLAYER_IFACE, bus)
        apply_mpris_dbus_timeout(player)
        if not player.isValid():
            logger.debug(
                "MPRIS player interface invalid for %s: %s",
                service,
                player.lastError().message(),
            )
            return False
        reply: QDBusMessage = player.call(method)
        if reply.type() == QDBusMessage.MessageType.ErrorMessage:
            logger.debug("MPRIS %s failed for %s: %s", method, service, reply.errorMessage())
            return False
        return True


class MprisBackend:
    """Control MPRIS players on the session bus."""

    def __init__(self, bus: MprisBus | None = None) -> None:
        self._bus: MprisBus = bus if bus is not None else QtMprisBus()

    def list_players(self) -> list[Player]:
        try:
            if not self._bus.is_connected():
                logger.debug("MPRIS: session bus not connected")
                return []
            players: list[Player] = []
            for name in self._bus.list_names():
                if not name.startswith(MPRIS_PREFIX):
                    continue
                try:
                    status = self._bus.get_playback_status(name)
                except Exception as exc:
                    logger.debug("MPRIS: PlaybackStatus failed for %s: %s", name, exc)
                    continue
                if not status:
                    continue
                players.append(Player(name, str(status)))
            return players
        except Exception as exc:
            logger.debug("MPRIS: list_players failed: %s", exc)
            return []

    def send(self, service: str, action: str) -> bool:
        method = _ACTION_METHODS.get(action)
        if method is None:
            logger.debug("MPRIS: unknown action %s", action)
            return False
        try:
            if not self._bus.is_connected():
                logger.debug("MPRIS: session bus not connected")
                return False
            return bool(self._bus.call_player_method(service, method))
        except Exception as exc:
            logger.debug("MPRIS: send %s to %s failed: %s", action, service, exc)
            return False
