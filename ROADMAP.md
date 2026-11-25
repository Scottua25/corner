# Roadmap

## Established

- Native replacement bar, persistent masked surface and zero reservation; bottom-right clock, hover and dashboard.
- Island-derived border, controls, indicators, dashboard cards and embedded network, Bluetooth, power, audio, weather and month-grid calendar views.
- Local settings model; weather location, units, interval, in-memory and file cache; local rollback scripts and preserved Island installation.
- Chronica backend staged in `calendar_backend/`, with isolated Corner paths, one-shot entry points, lock and credential-store checks. Disposable local event lifecycle tests pass. This is not yet connected to the UI.

## Next: calendar integration

- Wire the one-shot backend asynchronously into the existing embedded calendar; no persistent `--serve` helper. Load cached results promptly, serialize operations, guard overlapping sync and handle failures, stale data, retries and safe shutdown.
- Implement selected-day agenda, colored event indicators, filters, details and create/edit/delete flows with destination calendar, all-day and time-zone support. Retain read-only and unsupported recurring-edit restrictions. Ensure conflict handling avoids silent overwrites and duplication.
- Verify complete create/read/edit/delete and sync against a disposable local calendar, then implement account-specific controls and secure Secret Service-backed Google/CalDAV/iCloud and read-only iCalendar workflows. Ask for participation when Google Cloud setup or browser authorization is actually ready. Do not change personal events without explicit permission.
- Configure accounts, enabled calendars, colors, defaults, interval, week start and upcoming-event preferences without storing secrets in settings or Git. Test external changes, offline state, authentication failures and resource consumption.

## Later

- Settings interface and implementation of the prepared six positions, workspace orientation/count/dynamic mode, control ordering and indicator visibility.
- Improve native-panel interoperability and test back navigation, tray menus, weather caching failures, animations, fullscreen, theme changes and multiple monitors with real input.
- Broader media, notifications, screenshots and other deferred Island features only after the core is stable.
