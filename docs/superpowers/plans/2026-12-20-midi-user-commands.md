# MIDI User Commands Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** MIDI Actions can add named user commands that run a free shell line from a MIDI button, with a 500 ms cooldown per command.

**Architecture:** Commands are global settings, not profile data. The MIDI Actions window owns the rows and the command editor dialog. `main.py` learns bindings, checks conflicts, applies cooldown, and launches. Platform launch stays in one helper: native `/bin/sh -c`, Windows `cmd.exe /c`, Flatpak `flatpak-spawn --host`. The MIDI thread skips mixer side effects for command keys the same way it already does for media keys.

**Tech Stack:** Python 3.10+, PyQt6, pytest, existing ConfigManager, `nativmix.utils.paths.is_flatpak`, Flatpak manifest.

**Spec:** `docs/superpowers/specs/2026-12-20-midi-user-commands-design.md`

## Global Constraints

- No version bump, release, wiki push, or GitHub post unless the maintainer asks.
- Communicate with the maintainer in German; code and comments in English.
- Do not use `except Exception: pass`; log at least `logger.debug`.
- Prefer `X | None` typing; run `pytest -q` before claiming done.
- Work on `main` only. Commit only when the maintainer asks.
- Do not use `/tmp/` paths.
- Bindings use MIDI channel + kind (`cc` or `note`) + number.
- Learn: CC only at `127`, Note On only when velocity `> 0`. Release does nothing.
- Cooldown: 500 ms per command id after a start attempt. Other commands stay free. Ignored presses do not reset the timer.
- Empty command, missing `flatpak-spawn`, or start failure: log and keep the app running.
- Media Play/Pause, Next, Previous, Stop stay unchanged.

## File map

| File | Role |
|------|------|
| `lib/nativmix/utils/config_manager.py` | `settings.midi_user_commands` list |
| `lib/nativmix/utils/midi_commands.py` | Match, conflict, cooldown, platform argv, fire-and-forget launch |
| `lib/nativmix/gui/command_edit_dialog.py` | Command line editor with OK / Cancel |
| `lib/nativmix/gui/media_actions_window.py` | Plus button, command rows, name/Learn/Command/Clear/Delete |
| `lib/nativmix/hardware/midi.py` | Skip mixer side effects for command keys and command Learn |
| `lib/nativmix/main.py` | Learn, conflict, cooldown, launch, GUI-thread bridges |
| `flatpak/net.knoellix.NativMix.yml` | `--talk-name=org.freedesktop.Flatpak` |
| `tests/test_midi_commands.py` | Storage, match, cooldown, launcher, UI |

---

### Task 1: Config storage

**Files:**
- Modify: `lib/nativmix/utils/config_manager.py`
- Test: `tests/test_midi_commands.py`

**Interfaces:**
- Produces:
  - `ConfigManager.get_midi_user_commands() -> list[dict[str, object]]`
  - `ConfigManager.set_midi_user_commands(commands: list[dict[str, object]]) -> None`
  - Each stored object: `id: str`, `name: str`, `command: str`, optional `midi_channel: int`, `kind: str`, `number: int`
  - Setter writes only `settings.midi_user_commands`

- [ ] **Step 1: Write the failing test**

```python
def test_midi_user_commands_roundtrip(tmp_path) -> None:
    from nativmix.utils.config_manager import ConfigManager

    cfg = ConfigManager(
        config_path=tmp_path / "config.json",
        profiles_dir=tmp_path / "profiles",
    )
    assert cfg.get_midi_user_commands() == []
    cfg.set_midi_user_commands(
        [
            {
                "id": "cmd-1",
                "name": "Browser",
                "command": "xdg-open https://example.com",
                "midi_channel": 0,
                "kind": "note",
                "number": 60,
            }
        ]
    )
    stored = cfg.get_midi_user_commands()
    assert stored[0]["id"] == "cmd-1"
    assert stored[0]["name"] == "Browser"
    assert stored[0]["command"] == "xdg-open https://example.com"
    assert stored[0]["kind"] == "note"
    cfg.set_midi_user_commands([])
    assert cfg.get_midi_user_commands() == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest -q tests/test_midi_commands.py::test_midi_user_commands_roundtrip`  
Expected: FAIL, `get_midi_user_commands` missing

- [ ] **Step 3: Write minimal implementation**

Add `"midi_user_commands": []` to `_default_settings`. Implement getter/setter that copy the list, drop malformed entries with `logger.debug`, and call `self.save()` plus `self.settings_changed.emit()`. Do not touch media bindings or channel fields.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest -q tests/test_midi_commands.py::test_midi_user_commands_roundtrip`  
Expected: PASS

- [ ] **Step 5: Commit**

Skip unless the maintainer asks to commit.

---

### Task 2: Match, conflict, cooldown

**Files:**
- Create: `lib/nativmix/utils/midi_commands.py`
- Test: `tests/test_midi_commands.py`

**Interfaces:**
- Consumes: `event_is_press` and `binding_key` from `nativmix.utils.media_control`; `KIND_CC` / `KIND_NOTE` from `nativmix.utils.midi_binding`
- Produces:
  - `COMMAND_COOLDOWN_S = 0.5`
  - `command_for_event(midi_channel: int, number: int, value: int, commands: list[dict[str, object]], kind: str = KIND_CC) -> str | None` returns command `id` on press match
  - `command_binding_conflict(command_id: str, midi_channel: int, number: int, commands: list[dict[str, object]], occupied: set, kind: str = KIND_CC) -> str | None`
  - `class CommandCooldown` with `allow(command_id: str, now: float) -> bool`

- [ ] **Step 1: Write the failing tests**

```python
from nativmix.utils.midi_binding import KIND_CC, KIND_NOTE
from nativmix.utils.midi_commands import (
    COMMAND_COOLDOWN_S,
    CommandCooldown,
    command_binding_conflict,
    command_for_event,
)

COMMANDS = [
    {
        "id": "cmd-1",
        "name": "One",
        "command": "true",
        "midi_channel": 0,
        "kind": KIND_NOTE,
        "number": 60,
    }
]


def test_command_matches_note_press_only() -> None:
    assert command_for_event(0, 60, 100, COMMANDS, kind=KIND_NOTE) == "cmd-1"
    assert command_for_event(0, 60, 0, COMMANDS, kind=KIND_NOTE) is None
    assert command_for_event(0, 60, 127, COMMANDS, kind=KIND_CC) is None


def test_command_conflict_with_media_and_other_command() -> None:
    occupied = {(0, KIND_NOTE, 60)}
    assert command_binding_conflict("cmd-2", 0, 60, COMMANDS, occupied, kind=KIND_NOTE) == "occupied"
    assert command_binding_conflict("cmd-2", 0, 60, COMMANDS, set(), kind=KIND_NOTE) == "cmd-1"
    assert command_binding_conflict("cmd-1", 0, 60, COMMANDS, set(), kind=KIND_NOTE) is None


def test_cooldown_is_per_command_and_does_not_reset_on_ignore() -> None:
    gate = CommandCooldown(COMMAND_COOLDOWN_S)
    assert gate.allow("cmd-1", now=10.0) is True
    assert gate.allow("cmd-1", now=10.2) is False
    assert gate.allow("cmd-2", now=10.2) is True
    assert gate.allow("cmd-1", now=10.5) is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest -q tests/test_midi_commands.py::test_command_matches_note_press_only tests/test_midi_commands.py::test_command_conflict_with_media_and_other_command tests/test_midi_commands.py::test_cooldown_is_per_command_and_does_not_reset_on_ignore`  
Expected: FAIL, module missing

- [ ] **Step 3: Write minimal implementation**

```python
COMMAND_COOLDOWN_S = 0.5

def command_for_event(...) -> str | None:
    if not event_is_press(kind, value):
        return None
    pair = (int(midi_channel), normalize_kind(kind), int(number))
    for entry in commands:
        binding = _command_binding(entry)
        if binding == pair:
            return str(entry["id"])
    return None

class CommandCooldown:
    def __init__(self, cooldown_s: float = COMMAND_COOLDOWN_S) -> None:
        self._cooldown_s = float(cooldown_s)
        self._last: dict[str, float] = {}

    def allow(self, command_id: str, now: float) -> bool:
        previous = self._last.get(command_id)
        if previous is not None and (now - previous) < self._cooldown_s:
            return False
        self._last[command_id] = now
        return True
```

`command_binding_conflict` returns another command id, `"occupied"`, or `None`. Profile CC ints still occupy CC only.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest -q tests/test_midi_commands.py`  
Expected: PASS for Task 1 and Task 2 tests

- [ ] **Step 5: Commit**

Skip unless the maintainer asks to commit.

---

### Task 3: Platform launcher

**Files:**
- Modify: `lib/nativmix/utils/midi_commands.py`
- Test: `tests/test_midi_commands.py`

**Interfaces:**
- Consumes: `is_flatpak()` from `nativmix.utils.paths`
- Produces:
  - `command_argv(command: str, *, platform: str, flatpak: bool) -> list[str] | None`
  - `launch_user_command(command: str, *, runner=None) -> bool`

- [ ] **Step 1: Write the failing tests**

```python
from nativmix.utils.midi_commands import command_argv, launch_user_command


def test_command_argv_selects_platform_launcher() -> None:
    assert command_argv("echo hi", platform="linux", flatpak=False) == ["/bin/sh", "-c", "echo hi"]
    assert command_argv("echo hi", platform="win32", flatpak=False) == ["cmd.exe", "/c", "echo hi"]
    assert command_argv("echo hi", platform="linux", flatpak=True) == [
        "flatpak-spawn",
        "--host",
        "/bin/sh",
        "-c",
        "echo hi",
    ]
    assert command_argv("   ", platform="linux", flatpak=False) is None


def test_launch_user_command_empty_is_noop() -> None:
    calls: list[list[str]] = []
    assert launch_user_command("  ", runner=lambda argv: calls.append(argv)) is False
    assert calls == []


def test_launch_user_command_start_failure_returns_false() -> None:
    def boom(argv: list[str]) -> None:
        raise OSError("spawn failed")

    assert launch_user_command("true", runner=boom) is False
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest -q tests/test_midi_commands.py::test_command_argv_selects_platform_launcher tests/test_midi_commands.py::test_launch_user_command_empty_is_noop tests/test_midi_commands.py::test_launch_user_command_start_failure_returns_false`  
Expected: FAIL, functions missing

- [ ] **Step 3: Write minimal implementation**

`command_argv` strips the command; empty returns `None`.  
`launch_user_command` builds argv from `sys.platform` and `is_flatpak()`, then calls `runner` or `subprocess.Popen(argv, start_new_session=True)` without waiting. Catch `OSError` / missing executable, `logger.warning`, return `False`. Success returns `True`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest -q tests/test_midi_commands.py`  
Expected: PASS

- [ ] **Step 5: Commit**

Skip unless the maintainer asks to commit.

---

### Task 4: Flatpak permission

**Files:**
- Modify: `flatpak/net.knoellix.NativMix.yml`
- Test: `tests/test_midi_commands.py`

**Interfaces:**
- Produces: manifest finish-arg `--talk-name=org.freedesktop.Flatpak`

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path

def test_flatpak_manifest_allows_flatpak_spawn_host() -> None:
    text = Path("flatpak/net.knoellix.NativMix.yml").read_text(encoding="utf-8")
    assert "--talk-name=org.freedesktop.Flatpak" in text
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest -q tests/test_midi_commands.py::test_flatpak_manifest_allows_flatpak_spawn_host`  
Expected: FAIL, permission missing

- [ ] **Step 3: Write minimal implementation**

Add `- --talk-name=org.freedesktop.Flatpak` under `finish-args` in `flatpak/net.knoellix.NativMix.yml`. Do not add host filesystem access.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest -q tests/test_midi_commands.py::test_flatpak_manifest_allows_flatpak_spawn_host`  
Expected: PASS

- [ ] **Step 5: Commit**

Skip unless the maintainer asks to commit.

---

### Task 5: MIDI Actions UI and command editor

**Files:**
- Create: `lib/nativmix/gui/command_edit_dialog.py`
- Modify: `lib/nativmix/gui/media_actions_window.py`
- Test: `tests/test_midi_commands.py`

**Interfaces:**
- Produces:
  - `CommandEditDialog(command: str, parent=None)` with `command_text() -> str`, OK saves, Cancel rejects
  - `MediaActionsWindow` signals:
    - `command_add_requested`
    - `command_name_changed(str, str)`  # id, name
    - `command_learn_requested(str)`
    - `command_clear_requested(str)`
    - `command_delete_requested(str)`
    - `command_edit_requested(str)`
    - `command_channel_changed(str, int)`
  - `set_commands(commands: list[dict])` rebuilds command rows
  - Media rows, Learn, Clear, channel menu stay as they are

- [ ] **Step 1: Write the failing tests**

```python
def test_command_edit_dialog_ok_and_cancel(qapp) -> None:
    from nativmix.gui.command_edit_dialog import CommandEditDialog

    dialog = CommandEditDialog("old")
    dialog.set_command_text("new")
    dialog.reject()
    assert dialog.command_text() == "old"

    dialog = CommandEditDialog("old")
    dialog.set_command_text("saved")
    dialog.accept()
    assert dialog.command_text() == "saved"


def test_media_actions_plus_adds_command_row_signals(qapp) -> None:
    from nativmix.gui.media_actions_window import MediaActionsWindow

    window = MediaActionsWindow()
    added: list[bool] = []
    deleted: list[str] = []
    window.command_add_requested.connect(lambda: added.append(True))
    window.command_delete_requested.connect(deleted.append)
    window.add_button().click()
    assert added == [True]
    window.set_commands([{"id": "cmd-1", "name": "Browser", "command": "true"}])
    assert window.command_name_edit("cmd-1").text() == "Browser"
    window.command_delete_button("cmd-1").click()
    assert deleted == ["cmd-1"]
    window.learn_button("play_pause").menu()  # media Learn still present
    window.close()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest -q tests/test_midi_commands.py::test_command_edit_dialog_ok_and_cancel tests/test_midi_commands.py::test_media_actions_plus_adds_command_row_signals`  
Expected: FAIL, dialog or plus button missing

- [ ] **Step 3: Write minimal implementation**

`CommandEditDialog`: `QLineEdit`, OK (`accept`), Cancel (`reject`). `command_text()` returns the last accepted text; Cancel restores the original.

`MediaActionsWindow`: keep the four media rows. Add a command section and a **+** `QPushButton`. Each command row: `QLineEdit` name, Learn `QToolButton` with channel menu, **Command** button, Clear, Delete. Name edits emit on `editingFinished`. Learn/Clear/Delete/Command emit the command id. `set_learning` must also mark command Learn buttons Cancel.

Existing media tests in `tests/test_media_control.py` must keep passing.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest -q tests/test_midi_commands.py tests/test_media_control.py`  
Expected: PASS

- [ ] **Step 5: Commit**

Skip unless the maintainer asks to commit.

---

### Task 6: Learn, dispatch, MIDI skip

**Files:**
- Modify: `lib/nativmix/main.py`
- Modify: `lib/nativmix/hardware/midi.py`
- Modify: `lib/nativmix/gui/main_window.py`
- Test: `tests/test_midi_commands.py`

**Interfaces:**
- Consumes: Task 1–5 APIs
- Produces:
  - `MidiThread.update_command_bindings(keys)`
  - `MidiThread.set_command_learn_active(active: bool)`
  - Command Learn and matched command keys skip fader, mute, and profile side effects
  - Media Learn still wins over command Learn if both were somehow active; only one Learn session at a time

- [ ] **Step 1: Write the failing tests**

```python
def test_matched_command_note_skips_mute(qapp) -> None:
    from nativmix.hardware.midi import MidiThread
    from nativmix.utils.midi_binding import KIND_NOTE

    thread = MidiThread(device_name="", input_mode="midi_only")
    thread.update_mute_mappings({(0, KIND_NOTE, 60): 1})
    thread.update_command_bindings({(0, KIND_NOTE, 60)})
    mutes: list[int] = []
    thread.midi_mute_toggled.connect(mutes.append)
    thread._handle_note(0, 60, 100)
    assert mutes == []


def test_command_cooldown_blocks_second_launch() -> None:
    from nativmix.utils.midi_commands import CommandCooldown

    launches: list[str] = []
    gate = CommandCooldown(0.5)
    if gate.allow("cmd-1", now=1.0):
        launches.append("cmd-1")
    if gate.allow("cmd-1", now=1.2):
        launches.append("cmd-1")
    assert launches == ["cmd-1"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest -q tests/test_midi_commands.py::test_matched_command_note_skips_mute`  
Expected: FAIL, `update_command_bindings` missing

- [ ] **Step 3: Write minimal implementation**

In `midi.py`, keep a `_command_cc_keys` set and `_command_learn_active` flag. `_handle_cc` / `_handle_note` skip mixer work when media or command Learn is active, or when the key is a media or command binding.

In `main.py`:
- Load commands into the Actions window
- Plus appends `{id: uuid4 hex, name: "", command: ""}`
- Name/edit/clear/delete update only `midi_user_commands`
- Command Learn uses the same press rules and conflict set as media, plus media bindings and other commands
- On press match, `CommandCooldown.allow` then `launch_user_command`
- Queue MIDI handling onto the GUI thread with the existing media bridge pattern
- Cancel command Learn on window hide and MIDI disconnect

In `main_window.py`, treat command Learn/bindings as blocking volume/mute/crossfader Learn the same way media already does.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest -q`  
Expected: PASS  
Also: `ruff check lib/` when `ruff` is available

- [ ] **Step 5: Commit**

Skip unless the maintainer asks to commit.

---

### Task 7: Maintainer smoke

**Files:** none

- [ ] **Step 1: Native Linux**

After local `makepkg -si`, open MIDI Actions, add a command named `Notify`, set the command to a visible host action such as `notify-send NativMix`, Learn a VMPK key, press it twice quickly: first press runs, second press inside 500 ms does nothing. Clear removes only the binding. Delete removes the row.

- [ ] **Step 2: Flatpak**

Maintainer rebuilds and installs the local Flatpak, then repeats the same command check. The host command must run. An older installed Flatpak is not the test.

- [ ] **Step 3: Windows**

Windows build: add a command such as `notepad`, Learn a button, confirm Notepad starts once per 500 ms window.

## Out of scope until a later spec

- Per-channel commands
- Inline command editing in the Actions row
- Version bump, release, wiki
