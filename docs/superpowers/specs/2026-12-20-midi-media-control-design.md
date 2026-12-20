# MIDI media control — Design

**Date:** 2026-12-20  
**Status:** Approved by maintainer 2026-12-20  
**Scope:** Global media transport only (Linux, Flatpak, Windows)

## Goal

Let a MIDI button trigger Play/Pause, Next, Previous, or Stop for the currently relevant media player. Bindings live in a separate MIDI Actions window, not on a channel strip.

## Non-goals

- Per-channel media control (parked; would mix strip layout with player targeting)
- User-defined commands
- Flatpak host command execution (`flatpak-spawn --host`)
- Moving existing profile-switch CCs out of Settings
- Version bump, release, or wiki push

## UI

- Settings gets a button **MIDI Actions** that opens a separate window.
- The window lists four rows: Play/Pause, Next, Previous, Stop.
- Each row has Learn and Clear, and shows the bound MIDI channel and CC when set.
- Channel volume, mute, and profile switching stay where they are.

## Binding and trigger

- A binding is `(midi_channel, cc)`, same shape as volume and mute.
- The action fires only on press, value `127`, same as profile switching. Release does nothing.
- Bindings are global settings, not stored in the profile.
- Learn refuses a `(midi_channel, cc)` already used by volume, mute, profile switch, or another media action, and shows the conflict.

## Dispatch

- The MIDI thread still only reports CC.
- The GUI checks media bindings before treating the CC as a fader or other control.
- A matched media CC calls the media backend and does not move a fader.

## Player selection

Control exactly one player:

1. A player that is currently playing
2. Otherwise the player last controlled successfully
3. Otherwise a paused player
4. Ties use a stable order

If no player is available, do nothing except a debug log. The app keeps running.

## Platforms

| Platform | Backend | Notes |
|---|---|---|
| Linux native | MPRIS on the session bus | Players must expose MPRIS. Browser tabs are often not separate targets. |
| Flatpak | Same MPRIS backend | Manifest adds only `--talk-name=org.mpris.MediaPlayer2.*`. No full session-bus socket and no host access. |
| Windows | SMTC (Windows media sessions) | Same four actions against the current session. Separate backend, same UI. |

The window and MIDI bindings do not depend on the platform. If the backend or a player is missing, the button does nothing and the app keeps running.

## Testing

- Binding learn, clear, conflict, and press-only trigger (`127`) without hardware, using injected CC events.
- Player selection order with fake player lists.
- Flatpak manifest contains the MPRIS talk-name.
- Linux and Windows backends are selected by platform; a missing backend is a no-op.

Hardware and real-player checks stay with the maintainer: native Linux, local Flatpak rebuild, and the Windows build.
