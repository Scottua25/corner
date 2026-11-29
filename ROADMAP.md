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
- Both performance optimization rounds have passed the user's live testing and are complete for the initial release. The baseline and focused validation are in [PERFORMANCE_AUDIT.md](PERFORMANCE_AUDIT.md).
- Battery telemetry uses native power state and visibility-scoped sysfs reads; the independent external-power indicator and power panel passed initial live testing. Detailed telemetry currently uses the first present system battery.
- The MPRIS media card provides artwork, capability-aware playback and seeking, and direct player selection. The user reports live source selection and playback handoff passed. Selection is passive; explicit Play requests pauses from other eligible players, while Pause affects only the selected player.
- Native Omarchy plugin management is the supported installation, update and removal path. Corner is independent of Island. User data lives outside the plugin checkout. Native removal returns a selected replacement bar to the built-in bar; it does not remember an arbitrary previous selection or provide a version rollback facility.
- The older reconstructed legacy rollback record is not a verified original backup. Historical custom recovery infrastructure remains in Git history; separate local recovery snapshots are not distributed.

## Release priorities

1. **Clean-system lifecycle verification.** Exercise installation, update, version rollback, bar restoration and removal on a disposable stock Omarchy 4.5 desktop, including no Island, missing optional calendar dependencies, previous-bar selection, and retention of external preferences and credentials. Native update and removal must be verified without assuming automatic version rollback or data purge; prior custom-installer simulations do not validate the native manager. Observe the previously reported transient notification-service startup timeout during restart testing; it is not a confirmed Corner defect.
2. **Final regression testing.** Verify the accepted settings and controls, four corners, calendar workflows, native panel navigation, tray menus, fullscreen, theme changes, disabled animations and global shortcuts. Use disposable calendar data for writes and do not modify personal events without permission. Google controls iCal feed update timing; unsupported `RANGE=THISANDFUTURE` and sub-daily recurrence rules continue to fail safely.
3. **Public release preparation.** Select a project-wide license for Corner’s original code, then review dependencies, attribution, security, native installation guidance and the release checklist before publication. Keep the repository private until authorized otherwise.

## Deferred

- Multi-monitor support awaits suitable hardware and live testing; retain architectural compatibility without advertising unverified behavior.
- iCloud and CalDAV remain experimental; validate with disposable accounts before expanding support. Native local/CalDAV event editing remains future work. Direct Google OAuth is not the product path.
- Weather provider selection, configurable panel dismissal, finer control animations and deferred media, notification and screenshot features are outside the current release priorities.
