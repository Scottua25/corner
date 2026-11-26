# Corner

Corner (`corner.bar`) is an experimental native Omarchy 4.5 replacement-bar plugin. It runs in the existing Omarchy Quickshell process and uses a persistent, screen-sized layer surface with an input region confined to the visible corner when idle. It reserves no screen space. This is a development prototype, not a finished release.

The current implementation is anchored at the bottom-right. It shows a clock and active status indicators, expands on hover, and opens a dashboard on click. The dashboard includes workspaces, a launcher, controls, sliders, system tray, weather and calendar cards. Network, Bluetooth, power, audio, weather and calendar views are adapted into the surface. Existing Omarchy notification and OSD plugins remain in use. User testing confirmed the main clock and interaction baseline before later changes; recent controls, cards and panels still need live testing.

The calendar view displays a month grid with event markers and a selected-day agenda; the dashboard shows the next cached event. An optional one-shot Chronica backend loads cached data and synchronizes on a timer or manual request. Account settings include local, ICS, CalDAV and Google workflows, but remote providers have not yet been verified against live accounts. Google sign-in needs a project-owned OAuth application; no shared client is configured. Event editing remains unfinished.

## Requirements

- Omarchy 4.5 with its shell and supported Quickshell services; Hyprland and a Wayland session.
- Existing Omarchy utilities and installed desktop services used by the adapted panels, including NetworkManager, PipeWire, UPower and BlueZ as applicable.
- Python 3 for optional calendar synchronization and tests; `secret-tool` and a working Secret Service will be required for credentials. Weather uses `curl` and network services. The shell uses `hyprctl` and `jq` to read the border.

Weather uses the Island/Omarchy wttr.in, Open-Meteo and, for automatic location, geo.omarchy.org flows. Weather settings and refresh interval are local; its last response is cached under `${XDG_CACHE_HOME:-~/.cache}/omarchy-corner/`.

## Local activation and rollback

These scripts are designed for the existing Island installation used during development, not as a general installer. Inspect them before use. From the checkout:

```sh
./scripts/activate
```

Activation records the current shell configuration in the ignored `shell-before-corner.json`, links this checkout into the user plugin directory, temporarily stops `omarchy-island.service`, selects `corner.bar`, and requests a shell rescan. It does not uninstall Island. The backup is machine-specific: do not delete or commit it while relying on this rollback. Keep the checkout at the same path while its plugin symlink is active.

To restore the previous bar selection and start Island:

```sh
./scripts/rollback
```

Rollback restores only the previous `bar.id` from the backup, removes the link if it points to this checkout, rescans, and starts the Island service. It does not restore a complete snapshot of every desktop setting. This procedure was exercised during the prototype handover; verify the result in the running session.

User preferences are outside the repository at `${XDG_CONFIG_HOME:-~/.config}/omarchy-corner/settings.json`. The dashboard footer gear opens embedded settings for supported appearance, workspaces, controls, weather, calendar and behavior preferences. Changes are validated, saved atomically and applied live; reset preserves unrecognized fields. Bottom-right is the only implemented screen position; the other positions, weather provider selection, account connection and configurable panel dismissal are marked unavailable. Calendar visibility filters use stable calendar IDs; legacy name-based filters are retained for compatibility. Calendar sync is opt-in: set `calendar.enabled` to `true` in that settings file, and optionally set `calendar.syncMinutes` (5–1440; default 15). Chronica calendar sources are stored separately in `${XDG_CONFIG_HOME:-~/.config}/omarchy-corner/calendars.json`, and its cache in `${XDG_STATE_HOME:-~/.local/state}/omarchy-corner/calendar/`. Remote account setup is experimental and has not been validated with live providers or an actual credential store; keep real accounts disconnected until that work is complete. Passwords, usernames, private URLs and Google tokens use the system credential store, and operations fail closed when it is unavailable. Keep credentials and personal data out of Git.

## Validation

```sh
node tests/test_settings.js
python3 -m unittest discover -s tests -p 'test_calendar*.py' -v
python3 -m py_compile calendar_backend/fetch-events.py calendar_backend/google-auth.py
bash -n scripts/activate scripts/rollback
omarchy-shell corner.bar status
hyprctl monitors -j
```

The calendar tests use temporary XDG directories and disposable local events. They do not validate online providers or pointer interactions in the calendar UI. See [HANDOFF.md](HANDOFF.md) for the current state and limitations, and [THIRD_PARTY.md](THIRD_PARTY.md) for source and license attribution.
