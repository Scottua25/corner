# Roadmap

## Established

- Native Omarchy replacement bar in the existing Quickshell process, with a persistent masked surface, zero reservation, bottom-right clock, hover expansion, dashboard and rollback path.
- Island-derived theme-aware presentation, workspace controls, tray, session menu, weather and calendar cards, and embedded network, Bluetooth, power, audio, weather and calendar views. Omarchy notifications and OSD remain native.
- Categorized settings with validated, atomic external persistence and preservation of unknown fields. Clock/date, workspaces, visibility and ordering, weather, calendar filters and core behavior have implemented controls. Only bottom-right positioning currently works.
- Optional Chronica-derived calendar backend with on-demand Python synchronization, persistent cache, event dots, selected-day agenda, calendar visibility, multiple read-only subscriptions and local calendars. Agenda scrolling is independent of the month grid; event time and title occupy separate columns.
- Google Calendar display uses private iCal feeds, with event creation delegated to the user's browser or existing web app. This requires neither OAuth registration nor a hosted service. Two private feeds have been tested; private addresses remain in Secret Service. A successful feed fetch does not establish that Google has published recent changes.

## Next: calendar integrity and live verification

- Investigate why Google supplies certain recurring series in a fresh iCal feed even though the user cannot see them in Google Calendar. Compare the exact calendar and view, timezone, event status and publication behavior with user participation as needed. Cached and freshly retrieved occurrences already matched; do not repeat that diagnosis without new evidence, suppress feed events silently, or modify personal events.
- Test agenda scrolling, long titles, event time alignment, calendar visibility controls and the repaired settings error with real pointer input. Test the browser event draft with disposable data and verify offline cache and manual refresh without assuming Google updates feeds immediately.
- Expand recurrence support only with focused tests: `RANGE=THISANDFUTURE` and sub-daily rules currently fail safely, preserving the last complete cache. Continue testing modified and cancelled occurrences, time zones and feed reconciliation.
- Validate iCloud and CalDAV with disposable accounts, review credential migration and removal failure behavior, and implement native local/CalDAV event editing only after the read-only and browser flows are stable. Legacy Google OAuth code is isolated and not part of the intended product path.

## Later

- Implement and live-test the other five screen positions. Complete supported settings only when the corresponding behavior exists: weather provider selection, dismissal preferences and finer control animations are not implemented; default writable calendar selection and remote account management remain experimental. Validate live text entry, control ordering and vertical workspace sidebars.
- Profile comparable idle CPU, memory, subprocess activity and network requests before and after optimization, with calendar enabled and disabled and cached data loaded. Ensure no calendar helper persists between operations; do not infer savings from incomparable historical samples.
- Test native panel navigation, tray menus, fullscreen, theme changes, multiple monitors, disabled animations and physical global shortcuts. Some Hyprland shortcuts may produce no observed event for dismissal.
- Revisit deferred media, notifications and screenshot features only after the core is stable.
