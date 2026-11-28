# Roadmap

## Established

- Native Omarchy replacement bar in the existing Quickshell process, with a persistent masked surface, zero reservation, four selectable corner positions, clock, hover expansion, dashboard and rollback path.
- Island-derived theme-aware presentation, workspace controls, tray, session menu, weather and calendar cards, and embedded network, Bluetooth, power, audio, weather and calendar views. Omarchy notifications and OSD remain native.
- Categorized settings with validated, atomic external persistence and preservation of unknown fields. Position, clock/date, workspaces, visibility and ordering, weather, calendar filters and core behavior have implemented controls.
- Optional Chronica-derived calendar backend with on-demand Python synchronization, persistent cache, event dots, selected-day agenda, calendar visibility, multiple read-only subscriptions and local calendars. Agenda scrolling is independent of the month grid; event time and title occupy separate columns.
- Google Calendar display uses private iCal feeds, with event creation delegated to the user's browser or existing web app. This requires neither OAuth registration nor a hosted service. Two private feeds have been tested; private addresses remain in Secret Service. A successful feed fetch does not establish that Google has published recent changes.
- Live testing resolved the reported obsolete recurring-event discrepancy: Google retained the series in its feed, which Corner interpreted correctly. Deleting a historical occurrence with “This and following events” and refreshing the feed resolved it; see README troubleshooting.
- The hybrid Google iCal/browser calendar is accepted and feature-complete for the initial release. User testing passed multiple subscriptions, agenda scrolling and navigation, recurrence, visibility and markers, browser event drafts, feed synchronization after event changes, offline recovery and persistence across reboot.
- The user has live-tested screen positioning and selected the four corners as the intended scope; top-center and bottom-center are intentionally excluded. The initial release targets one monitor.
- The user has accepted the settings refinements through `6205390`, reporting that the settings and controls appear to function as intended.

## Release priorities

1. **Performance profiling and resource optimization.** Measure comparable idle and active CPU, memory, network requests and subprocess activity, with calendar enabled and disabled and cached data loaded. Verify that calendar helpers exit between operations. Optimize only after establishing a repeatable baseline.
2. **Installation, update and rollback reliability.** Test installation and updates on suitable disposable setups, verify preservation of external preferences and private data, and exercise the documented rollback without uninstalling the existing Island installation. Observe the previously reported transient notification-service startup timeout during restart testing; it is not a confirmed Corner defect.
3. **Final regression testing.** Verify the accepted settings and controls, four corners, calendar workflows, native panel navigation, tray menus, fullscreen, theme changes, disabled animations and global shortcuts. Use disposable calendar data for writes and do not modify personal events without permission. Google controls iCal feed update timing; unsupported `RANGE=THISANDFUTURE` and sub-daily recurrence rules continue to fail safely.
4. **Public release preparation.** Review documentation, dependencies, attribution and licenses, security and credential handling, packaging and installation guidance, and the release checklist before publication.

## Deferred

- Multi-monitor support awaits suitable hardware and live testing; retain architectural compatibility without advertising unverified behavior.
- iCloud and CalDAV remain experimental; validate with disposable accounts before expanding support. Native local/CalDAV event editing remains future work. Direct Google OAuth is not the product path.
- Weather provider selection, configurable panel dismissal, finer control animations and deferred media, notification and screenshot features are outside the current release priorities.
