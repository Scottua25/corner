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

## Next: calendar integrity and live verification

- Continue regression testing calendar behavior when changing it; Google controls feed update timing. The user acceptance tests for the existing Google workflow have passed.
- Expand recurrence support only with focused tests: `RANGE=THISANDFUTURE` and sub-daily rules currently fail safely, preserving the last complete cache. Continue testing modified and cancelled occurrences, time zones and feed reconciliation.
- Validate iCloud and CalDAV with disposable accounts, review credential migration and removal failure behavior, and implement native local/CalDAV event editing only after the read-only and browser flows are stable. Legacy Google OAuth code is isolated and not part of the intended product path.

## Later

- Live-test the revised settings interface, including keyboard access, validation and recovery messages, account form retention, subscription renaming and color choices, independent indicators, and synchronized weather location editing. The previous [settings audit](SETTINGS_AUDIT.md) is retained as historical context. Weather provider selection, dismissal preferences and finer control animations remain deferred; writable-calendar event editing and CalDAV/iCloud need further work.
- Profile comparable idle CPU, memory, subprocess activity and network requests before and after optimization, with calendar enabled and disabled and cached data loaded. Ensure no calendar helper persists between operations; do not infer savings from incomparable historical samples.
- Test native panel navigation, tray menus, fullscreen, theme changes, disabled animations and physical global shortcuts. Some Hyprland shortcuts may produce no observed event for dismissal. Defer multi-monitor implementation and validation until suitable hardware is available; preserve architectural compatibility in the meantime.
- Revisit deferred media, notifications and screenshot features only after the core is stable.
