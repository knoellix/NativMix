"""
Process name resolver for NativMix.

Implements Rule 2: The Electron/Chromium PID Hack (extended with Flatpak support).

Many applications (Discord, Spotify, VS Code, Chrome) register their audio
streams under generic names like "Chromium", "WEBRTC VoiceEngine" or
"chromium". This module resolves the *real* application name by reading
/proc/<PID>/cmdline and walking up the process tree (PPID).

For Flatpak-packaged apps (Spotify from Flathub, etc.) the cmdline often
contains a generic bwrap/flatpak launcher path. In those cases we read
/proc/<PID>/root/.flatpak-info to extract the application ID.

Resolution order (per PID, then repeated for each PPID ancestor):
---------------------------------------------------------------
1. Specific binary basename (not a generic browser helper).
2. ``--user-data-dir`` path → path-fragment map (component match).
3. ``--app-id`` → Electron / Flatpak ID maps.
4. Flatpak: ``/proc/<pid>/root/.flatpak-info`` → ``[Application] name=``.
5. Path hints: cmdline tokens + one pass over open FDs (same fragment list).
6. Generic browser binary (``chrome`` / ``chromium`` / …) as late fallback.
7. Caller Pulse/PipeWire display-name fallback if nothing matched.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

from nativmix.utils.paths import is_flatpak

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Known application profiles
# ---------------------------------------------------------------------------

#: Path / config-dir fragments → display name.
#: Longer / more specific fragments first (canary/ptb before ``discord``).
#: Used for ``--user-data-dir``, cmdline tokens, and open-FD paths.
_PATH_FRAGMENTS: tuple[tuple[str, str], ...] = (
    ("discordcanary", "Discord Canary"),
    ("discordptb", "Discord PTB"),
    ("vesktop", "Vesktop"),
    ("discord", "Discord"),
    ("spotify", "Spotify"),
    ("slack", "Slack"),
    ("signal", "Signal"),
    ("rekord", "RE-KORD"),
    ("re-kord", "RE-KORD"),
    ("vscode", "VS Code"),
    ("whatsapp", "WhatsApp"),
    ("telegram", "Telegram"),
    ("element", "Element"),
    # TeamSpeak before "teams": /opt/teamspeak3 must not match Microsoft Teams.
    ("teamspeak3", "TeamSpeak"),
    ("teamspeak", "TeamSpeak"),
    ("teams", "Microsoft Teams"),
    ("zoom", "Zoom"),
    ("brave", "Brave"),
    ("vivaldi", "Vivaldi"),
    ("opera", "Opera"),
    ("google-chrome", "Google Chrome"),
    ("chromium", "Chromium"),
    ("chrome", "Google Chrome"),
    ("edge", "Microsoft Edge"),
    ("code", "VS Code"),
)

#: Maps --app-id values (Electron) to human-readable names.
_APP_ID_MAP: dict[str, str] = {
    "com.spotify.client": "Spotify",
    "com.discordapp.Discord": "Discord",
    "com.discordapp.discord": "Discord",
    "com.microsoft.teams": "Microsoft Teams",
    "com.slack.Slack": "Slack",
    "com.github.atom": "Atom",
    "com.rekord.app": "RE-KORD",
}

#: Maps Flatpak application IDs (from .flatpak-info → [Application] name=)
#: to human-readable names.  Keys are case-insensitive exact matches.
_FLATPAK_APP_MAP: dict[str, str] = {
    "com.spotify.client": "Spotify",
    "com.discordapp.discord": "Discord",
    "com.discordapp.discordcanary": "Discord Canary",
    "com.discordapp.discordptb": "Discord PTB",
    "com.valvesoftware.steam": "Steam",
    "com.slack.slack": "Slack",
    "us.zoom.zoom": "Zoom",
    "org.signal.signal": "Signal",
    "org.telegram.desktop": "Telegram",
    "im.riot.riot": "Element",
    "im.fluffychat.fluffychat": "FluffyChat",
    "com.microsoft.teams": "Microsoft Teams",
    "com.github.atom": "Atom",
    "com.visualstudio.code": "VS Code",
    "com.vscodium.codium": "VSCodium",
    "com.brave.browser": "Brave",
    "org.chromium.chromium": "Chromium",
    "com.google.chrome": "Google Chrome",
    "org.mozilla.firefox": "Firefox",
    "tv.kodi.kodi": "Kodi",
    "io.mpv.mpv": "mpv",
    "org.videolan.vlc": "VLC",
    "org.gnome.rhythmbox": "Rhythmbox",
    "io.bassi.amberol": "Amberol",
    "com.spotify.spotify": "Spotify",  # alternative bundle ID
    "dev.vencord.vesktop": "Vesktop",
}

#: Maps known binary basenames directly to human-readable names.
_BINARY_MAP: dict[str, str] = {
    "spotify": "Spotify",
    "spotify-bin": "Spotify",  # AUR package name
    "discord": "Discord",
    "discordcanary": "Discord Canary",
    "discordptb": "Discord PTB",
    "slack": "Slack",
    "zoom": "Zoom",
    "signal-desktop": "Signal",
    "telegram-desktop": "Telegram",
    "element-desktop": "Element",
    "teamspeak3": "TeamSpeak",
    "teamspeak": "TeamSpeak",
    "ts3client": "TeamSpeak",
    "ts3client_linux_amd64": "TeamSpeak",
    "teams": "Microsoft Teams",
    "code": "VS Code",
    "brave": "Brave Browser",
    "brave-bin": "Brave Browser",  # AUR
    "opera": "Opera",
    "vivaldi-stable": "Vivaldi",
    "chrome": "Google Chrome",
    "google-chrome-stable": "Google Chrome",
    "chromium": "Chromium",
    "firefox": "Firefox",
    "mpv": "mpv",
    "vlc": "VLC",
    "rhythmbox": "Rhythmbox",
    "clementine": "Clementine",
    "audacious": "Audacious",
    "strawberry": "Strawberry",
    "rekord": "RE-KORD",
    "re-kord": "RE-KORD",
    "vesktop": "Vesktop",
}

#: Browser helpers that often host other apps (Discord) — never finish at step 1.
_GENERIC_BINARIES: frozenset[str] = frozenset(
    {
        "chrome",
        "chromium",
        "google-chrome-stable",
    }
)

#: Path fragments that only identify a real browser via ``--user-data-dir`` / FDs,
#: never via raw cmdline (``/usr/lib/chromium/chrome`` must not become "Chromium"
#: before Discord FD hints run).
_BROWSER_PATH_FRAGMENTS: frozenset[str] = frozenset(
    {
        "chrome",
        "chromium",
        "google-chrome",
        "brave",
        "vivaldi",
        "opera",
        "edge",
    }
)

#: PulseAudio/PipeWire stream names that are never the real application name.
#: Compared via :func:`is_generic_pa_name` (case + whitespace insensitive).
_GENERIC_PA_NAME_RAW: frozenset[str] = frozenset(
    {
        "chromium",
        "chrome",
        "google chrome",
        "webrtc voice engine",
        "webrtc voiceengine",
        "webrtc audio device",
        "webrtc audiodevice",
        "audio client",
        "pipewire",
        "pipewire-media-session",
        "pulseaudio",
        "pulseaudio volume control",
        "pavucontrol",
        "audio-src",
        "audio source",
        "playback",
        "capture",
        "sink-input",
        "output",
        "unknown",
        "",
    }
)


def _normalize_pa_name(name: str) -> str:
    """Lowercase and strip all whitespace for stable generic-name compares."""
    return "".join(name.lower().split())


#: Normalized form of :data:`_GENERIC_PA_NAME_RAW` (no spaces).
_GENERIC_PA_NAMES_NORM: frozenset[str] = frozenset(_normalize_pa_name(n) for n in _GENERIC_PA_NAME_RAW)

#: Public frozenset kept for tests / introspection (raw lowercase entries).
GENERIC_PA_NAMES: frozenset[str] = _GENERIC_PA_NAME_RAW


def is_generic_pa_name(name: str) -> bool:
    """True if *name* is a Pulse/PipeWire label that is not a real app identity."""
    return _normalize_pa_name(name) in _GENERIC_PA_NAMES_NORM


# ---------------------------------------------------------------------------
# /proc helpers
# ---------------------------------------------------------------------------


def _read_cmdline(pid: int) -> list[str] | None:
    """
    Read /proc/<pid>/cmdline and split it on null bytes.

    Returns a list of argument strings, or None if the file cannot be read
    (process already gone, permission denied, etc.).
    """
    try:
        data = Path(f"/proc/{pid}/cmdline").read_bytes()
        # cmdline is null-byte separated; strip trailing null
        return data.rstrip(b"\x00").split(b"\x00")
    except OSError:
        return None


def _read_environ(pid: int) -> dict[str, str]:
    """
    Read /proc/<pid>/environ and return it as a dictionary.
    """
    try:
        data = Path(f"/proc/{pid}/environ").read_bytes()
        env_vars = {}
        for item in data.split(b"\x00"):
            if item:
                try:
                    k, v = item.decode("utf-8", errors="replace").split("=", 1)
                    env_vars[k] = v
                except ValueError:
                    pass
        return env_vars
    except OSError:
        return {}


def _check_fd_for_path(pid: int, target_substring: str) -> bool:
    """
    Check if the process has any open file descriptors pointing to a path
    containing the target_substring.
    """
    fd_dir = Path(f"/proc/{pid}/fd")
    if not fd_dir.exists() or not fd_dir.is_dir():
        return False

    try:
        for fd in fd_dir.iterdir():
            try:
                target = os.readlink(fd)
                if target_substring in target.lower():
                    return True
            except OSError:
                continue
    except OSError:
        pass

    return False


def _path_components(path: str) -> list[str]:
    """Split *path* into lower-cased path components (``/`` and ``\\``)."""
    return [p for p in path.lower().replace("\\", "/").split("/") if p]


def _path_has_fragment(path: str, fragment: str) -> bool:
    """True if *fragment* appears as a full path component in *path*."""
    return fragment.lower() in _path_components(path)


def _path_contains_dir(path: str, directory: str) -> bool:
    """True if *directory* occurs in *path* on a component boundary.

    ``/opt/teams`` matches ``/opt/teams/app`` but not ``/opt/teamspeak3``.
    """
    lower = path.lower().replace("\\", "/")
    needle = directory.lower().replace("\\", "/").rstrip("/")
    if not needle:
        return False
    start = 0
    while True:
        idx = lower.find(needle, start)
        if idx < 0:
            return False
        end = idx + len(needle)
        left_ok = idx == 0 or lower[idx - 1] == "/"
        right_ok = end >= len(lower) or lower[end] == "/"
        if left_ok and right_ok:
            return True
        start = idx + 1


def _path_has_config_fragment(path: str, fragment: str) -> bool:
    """True if *path* contains ``.config/<fragment>`` as a full path component.

    Prevents ``discord`` matching ``.config/discordcanary``.
    """
    lower = path.lower().replace("\\", "/")
    marker = f".config/{fragment.lower()}"
    start = 0
    while True:
        idx = lower.find(marker, start)
        if idx < 0:
            return False
        end = idx + len(marker)
        if end >= len(lower) or lower[end] in "/":
            return True
        start = end


def _iter_fd_targets(pid: int) -> list[str]:
    """Return open FD symlink targets for *pid* (best-effort)."""
    if _proc_provider is None:
        return []
    list_hook = getattr(_proc_provider, "list_fd_targets", None)
    if callable(list_hook):
        try:
            raw = list_hook(pid)
        except Exception:
            raw = None
        if isinstance(raw, list | tuple):
            return [str(t) for t in raw]

    fd_dir = Path(f"/proc/{pid}/fd")
    if not fd_dir.exists() or not fd_dir.is_dir():
        return []
    targets: list[str] = []
    try:
        for fd in fd_dir.iterdir():
            try:
                targets.append(os.readlink(fd))
            except OSError:
                continue
    except OSError:
        pass
    return targets


def _read_status_field(pid: int, field: str) -> str | None:
    """
    Read a single field from /proc/<pid>/status.

    Args:
        pid:   Process ID.
        field: Field name without colon, e.g. "PPid" or "Name".

    Returns:
        The trimmed field value, or None if not found / unreadable.
    """
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="ascii", errors="replace")
    except OSError:
        return None

    for line in text.splitlines():
        if line.startswith(field + ":"):
            return line.split(":", 1)[1].strip()
    return None


def _get_ppid(pid: int) -> int | None:
    """Return the Parent PID of *pid*, or None on failure."""
    value = _read_status_field(pid, "PPid")
    if value is None:
        return None
    try:
        ppid = int(value)
        return ppid if ppid > 1 else None  # PID 1 (systemd/init) is the end
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Flatpak helper
# ---------------------------------------------------------------------------

_FLATPAK_INFO_PATH = "/proc/{pid}/root/.flatpak-info"
_FLATPAK_APP_SECTION = "[Application]"
_FLATPAK_NAME_KEY = "name="


def _read_flatpak_info(pid: int) -> str | None:
    """
    Try to read the Flatpak application ID from /proc/<pid>/root/.flatpak-info.

    This file exists only inside a Flatpak sandbox. It is an INI-style file;
    we look for the [Application] section and extract the ``name=`` value.

    Example content::

        [Application]
        name=com.spotify.Client
        runtime=...

    Args:
        pid: Process ID to inspect.

    Returns:
        Lower-cased Flatpak application ID string, or None if not a Flatpak
        process or if the file cannot be read.
    """
    path = Path(_FLATPAK_INFO_PATH.format(pid=pid))
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None  # not a Flatpak process or cannot access the sandbox root

    in_application_section = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == _FLATPAK_APP_SECTION:
            in_application_section = True
            continue
        if in_application_section:
            if stripped.startswith("["):  # entered a different section
                break
            if stripped.lower().startswith(_FLATPAK_NAME_KEY):
                app_id = stripped[len(_FLATPAK_NAME_KEY) :].strip().lower()
                logger.debug("Flatpak app ID for pid=%d: %s", pid, app_id)
                return app_id

    return None


# ---------------------------------------------------------------------------
# Process info provider — platform abstraction layer
# ---------------------------------------------------------------------------


class _LinuxProcProvider:
    """
    Provides process metadata by reading the Linux ``/proc`` filesystem.

    All methods return safe empty values when the process is gone or when
    access is denied — callers never need to handle ``OSError``.

    To add a Windows implementation: create a ``_WindowsProcProvider`` class
    with the same public interface (using ``psutil`` or Win32 API calls) and
    assign it to :data:`_proc_provider` when ``sys.platform == "win32"``.
    """

    @staticmethod
    def get_cmdline(pid: int) -> list[bytes] | None:
        """Return raw argument bytes from ``/proc/<pid>/cmdline``, or ``None``."""
        return _read_cmdline(pid)

    @staticmethod
    def get_environ(pid: int) -> dict[str, str]:
        """Return the process environment from ``/proc/<pid>/environ``."""
        return _read_environ(pid)

    @staticmethod
    def get_ppid(pid: int) -> int | None:
        """Return the parent PID, or ``None`` on failure or if PID is init."""
        return _get_ppid(pid)

    @staticmethod
    def get_flatpak_app_id(pid: int) -> str | None:
        """Return the lower-cased Flatpak application ID, or ``None``."""
        return _read_flatpak_info(pid)

    @staticmethod
    def check_fd_for_path(pid: int, target_substring: str) -> bool:
        """Return ``True`` if the process has an open fd containing *target_substring*."""
        return _check_fd_for_path(pid, target_substring)


#: Active process-info provider.
#: ``None`` on non-Linux platforms — :func:`resolve_app_name` returns *fallback* immediately.
#: Swap for a ``_WindowsProcProvider`` instance once the Windows backend is ready.
_proc_provider: _LinuxProcProvider | None = _LinuxProcProvider() if sys.platform == "linux" else None


def _resolve_flatpak(pid: int) -> str | None:
    """
    Attempt to resolve the app name via the Flatpak sandbox info file.

    Returns the human-readable name or None.
    """
    if _proc_provider is None:
        return None
    app_id = _proc_provider.get_flatpak_app_id(pid)
    if app_id is None:
        return None
    # Exact match in the Flatpak map (case-insensitive; IDs were lower-cased above)
    name = _FLATPAK_APP_MAP.get(app_id)
    if name:
        return name
    # Fallback: derive a best-effort display name from the last ID component
    # e.g. "org.mozilla.firefox" → "firefox" (better than nothing)
    parts = app_id.rsplit(".", 1)
    if len(parts) == 2:
        return parts[-1].capitalize()
    return None


# ---------------------------------------------------------------------------
# Cmdline argument parsing
# ---------------------------------------------------------------------------

_USER_DATA_DIR_RE = re.compile(r"--user-data-dir=(.+)$")
_APP_ID_RE = re.compile(r"--app-id=(.+)$")
_PATH_TOKEN_RE = re.compile(r"[a-z0-9_.+-]+")


def _extract_flag(args: list[str], pattern: re.Pattern[str]) -> str | None:
    """Return the first capture group of *pattern* matched against any arg."""
    for arg in args:
        m = pattern.match(arg.strip())
        if m:
            return m.group(1).strip()
    return None


def _match_path_fragment(path: str) -> str | None:
    """Match *path* against :data:`_PATH_FRAGMENTS` via full path components."""
    parts = set(_path_components(path))
    for fragment, name in _PATH_FRAGMENTS:
        if fragment in parts:
            return name
    return None


def _match_user_data_dir(user_data_dir: str) -> str | None:
    """Match ``--user-data-dir`` value against the shared path-fragment list."""
    return _match_path_fragment(user_data_dir)


def _match_text_fragments(text: str) -> str | None:
    """Match *text* (cmdline) against app path fragments as whole tokens.

    Skips browser fragments so a Chromium helper argv does not short-circuit
    Discord/Vesktop FD resolution.
    """
    tokens = set(_PATH_TOKEN_RE.findall(text.lower().replace("\\", "/")))
    for fragment, name in _PATH_FRAGMENTS:
        if fragment in _BROWSER_PATH_FRAGMENTS:
            continue
        if fragment in tokens:
            return name
    return None


def _resolve_via_path_hints(pid: int, args: list[str]) -> str | None:
    """
    Identify Electron helpers that only expose generic Pulse names.

    Uses cmdline tokens first, then a single pass over open FD targets.
    """
    if _proc_provider is None:
        return None

    cmd_str = " ".join(args)
    hinted = _match_text_fragments(cmd_str)
    if hinted:
        return hinted

    # Provider may inject per-fragment checks (unit tests). Require exact True
    # so MagicMock auto-attrs cannot false-positive on the first fragment.
    check_frag = getattr(_proc_provider, "check_fd_for_config_fragment", None)
    if callable(check_frag):
        for fragment, name in _PATH_FRAGMENTS:
            if check_frag(pid, fragment) is True:
                return name

    for target in _iter_fd_targets(pid):
        # Prefer app fragments over browser lib paths on the same FD list.
        for fragment, mapped in _PATH_FRAGMENTS:
            if fragment in _BROWSER_PATH_FRAGMENTS:
                continue
            if _path_has_fragment(target, fragment) or _path_has_config_fragment(target, fragment):
                return mapped
        name = _match_path_fragment(target)
        if name:
            return name

    for target in _iter_fd_targets(pid):
        for fragment, name in _PATH_FRAGMENTS:
            if fragment in _BROWSER_PATH_FRAGMENTS:
                continue
            # Component boundary: /opt/teams must not hit /opt/teamspeak3.
            if _path_contains_dir(target, f"/opt/{fragment}"):
                return name

    return None


# ---------------------------------------------------------------------------
# Core resolver
# ---------------------------------------------------------------------------


def _resolve_pid(pid: int) -> str | None:
    """
    Attempt to resolve the real application name for a single PID.

    Returns the name string or None if unresolvable from this PID alone.
    """
    if _proc_provider is None:
        return None

    args_bytes = _proc_provider.get_cmdline(pid)
    if not args_bytes:
        return None

    # Decode each argument, ignoring errors
    args = [a.decode("utf-8", errors="replace") for a in args_bytes if a]
    if not args:
        return None

    binary = os.path.basename(args[0]).lower()

    # Step 1: specific binary (generic browsers deferred to step 6)
    if binary in _BINARY_MAP and binary not in _GENERIC_BINARIES:
        return _BINARY_MAP[binary]

    # Step 2: --user-data-dir
    user_data_dir = _extract_flag(args, _USER_DATA_DIR_RE)
    if user_data_dir:
        name = _match_user_data_dir(user_data_dir)
        if name:
            return name

    # Step 3: --app-id (case-insensitive; Electron IDs vary in casing)
    app_id = _extract_flag(args, _APP_ID_RE)
    if app_id:
        mapped = _APP_ID_MAP.get(app_id) or _APP_ID_MAP.get(app_id.lower())
        if mapped:
            return mapped
        flatpak_from_id = _FLATPAK_APP_MAP.get(app_id.lower())
        if flatpak_from_id:
            return flatpak_from_id

    # Step 4: Flatpak sandbox info
    flatpak_name = _resolve_flatpak(pid)
    if flatpak_name:
        return flatpak_name

    # Step 5: cmdline + open-FD path hints (WEBRTC VoiceEngine → Discord, etc.)
    hinted = _resolve_via_path_hints(pid, args)
    if hinted:
        return hinted

    # Step 6: late generic browser binary
    if binary in _BINARY_MAP:
        return _BINARY_MAP[binary]

    return None


@lru_cache(maxsize=256)
def resolve_app_name(pid: int, fallback: str = "Unknown") -> str:
    """
    Resolve the human-readable application name for the given PID.

    Implements the full Electron/Chromium hack with parent-process traversal:
    - Reads /proc/<pid>/cmdline and /proc/<pid>/status.
    - Walks up the process tree (via PPid in /proc/<pid>/status) until a
      known application is found or PID 1 (init/systemd) is reached.

    Results are cached per PID (LRU, 256 entries) to avoid repeated /proc
    reads for the same long-running stream.

    Args:
        pid:      Process ID from pulsectl's application.process.id property.
        fallback: Name returned when resolution fails entirely.

    Returns:
        Human-readable application name, e.g. "Spotify" or "Discord".
    """
    if pid <= 0 or _proc_provider is None:
        return fallback

    visited: set[int] = set()
    current_pid = pid

    while current_pid and current_pid not in visited:
        visited.add(current_pid)

        name = _resolve_pid(current_pid)
        if name:
            logger.debug(
                "resolve_app_name: pid=%d → '%s' (resolved via pid=%d)",
                pid,
                name,
                current_pid,
            )
            return name

        parent = _proc_provider.get_ppid(current_pid)
        if parent is None or parent in visited:
            break
        current_pid = parent

    logger.debug("resolve_app_name: pid=%d → fallback '%s'", pid, fallback)
    return fallback


def _is_own_identity(name: str) -> bool:
    """True when *name* is NativMix itself (display name or Flatpak id)."""
    normalized = "".join(name.lower().split())
    return normalized in {"nativmix", "net.knoellix.nativmix"}


def _local_cmdline_binary(pid: int) -> str | None:
    """Basename of the local ``/proc/<pid>`` argv0, or None if unreadable."""
    if pid <= 0 or _proc_provider is None:
        return None
    args = _proc_provider.get_cmdline(pid)
    if not args:
        return None
    first = args[0]
    if isinstance(first, bytes):
        text = first.decode("utf-8", errors="replace")
    else:
        text = str(first)
    base = os.path.basename(text.strip()).lower()
    return base or None


def _stream_identity(fallback: str, stream_binary: str) -> str:
    """Best name from PipeWire metadata when ``/proc`` must not be trusted."""
    if fallback and not is_generic_pa_name(fallback) and not _is_own_identity(fallback):
        return fallback
    base = os.path.basename(stream_binary).lower() if stream_binary else ""
    if base in _BINARY_MAP:
        return _BINARY_MAP[base]
    if base and base not in _GENERIC_BINARIES and not is_generic_pa_name(base):
        return stream_binary
    return fallback


def resolve_stream_app_name(pid: int, fallback: str = "Unknown", stream_binary: str = "") -> str:
    """Resolve a stream name, distrusting ``/proc`` PIDs inside a Flatpak sandbox.

    PipeWire reports the *host* PID. A Flatpak NativMix has its own PID
    namespace, so that number can name a different local process (often
    NativMix itself, shown as ``Nativmix``). When the local process does not
    match the stream binary, or ``/proc`` resolves to NativMix while the
    stream metadata names another app, keep the PipeWire identity.
    """
    resolved = resolve_app_name(pid, fallback=fallback)
    if not is_flatpak() or pid <= 0:
        return resolved

    local_binary = _local_cmdline_binary(pid)
    stream_base = os.path.basename(stream_binary).lower() if stream_binary else ""
    binary_mismatch = bool(stream_base and local_binary and stream_base != local_binary)
    own_collision = (
        _is_own_identity(resolved) and not _is_own_identity(fallback) and not _is_own_identity(stream_binary)
    )
    if not binary_mismatch and not own_collision:
        return resolved

    trusted = _stream_identity(fallback, stream_binary)
    logger.debug(
        "resolve_stream_app_name: pid=%d flatpak /proc '%s' distrusted → '%s' (binary=%r local=%r)",
        pid,
        resolved,
        trusted,
        stream_binary,
        local_binary,
    )
    return trusted


def invalidate_cache() -> None:
    """Clear the LRU cache, e.g. when streams are removed."""
    resolve_app_name.cache_clear()
    if sys.platform == "win32":
        resolve_app_name_windows.cache_clear()


# ---------------------------------------------------------------------------
# Windows resolver (psutil-based, mirrors resolve_app_name for Windows)
# ---------------------------------------------------------------------------

if sys.platform == "win32":
    try:
        import psutil as _psutil

        _PSUTIL_AVAILABLE = True
    except ImportError:
        _psutil = None  # type: ignore[assignment]
        _PSUTIL_AVAILABLE = False

    def _resolve_pid_windows(pid: int) -> str | None:
        """
        Attempt to resolve the real application name for a single PID on Windows.

        Steps mirror _resolve_pid() on Linux (without Flatpak / FD hints):
        1. Specific binary → _BINARY_MAP
        2. --user-data-dir → path fragments
        3. --app-id → _APP_ID_MAP
        4. Late generic browser binary
        """
        if not _PSUTIL_AVAILABLE:
            return None
        try:
            proc = _psutil.Process(pid)
            binary = proc.name().lower()
            if binary.endswith(".exe"):
                binary = binary[:-4]
            if binary in _BINARY_MAP and binary not in _GENERIC_BINARIES:
                return _BINARY_MAP[binary]
            try:
                args = proc.cmdline()
            except (_psutil.AccessDenied, _psutil.NoSuchProcess, OSError):
                args = []
            if args:
                user_data_dir = _extract_flag(args, _USER_DATA_DIR_RE)
                if user_data_dir:
                    name = _match_user_data_dir(user_data_dir)
                    if name:
                        return name
                app_id = _extract_flag(args, _APP_ID_RE)
                if app_id:
                    mapped = _APP_ID_MAP.get(app_id) or _APP_ID_MAP.get(app_id.lower())
                    if mapped:
                        return mapped
                hinted = _match_text_fragments(" ".join(args))
                if hinted:
                    return hinted
            if binary in _BINARY_MAP:
                return _BINARY_MAP[binary]
        except (_psutil.NoSuchProcess, _psutil.AccessDenied, OSError):
            pass
        return None

    @lru_cache(maxsize=256)
    def resolve_app_name_windows(pid: int, fallback: str = "Unknown") -> str:
        """
        Resolve the human-readable application name for the given PID on Windows.

        Uses psutil instead of /proc. Flatpak and /proc/fd checks are skipped.
        """
        if not _PSUTIL_AVAILABLE or pid <= 0:
            return fallback

        visited: set[int] = set()
        current_pid = pid

        while current_pid and current_pid not in visited:
            visited.add(current_pid)

            name = _resolve_pid_windows(current_pid)
            if name:
                logger.debug(
                    "resolve_app_name_windows: pid=%d → '%s' (via pid=%d)",
                    pid,
                    name,
                    current_pid,
                )
                return name

            try:
                parent = _psutil.Process(current_pid).ppid()
            except (_psutil.NoSuchProcess, _psutil.AccessDenied, OSError):
                break
            if not parent or parent in visited:
                break
            current_pid = parent

        try:
            raw = _psutil.Process(pid).name()
            if raw.lower().endswith(".exe"):
                raw = raw[:-4]
            if raw:
                logger.debug("resolve_app_name_windows: pid=%d → exe fallback '%s'", pid, raw)
                return raw
        except Exception:
            pass

        logger.debug("resolve_app_name_windows: pid=%d → fallback '%s'", pid, fallback)
        return fallback

else:
    # Stub so imports on Linux don't fail
    def resolve_app_name_windows(pid: int, fallback: str = "Unknown") -> str:  # type: ignore[misc]
        """Not applicable on non-Windows platforms."""
        return fallback
