# Session handoff — 2026-11-25

## Current state — account integration and layout

- `fcca4f6` makes settings height follow category content, moves vertical workspaces into an edge sidebar beside the dashboard, and aligns date typography and baseline with the clock. IPC geometry checks confirmed category targets change and a vertical sidebar is present beside the main controls. Pointer, text and visual animation checks require live testing.
- `09beeba` adds an experimental one-shot account manager adapted from Chronica setup and Google OAuth, with stable opaque calendar IDs, local/ICS/CalDAV/iCloud discovery, Google client import and browser flow, account removal, color/visibility settings, and a reserved default writable selection. Discovery currently imports all calendars; visibility controls filter the display. Google authentication currently supports one account. Google has no Corner-owned OAuth client configured; an advanced personal-client import exists but is not the desired end-user experience. A project-owned application and its provisioning/verification are needed before one-click sign-in can work.
- Security work stores usernames, passwords, private subscription/CalDAV URLs and Google credentials in the credential store, rejects command-line payloads, suppresses OAuth URL logging, rejects HTTPS downgrade redirects, and disables upstream calendar-text translation. Existing plaintext source data requires successful keyring migration before use. A failed credential-store operation does not save plaintext. Removal clears only explicitly selected secret IDs rather than scanning and deleting unrelated keyring entries. This is a focused code review and mocked testing, not a completed live remote-provider security validation.
- Validation: ten disposable calendar/account tests passed, including local lifecycle, separate IDs for duplicate names, mocked keyring-only URL/password storage, keyring failure and mocked Google refresh. A live test temporarily redirected the account process to isolated XDG directories and verified add/list/remove through the running QML coordinator; instrumentation and test data were removed. Settings category sizing and vertical sidebar geometry were checked by IPC with original settings restored. QML parsing, Python compilation and zero-reservation checks were performed; no real online account, Google authorization, personal event or real keyring credential was used. The account UI has not had live visual or keyboard testing.
- Next: validate remote workflows with disposable accounts and a real Secret Service, review migration/removal failure behavior and test Google OAuth and synchronization only after a project-owned client is provisioned. Verify selection before synchronization, multiple Google accounts and full per-source status before claiming complete account management. Do not require end users to create Google Cloud projects, and do not modify personal events without explicit permission.

## Current state — settings interface

- `15e7145` extends and validates the external settings model; `b422c87` adds the embedded settings view and connects supported preferences. Open it with the dashboard footer gear or `omarchy-shell corner.bar settings`. Settings writes use `FileView.atomicWrites`, preserve unknown fields and reject invalid editable values. Reset asks for confirmation and removes known fields while preserving unknown ones.
- Working controls cover 12/24-hour clock, date presets/custom format and live preview; fixed/dynamic horizontal or vertical workspace buttons (dynamic shows up to ten, including active); control visibility/order, card and indicator visibility; weather location, units and refresh; calendar enablement, interval, first day, upcoming card and source visibility; hover, surface morph timing and power confirmation. Calendar visibility now uses stable IDs, with legacy name-based filters supported for compatibility.
- `656e379` keeps the calendar week-start binding separate from the adapted panel's other settings, so its existing local panel preferences remain independent.
- Only bottom-right positioning is implemented. The graphical selector marks the other five positions unavailable. Weather provider selection and panel-dismissal preferences remain unavailable; account setup and default destination are experimental. The animation toggle affects Corner surface morphs; smaller control animations are not yet individually configurable. Do not present reserved fields as implemented.
- Validation: `node tests/test_settings.js`, Python local-calendar tests, QML parsing and runtime logs passed. A temporary live test checked valid and invalid saves, rapid scalar edits, reset and preservation of an unknown field; the original settings were restored. Disposable local calendar data confirmed source visibility filtering and was removed. Settings IPC opened in the existing shell; Hyprland reported zero reserved space. No GUI automation surface was available, so visual layout, clicking and keyboard editing still require user testing. Island remains installed, its service is stopped, and the rollback snapshot remains available.

## Current state — calendar foundation

- `e1a4f48` sizes the session menu from its visible button and confirmation rows. The current bottom-right anchor and existing surface animation remain in use.
- `4ab676b` switches from exclusive keyboard focus to Omarchy's 75 ms focus prime followed by on-demand focus; `a932d19` avoids dismissing on repeated active-window events caused by title changes. Hyprland workspace/focus and relevant window events dismiss Corner. This cannot guarantee dismissal for shortcuts that generate no subscribed Hyprland event (for example, some resize actions); physical Super-key handling, text entry and Escape need live testing. No user keybindings were duplicated or changed.
- `bd4d6bb` connects the adapted Chronica backend to one shared asynchronous coordinator. The optional calendar shows colored event dots, a selected-day agenda, upcoming dashboard event, synchronization status and manual refresh. Cached events load when enabled. Sync runs on demand or at the configured interval, with overlap protection, a deadline and retry backoff; a failed source no longer overwrites the last complete cache. The enabled setting defaults to false. Enable with `calendar.enabled: true` and set `calendar.syncMinutes` in the existing external settings file if desired. Event editing UI has not been added; account controls are experimental as described above.
- Validation used disposable local events and temporary configuration. Three Python tests pass, including create/read/edit/delete and preservation of cached results after a failed sync. The running Corner instance loaded a disposable cached event on startup and exposed it as upcoming, opened the calendar view and completed a one-shot sync. The original settings were restored, in-memory events cleared and test files removed. Online providers and real accounts were not tested. The QML runner could not load Quickshell's built-in plugin outside its shell, so these checks do not prove visual rendering or pointer behavior.
- Each dashboard and embedded panel was opened via IPC, and a Hyprland workspace dispatch dismissed it; the previous workspace was restored. This is not a physical-keyboard test. QML format parsing, Python compilation and runtime-log checks passed. The shell is running the revised checkout, zero screen space is reserved, Island remains installed and its service is stopped. The plugin link and ignored rollback snapshot exist; rollback was not run this session. Run `./scripts/rollback` to restore the previous bar and Island.

## Recent milestones

- `9d42be4` stages the Chronica backend; `bd4d6bb` connects its optional local calendar foundation.
- `7c4d2ca` reduces dashboard slider height.
- `22e4faa` adds information cards and persistent weather cache.
- `16df9d3` embeds the Island month calendar; `14f0008` embeds weather.
- `7c72623` defers audio sink resolution after a binding-loop warning; no recurrence in a subsequent startup check, but continue monitoring.
- `4b2e661` adds dashboard control pills and local preference normalization.

Chronica source is based on upstream commit `e633b4a9c34db6a197255b8d14a6348b60807c59`. The staged Python code uses separate Corner XDG state/config paths, a distinct Secret Service namespace, an operation lock and one-shot CLI commands. Persistent `--serve` is disabled. Credential-store failure prevents saving supported password fields, and newly obtained Google access tokens are not written to the auth file. These changes and the upstream account, sync, conflict and secret-handling paths still require a security and integration review before use with real accounts. No user Google authentication was performed. Local tests passed create, cached read, edit, delete, persistence and failure to save a password without a credential store, using temporary directories. No personal events were modified.

## Next session

First live-test the settings categories, scrolling, text entry, controls, reset confirmation, workspace layouts, calendar dots, day selection, agenda, dashboard card, refresh status and session-menu sizing. Implement and validate the other five positions before enabling them in settings. Test Super+Arrow and other window-management shortcuts, Escape and text fields in each panel; some shortcuts may not emit an observable Hyprland event, so document or resolve that limitation without duplicating bindings. Then continue calendar event details, filtering and editing against disposable local data. Review remote-provider authentication, credential handling and conflict semantics before enabling real accounts, and request user participation only when Google authorization is ready. Do not change personal events without explicit permission.

The calendar coordinator is opt-in and uses on-demand Python only; no calendar process should persist between operations. The current sync cache window is defined by Chronica (45 days back and 90 days forward). Calendar sources, event data and credentials remain outside Git. The previously recorded shell CPU/memory samples are not comparable; measure comparable idle samples when evaluating resource use.

## Useful checks

```sh
node tests/test_settings.js
python3 -m unittest discover -s tests -p 'test_calendar*.py' -v
python3 -m py_compile calendar_backend/fetch-events.py calendar_backend/google-auth.py
omarchy-shell corner.bar status
hyprctl monitors -j
bash -n scripts/activate scripts/rollback
```

Settings live in `~/.config/omarchy-corner/settings.json` by default; weather cache is in `~/.cache/omarchy-corner/`; calendar state defaults to `~/.local/state/omarchy-corner/calendar/`. Respect XDG overrides. Machine-specific settings, credentials, cache and backup are not Git artifacts. See `README.md`, `AGENTS.md`, `ROADMAP.md` and `THIRD_PARTY.md`.
