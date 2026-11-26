# Roadmap

## Established

- Native replacement bar, persistent masked surface and zero reservation; bottom-right clock, hover and dashboard.
- Island-derived border, controls, indicators, dashboard cards and embedded network, Bluetooth, power, audio, weather and month-grid calendar views.
- Embedded categorized settings, validated atomic external settings persistence and preservation of unknown fields; working clock/date, workspaces, dashboard controls, calendar filters, weather, indicators and core behavior settings. Weather cache, local rollback scripts and Island installation are preserved.
- Chronica backend connected to the optional calendar view through one-shot sync, cached events, a selected-day agenda, event dots and an upcoming-event card. Experimental account controls and keyring-only secret handling have local and mocked tests; real remote providers remain unverified.

## Next: calendar integration

- Complete live visual and pointer testing of the calendar foundation and add explicit stale/authentication status. Verify scheduling, retries and shutdown under failure.
- Implement calendar filters, details and create/edit/delete flows with destination calendar, all-day and time-zone support. Retain read-only and unsupported recurring-edit restrictions. Ensure conflict handling avoids silent overwrites and duplication.
- Complete the remote-account security review and test iCloud, CalDAV and ICS with disposable accounts and a real Secret Service. Provision a Corner-owned Google OAuth application and validate browser authorization and sync; end users should not have to create their own Google Cloud projects. Google account support is currently limited to one account, and discovery currently imports all calendars before visibility filtering. Do not change personal events without explicit permission.
- Configure accounts, enabled calendars, colors, defaults, interval, week start and upcoming-event preferences without storing secrets in settings or Git. Test external changes, offline state, authentication failures and resource consumption.

## Later

- Implement and live-test the remaining five positions; the settings selector currently marks them unavailable. Add supported provider selection and configurable dismissal and control animations only when their behavior is implemented. Complete live visual and input testing of settings, workspace orientation and control ordering.
- Improve native-panel interoperability and test back navigation, tray menus, weather caching failures, animations, fullscreen, theme changes and multiple monitors with real input.
- Broader media, notifications, screenshots and other deferred Island features only after the core is stable.
