# Session handoff — 2026-11-25

## Latest interaction refinements

- `058148e` fixes the hover clock: Island's unconnected clock `TapHandler` was competing with Corner's idle-sized `MouseArea`. The existing Corner mouse target now tracks the interpolated idle/hover pill bounds and supplies its highlight; persistent idle indicators retain priority. The redundant hover nine-dot button was removed, with width calculated from the remaining QuickActions; the dashboard launcher is unchanged.
- The revised plugin was activated by `omarchy restart shell`. `qmlformat` parsed both changed QML files; dashboard IPC open/close succeeded, no Corner QML errors or binding loops appeared in the new shell log, and Hyprland reported zero reserved space. The Island service remains stopped and the rollback snapshot and plugin link remain present. No graphical automation surface was available: the clock pill, interrupted animation, indicators and hover control clicks still need live pointer testing. The calendar backend was not changed.

- `696a76e` derives a smaller idle height from the rendered clock, keeping the font size and screen-corner coordinates; idle indicators are vertically centered in the shorter surface.
- `9e28f79` starts hover expansion only from the clock, retaining the expanded surface's 180 ms exit transfer delay. Active idle indicators remain separate click targets.
- `3bd5edc` adds an embedded session menu with Omarchy lock, suspend, supported hibernate, logout, restart and shutdown commands. Logout, restart and shutdown require an in-panel confirmation. Hibernate and suspend availability follow Omarchy's menu checks, evaluated on opening. The workspace-row power button is aligned to the currently implemented right corner; its mirroring must follow the effective corner when alternative positions are implemented.
- The updated checkout was activated with `omarchy restart shell` (a plugin rescan alone retained the previously loaded bar). QML parsed with `qmlformat`, scripts passed `bash -n`, and IPC opened each embedded view and closed back to dashboard. The running compositor reported zero reserved space after shell startup. The Island service remains stopped, the plugin symlink and rollback snapshot remain present. Rollback was not executed in this session.
- The current shell log showed no Corner QML errors or binding loops during IPC checks. It did contain portal registration and socket peer-closed warnings from shell startup. The environment did not expose a desktop UI automation surface, so clock hover, indicator click/geometry, confirmation, keyboard/outside dismissal and visual animation require live user testing. No actual lock, sleep or disruptive power action was invoked.
- The Chronica backend and calendar UI were not changed in this iteration. Resume calendar work as described below.

## Current state

The active checkout is `corner.bar` on Omarchy 4.5. The shell IPC responds, the plugin link points to this checkout, Island's service is stopped, and Hyprland reports `[0, 0, 0, 0]` reserved space. The ignored `shell-before-corner.json` backup exists. Run `./scripts/rollback` to restore the prior bar selection and restart Island; this was previously tested, but was not run again at this checkpoint. Never uninstall or overwrite the existing Island installation.

The tested baseline includes a bottom-right clock and main interaction that the user reported working. The latest dashboard has compact sliders, side-by-side weather/calendar cards, split action/navigation pills, tray, and embedded management views. Most later visual and pointer interactions have only IPC/runtime checks, not automated visual testing. Current calendar UI is the Island month grid; it does not display events. The weather cache and backoff paths have not had a controlled offline/failure test.

## Recent milestones

- `9d42be4` stages the Chronica backend; it is **not connected or active**.
- `7c4d2ca` reduces dashboard slider height.
- `22e4faa` adds information cards and persistent weather cache.
- `16df9d3` embeds the Island month calendar; `14f0008` embeds weather.
- `7c72623` defers audio sink resolution after a binding-loop warning; no recurrence in a subsequent startup check, but continue monitoring.
- `4b2e661` adds dashboard control pills and local preference normalization.

Chronica source is based on upstream commit `e633b4a9c34db6a197255b8d14a6348b60807c59`. The staged Python code uses separate Corner XDG state/config paths, a distinct Secret Service namespace, an operation lock and one-shot CLI commands. Persistent `--serve` is disabled. Credential-store failure prevents saving supported password fields, and newly obtained Google access tokens are not written to the auth file. These changes and the upstream account, sync, conflict and secret-handling paths still require a security and integration review before use with real accounts. No user Google authentication was performed. Local tests passed create, cached read, edit, delete, persistence and failure to save a password without a credential store, using temporary directories. No personal events were modified.

## Next session

Begin by connecting `calendar_backend/fetch-events.py` to the existing `calendar/Panel.qml` and dashboard through an asynchronous, one-shot operation coordinator. Use the cached output for immediate display. Do not use Chronica's persistent `Backend.qml` `--serve` workflow. Preserve a single-operation lock, add overlap protection, scheduling/backoff and explicit stale/offline/auth states; review conflict handling and secrets before enabling remote writes. Build and validate the event UI and complete disposable local end-to-end tests before preparing guided Google authorization. Request user participation only when Google Cloud setup or browser authorization is concretely ready.

No calendar backend process was left running after the prior tests. A five-second shell sample was approximately 3.8% CPU and 361 MB RSS; the earlier 0.5% figure was a lifetime average and is not a comparable before/after measurement. Collect comparable samples when the calendar is integrated.

## Useful checks

```sh
python3 -m unittest discover -s tests -p test_calendar_local.py -v
python3 -m py_compile calendar_backend/fetch-events.py calendar_backend/google-auth.py
omarchy-shell corner.bar status
hyprctl monitors -j
bash -n scripts/activate scripts/rollback
```

Settings live in `~/.config/omarchy-corner/settings.json` by default; weather cache is in `~/.cache/omarchy-corner/`; calendar state defaults to `~/.local/state/omarchy-corner/calendar/`. Respect XDG overrides. Machine-specific settings, credentials, cache and backup are not Git artifacts. See `README.md`, `AGENTS.md`, `ROADMAP.md` and `THIRD_PARTY.md`.
