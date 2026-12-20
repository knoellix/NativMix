# MIDI user commands — Design

**Date:** 2026-12-20  
**Status:** Approved by maintainer 2026-12-20  
**Scope:** User-defined shell commands in the MIDI Actions window (Linux native, Flatpak, Windows)

## Goal

Let the user add named MIDI buttons that run a free shell command line. Commands live in the existing MIDI Actions window, next to the four media transport rows.

## Non-goals

- Per-channel commands
- A second MIDI Actions / Commands window
- Editing the command text inline in the Actions row
- Version bump, release, or wiki push
- Changing media Play/Pause, Next, Previous, or Stop behavior

## UI

The MIDI Actions window keeps the four media rows and adds:

- A **+** button that appends a new command row
- One row per user command, same control pattern as a media row:
  - editable name field (free text)
  - Learn tool button with MIDI channel 1–16 menu, binding label `M#/CC#` or `M#/N#`, Cancel while learning
  - **Command** button that opens the command editor
  - **Clear** removes only the MIDI binding
  - **Delete** removes the whole command row, including name, command, and binding

The command editor is a small dialog:

- one command input line
- **OK** saves the line
- **Cancel** discards edits and leaves the previous command unchanged

A new row starts with an empty name and an empty command. The name can be edited in the row at any time.

## Binding and trigger

- A command binding uses the same identity as media and mute: MIDI channel + kind (`cc` or `note`) + number.
- Learn captures the incoming event: CC only at value `127`, Note On only when velocity is greater than `0`.
- The command fires only on press. Release does nothing.
- Bindings are global settings, not stored in the profile.
- Learn refuses a binding already used by volume, mute, crossfader, profile switch, a media action, or another user command, and shows the conflict.

## Cooldown

Each command has its own 500 ms cooldown after a successful start attempt.

- A second press of the same command inside that window is ignored.
- Other commands are not blocked by that cooldown.
- Ignored presses do not start a process and do not reset the timer.

## Dispatch and execution

On a matched press, after the cooldown check:

| Platform | Launch |
|---|---|
| Linux native | `/bin/sh -c` with the stored command line |
| Windows | `cmd.exe /c` with the stored command line |
| Flatpak | `flatpak-spawn --host` so the command runs on the host, not inside the sandbox |

The Flatpak manifest adds `--talk-name=org.freedesktop.Flatpak` so `flatpak-spawn` can talk to the host.

Launch is fire-and-forget: the GUI thread does not wait for the command to finish. An empty command, a missing `flatpak-spawn`, or a start failure writes a debug or warning log and leaves the app running.

## Storage

User commands are stored under `settings.midi_user_commands` as a list of objects:

- `id`: stable string id
- `name`: display name
- `command`: shell command line
- `midi_channel`, `kind`, `number`: optional binding; omitted when unbound

Config setters change only this list.

## Testing

- Add, rename, save/cancel command text, clear binding, and delete a row without hardware.
- Learn, conflict, press-only trigger, and 500 ms cooldown with injected MIDI events.
- Empty command and start failure are no-ops besides logging.
- Platform launcher selection: native shell, Windows `cmd.exe`, Flatpak `flatpak-spawn --host`.
- Flatpak manifest contains `--talk-name=org.freedesktop.Flatpak`.

Hardware checks stay with the maintainer after a local install: native Linux, local Flatpak rebuild, and the Windows build.
