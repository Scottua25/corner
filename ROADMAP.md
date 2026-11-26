# Roadmap

## Established

- Native replacement bar, persistent masked surface and zero reservation; bottom-right clock, hover and dashboard.
- Island-derived border, controls, indicators, dashboard cards and embedded network, Bluetooth, power, audio, weather and month-grid calendar views.
- Embedded categorized settings, validated atomic external settings persistence and preservation of unknown fields; working clock/date, workspaces, dashboard controls, calendar filters, weather, indicators and core behavior settings. Weather cache, local rollback scripts and Island installation are preserved.
- Chronica backend connected to the optional calendar view through one-shot sync, cached events, a selected-day agenda, event dots and an upcoming-event card. Experimental account controls and keyring-only secret handling have local and mocked tests; real remote providers remain unverified.

## Next: calendar integration

- Live-test the guided private iCalendar flow with a user-controlled Google subscription and a working Secret Service; do not ask for the private URL in chat. Verify multiple feeds, refresh failures, cache persistence and Google feed latency.
- Live-test the Google Calendar web-app detection and browser event draft, including time zones, all-day dates, long fields and event links. A browser draft is not a saved or synchronized event until the user saves it and the feed subsequently updates.
- Validate iCloud and CalDAV with disposable accounts, review keyring migration/removal failure behavior, and implement native local/CalDAV event editing only after the read-only and browser flows are stable. Do not modify personal events without explicit permission.
- Direct Google Calendar API/OAuth registration is intentionally not part of the product path. Legacy OAuth code remains isolated for compatibility, and legacy Google API sources are excluded from synchronization.

## Later

- Implement and live-test the remaining five positions; the settings selector currently marks them unavailable. Add supported provider selection and configurable dismissal and control animations only when their behavior is implemented. Complete live visual and input testing of settings, workspace orientation, sidebar position and control ordering.
- Improve native-panel interoperability and test back navigation, tray menus, weather caching failures, animations, fullscreen, theme changes and multiple monitors with real input.
- Broader media, notifications, screenshots and other deferred Island features only after the core is stable.
