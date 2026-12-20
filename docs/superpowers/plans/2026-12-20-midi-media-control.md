# MIDI Media Control Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** MIDI buttons can trigger global Play/Pause, Next, Previous, and Stop for one media player on Linux, Flatpak, and Windows.

**Architecture:** Bindings and player choice stay platform-neutral. Linux and Flatpak use MPRIS through Qt D-Bus. Windows uses SMTC. The MIDI thread keeps reporting CC only; the GUI dispatches a matched media binding. A missing player or backend is a no-op.

**Tech Stack:** Python 3.10+, PyQt6 QtDBus, pytest, existing ConfigManager, Flatpak manifest, Windows extra `winsdk`.

**Spec:** `docs/superpowers/specs/2026-12-20-midi-media-control-design.md`

## Global Constraints

- No version bump, release, or GitHub post unless the maintainer asks.
- Communicate with the maintainer in German; code and comments in English.
- Do not use `except Exception: pass`; log at least `logger.debug`.
- Prefer `X | None` typing; run `pytest -q` before claiming done.
- Work on `main` only. Commit only when the maintainer asks.
- Profile-switch CCs stay in Settings and remain CC-only (any MIDI channel).
- No per-channel media, no user commands, no Flatpak host spawn.

## File map

| File | Role |
|------|------|
| `lib/nativmix/utils/media_control.py` | Player selection, backend protocol, no-op fallback |
| `lib/nativmix/utils/media_mpris.py` | Linux/Flatpak MPRIS backend |
| `lib/nativmix/utils/media_smtc.py` | Windows SMTC backend |
| `lib/nativmix/utils/config_manager.py` | Global media bindings |
| `lib/nativmix/gui/media_actions_window.py` | MIDI Actions window |
| `lib/nativmix/gui/settings_panel.py` | Button that opens the window |
| `lib/nativmix/main.py` | Learn, conflict check, CC dispatch |
| `flatpak/net.knoellix.NativMix.yml` | MPRIS talk-name |
| `pyproject.toml` | Windows `winsdk` extra |
| `packaging/win/nativmix.spec` | Hidden import for SMTC |
| `tests/test_media_control.py` | Selection, bindings, dispatch helpers |
| `tests/test_flatpak_mpris_permission.py` | Manifest permission |

---

### Task 1: Player selection

**Files:**
- Create: `lib/nativmix/utils/media_control.py`
- Test: `tests/test_media_control.py`

**Interfaces:**
- Produces: `Player(service: str, status: str)`, `select_player(players: list[Player], previous: str | None) -> Player | None`, `MediaBackend` protocol with `list_players() -> list[Player]` and `send(service: str, action: str) -> bool`, actions `play_pause`, `next`, `previous`, `stop`.

- [ ] **Step 1: Write the failing test**

```python
from nativmix.utils.media_control import Player, select_player

def test_select_prefers_playing_then_previous_then_paused() -> None:
    players = [
        Player("org.mpris.MediaPlayer2.vlc", "Paused"),
        Player("org.mpris.MediaPlayer2.spotify", "Playing"),
    ]
    assert select_player(players, previous=None).service.endswith("spotify")
    paused_only = [Player("org.mpris.MediaPlayer2.vlc", "Paused")]
    assert select_player(paused_only, previous="org.mpris.MediaPlayer2.vlc").service.endswith("vlc")
    assert select_player([], previous=None) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest -q tests/test_media_control.py::test_select_prefers_playing_then_previous_then_paused`
Expected: FAIL, module missing

- [ ] **Step 3: Write minimal implementation**

```python
@dataclass(frozen=True)
class Player:
    service: str
    status: str

def select_player(players: list[Player], previous: str | None) -> Player | None:
    ordered = sorted(players, key=lambda player: player.service)
    playing = [player for player in ordered if player.status == "Playing"]
    pool = playing or ordered
    remembered = next((player for player in pool if player.service == previous), None)
    if remembered is not None:
        return remembered
    paused = [player for player in pool if player.status == "Paused"]
    return next(iter(paused or pool), None)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest -q tests/test_media_control.py::test_select_prefers_playing_then_previous_then_paused`
Expected: PASS

---

### Task 2: Config bindings

**Files:**
- Modify: `lib/nativmix/utils/config_manager.py`
- Test: `tests/test_media_control.py`

**Interfaces:**
- Produces: `ConfigManager.get_media_midi_binding(action: str) -> tuple[int, int] | None` and `set_media_midi_binding(action: str, midi_channel: int | None, cc: int | None) -> None`. Actions: `play_pause`, `next`, `previous`, `stop`. Stored under `settings.media_midi_bindings`.

- [ ] **Step 1: Write the failing test**

```python
def test_media_binding_roundtrip(tmp_path) -> None:
    from nativmix.utils.config_manager import ConfigManager
    cfg = ConfigManager(path=tmp_path / "config.json")
    assert cfg.get_media_midi_binding("play_pause") is None
    cfg.set_media_midi_binding("play_pause", 0, 42)
    assert cfg.get_media_midi_binding("play_pause") == (0, 42)
    cfg.set_media_midi_binding("play_pause", None, None)
    assert cfg.get_media_midi_binding("play_pause") is None
```

Use the existing ConfigManager constructor from nearby tests if the signature differs.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest -q tests/test_media_control.py::test_media_binding_roundtrip`
Expected: FAIL, method missing

- [ ] **Step 3: Write minimal implementation**

Add getter/setter that read and write `settings["media_midi_bindings"][action]` as `{"midi_channel": int, "cc": int}` or omit the key when cleared. Each setter changes only this field.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest -q tests/test_media_control.py::test_media_binding_roundtrip`
Expected: PASS

---

### Task 3: Conflict check and press dispatch

**Files:**
- Modify: `lib/nativmix/utils/media_control.py`
- Test: `tests/test_media_control.py`

**Interfaces:**
- Consumes: bindings as `dict[str, tuple[int, int]]`
- Produces: `media_binding_conflict(action, midi_channel, cc, media_bindings, occupied) -> str | None` and `media_action_for_cc(midi_channel, cc, value, media_bindings) -> str | None`. `occupied` contains `(midi_channel, cc)` pairs for volume, mute, and crossfader, plus profile CCs as `cc` ints that match any channel.

- [ ] **Step 1: Write the failing test**

```python
from nativmix.utils.media_control import media_action_for_cc, media_binding_conflict

def test_media_dispatch_press_only_and_conflict() -> None:
    bindings = {"play_pause": (1, 20)}
    assert media_action_for_cc(1, 20, 127, bindings) == "play_pause"
    assert media_action_for_cc(1, 20, 0, bindings) is None
    assert media_binding_conflict("next", 1, 20, bindings, occupied=set()) == "play_pause"
    assert media_binding_conflict("next", 0, 7, {}, occupied={(0, 7)}) == "occupied"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest -q tests/test_media_control.py::test_media_dispatch_press_only_and_conflict`
Expected: FAIL, functions missing

- [ ] **Step 3: Write minimal implementation**

`media_action_for_cc` returns an action only when `value == 127` and the pair matches. `media_binding_conflict` returns the other media action name, or `"occupied"`, or `None`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest -q tests/test_media_control.py::test_media_dispatch_press_only_and_conflict`
Expected: PASS

---

### Task 4: MPRIS backend and Flatpak permission

**Files:**
- Create: `lib/nativmix/utils/media_mpris.py`
- Modify: `lib/nativmix/utils/media_control.py`
- Modify: `flatpak/net.knoellix.NativMix.yml`
- Test: `tests/test_media_control.py`
- Test: `tests/test_flatpak_mpris_permission.py`

**Interfaces:**
- Produces: `MprisBackend.list_players()` and `send(service, action)`. `create_media_backend()` returns MPRIS on Linux, SMTC on Windows, otherwise a no-op backend.
- MPRIS names: prefix `org.mpris.MediaPlayer2.`, path `/org/mpris/MediaPlayer2`, interface `org.mpris.MediaPlayer2.Player`. Play/Pause calls `PlayPause`, Next `Next`, Previous `Previous`, Stop `Stop`. Status comes from `PlaybackStatus`.

- [ ] **Step 1: Write the failing tests**

```python
def test_flatpak_manifest_allows_mpris() -> None:
    text = Path("flatpak/net.knoellix.NativMix.yml").read_text(encoding="utf-8")
    assert "--talk-name=org.mpris.MediaPlayer2.*" in text
    assert "--socket=session-bus" not in text
```

Backend unit test uses a fake bus object; do not require a real player.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest -q tests/test_flatpak_mpris_permission.py`
Expected: FAIL, permission missing

- [ ] **Step 3: Write minimal implementation**

Implement `MprisBackend` with QtDBus session-bus calls. On D-Bus failure, log `logger.debug` and return `False` or an empty player list. Add the manifest line next to the other `--talk-name` entries. `create_media_backend()` chooses the backend with `sys.platform`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest -q tests/test_flatpak_mpris_permission.py tests/test_media_control.py`
Expected: PASS

---

### Task 5: Windows SMTC backend

**Files:**
- Create: `lib/nativmix/utils/media_smtc.py`
- Modify: `pyproject.toml`
- Modify: `packaging/win/nativmix.spec`
- Test: `tests/test_media_control.py`

**Interfaces:**
- Produces: `SmtcBackend` with the same `list_players` / `send` methods. Session id is the player `service`. Status maps SMTC playback status to `Playing`, `Paused`, or `Stopped`.
- Add `winsdk` to `[project.optional-dependencies].windows`.
- Add hidden imports needed by the SMTC projection to `packaging/win/nativmix.spec`.

- [ ] **Step 1: Write the failing test**

```python
def test_windows_backend_is_noop_when_smtc_missing(monkeypatch) -> None:
    import nativmix.utils.media_control as media_control
    monkeypatch.setattr(media_control.sys, "platform", "win32")
    monkeypatch.setattr(media_control, "_load_smtc_backend", lambda: None)
    backend = media_control.create_media_backend()
    assert backend.list_players() == []
    assert backend.send("session", "play_pause") is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest -q tests/test_media_control.py::test_windows_backend_is_noop_when_smtc_missing`
Expected: FAIL until factory handles a missing SMTC import

- [ ] **Step 3: Write minimal implementation**

`SmtcBackend` loads the session manager lazily. Import or API failure logs `logger.debug` and behaves as no-op. Play/Pause toggles from the session playback status. Next, Previous, and Stop call the matching SMTC methods. Do not add `winsdk` to Linux dependencies.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest -q tests/test_media_control.py::test_windows_backend_is_noop_when_smtc_missing`
Expected: PASS

---

### Task 6: MIDI Actions window and dispatch

**Files:**
- Create: `lib/nativmix/gui/media_actions_window.py`
- Modify: `lib/nativmix/gui/settings_panel.py`
- Modify: `lib/nativmix/main.py`
- Test: `tests/test_media_control.py`

**Interfaces:**
- Consumes: config bindings, `create_media_backend()`, `select_player`, `media_action_for_cc`, `media_binding_conflict`
- Produces: window signals `learn_requested(str)` and `clear_requested(str)`. Settings signal `media_actions_requested`. `main.py` owns learn state and the backend instance.

- [ ] **Step 1: Write the failing test**

```python
def test_dispatch_media_cc_calls_backend_once() -> None:
    calls: list[tuple[str, str]] = []

    class FakeBackend:
        def list_players(self):
            return [Player("vlc", "Playing")]
        def send(self, service: str, action: str) -> bool:
            calls.append((service, action))
            return True

    dispatch_media_cc(1, 20, 127, {"play_pause": (1, 20)}, FakeBackend(), previous=None)
    assert calls == [("vlc", "play_pause")]
```

Put `dispatch_media_cc` in `media_control.py` so the GUI slot stays thin.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest -q tests/test_media_control.py::test_dispatch_media_cc_calls_backend_once`
Expected: FAIL, function missing

- [ ] **Step 3: Write minimal implementation**

`dispatch_media_cc` selects a player and calls `send`. On success it returns the player service so the caller can remember it. The window is a plain `QDialog` with four rows, Learn, and Clear. Settings adds a `QPushButton("MIDI Actions")` that emits `media_actions_requested`. `main.py` connects `midi.midi_cc_received` to learn and dispatch. Learn stores the binding only when `media_binding_conflict` returns `None`; otherwise show a `QMessageBox` naming the conflict. A matched media CC must return before volume learn or fader handling. Every new button slot accepts `checked: bool = False` and uses `@_slot_guard` where it is a Qt slot.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest -q`
Expected: PASS

---

### Task 7: Maintainer smoke

**Files:** none

- [ ] **Step 1: Native Linux**

After local `makepkg -si`, bind Play/Pause, start VLC, press the button, confirm only the playing player toggles.

- [ ] **Step 2: Flatpak**

Maintainer rebuilds and installs the local Flatpak, then repeats the VLC check. An older installed Flatpak is not the test.

- [ ] **Step 3: Windows**

Windows reporter or maintainer build checks the same four actions against the current SMTC session.

## Out of scope until a later spec

- Per-channel media rows on the strip
- User-defined commands
- Flatpak permission broader than `org.mpris.MediaPlayer2.*`
