# Corner

Corner (`corner.bar`) is an experimental native Omarchy 4.5 replacement-bar plugin. It runs in the existing Omarchy Quickshell process and uses a persistent, screen-sized layer surface with an input region confined to the visible corner when idle. It reserves no screen space. This is a development prototype, not a finished release.

The surface can be anchored at any of the four screen corners, which the user has live-tested. Center positions are intentionally outside the project scope. The initial release targets a single monitor; multi-monitor support is deferred until it can be tested with suitable hardware. The surface shows a clock and active status indicators, expands inward on hover, and opens a dashboard on click. The dashboard includes workspaces, a launcher, controls, sliders, system tray, weather and calendar cards. Network, Bluetooth, power, audio, weather and calendar views are adapted into the surface. Existing Omarchy notification and OSD plugins remain in use.

Bluetooth discovery starts only when requested in its management view. Use **Scan for devices** or press `S` to start or stop it; leaving the view stops a scan started by Corner.

The dashboard media card follows MPRIS sessions and offers playback controls, seeking when supported and direct selection from a scrollable strip of application icons. Selecting a player is passive. When Play is pressed in Corner, it first requests a pause from other currently playing sessions that advertise an explicit Pause operation; Pause affects only the selected session. If another player does not confirm its pause within 1.5 seconds, Corner reports an error and does not start the selected player. Toggle-only players are skipped. The card can be hidden independently in Controls settings. Artwork is loaded on demand from local files or HTTPS URLs while the dashboard is open; other URL schemes use a placeholder.

The power view reads available battery telemetry directly from sysfs while open. Battery flow is measured at the battery and is not total system consumption. On systems with multiple batteries, detailed telemetry currently uses the first present system battery. An exposed charge limit is displayed, but a stopped charge is not labeled as threshold holding unless hardware explicitly reports that state. A bolt beside the clock indicates external power: amber while charging and green while plugged in without charging. Its visibility can be changed independently in Controls settings.

The calendar view displays cached events from local calendars, read-only iCalendar subscriptions and experimental CalDAV sources. Google Calendar uses a private iCalendar subscription for display; no Google Cloud project or OAuth registration is required. The calendar panel can open an existing Google Calendar web app or the default browser, and its New event form opens a prefilled Google Calendar draft for the user to review and save. Native editing for local and CalDAV calendars remains future work. Two private Google feeds have been exercised in the running installation; other remote providers remain unverified.

The hybrid Google iCalendar and browser integration is feature-complete for the initial release. User acceptance covered multiple subscriptions, combined agenda and scrolling, recurrence, visibility and markers, navigation, browser event drafts, feed updates after event changes, offline recovery, and persistence across reboot. Google controls feed update timing; browser drafts must still be saved by the user.

The agenda scrolls independently of the month grid and uses separate time and title columns. Feed reconciliation handles deletions and supported recurrence exceptions while preserving the cache on failed retrieval. `RANGE=THISANDFUTURE` and sub-daily recurrence rules are unsupported and fail safely instead of replacing the cache with partial results. See [HANDOFF.md](HANDOFF.md) for the current release status.

## Requirements

- A compatible Omarchy 4.5 desktop with its native shell, Quickshell, Hyprland, Wayland and the Omarchy plugin commands. Core controls use the native Omarchy and Quickshell services and normal Omarchy utilities; individual device features require their corresponding services and tools, such as NetworkManager/`nmcli`, BlueZ, PipeWire, UPower, power-profiles-daemon and `brightnessctl`.
- Weather is optional and uses `curl`. Calendar is optional and uses Python 3's standard library. Private subscriptions and remote credentials require `secret-tool` and an unlocked Secret Service. Browser event management needs a working default browser or an Omarchy Google Calendar web app. Missing optional tools can make their corresponding features unavailable; they are not installation prerequisites.
- Battery details use Linux sysfs and only show attributes the hardware exposes. Media playback requires an MPRIS-capable player. Icon glyphs rely on the desktop's configured icon font.

Weather uses the Island/Omarchy wttr.in, Open-Meteo and, for automatic location, geo.omarchy.org flows. Corner's weather location is shared by its settings and weather panel; a blank location selects automatic detection. Weather updates can be disabled independently of card visibility; cached data and preferences remain. The last response is cached under `${XDG_CACHE_HOME:-~/.cache}/omarchy-corner/`.

## Installation, updates and removal

Use Omarchy's native plugin manager from a running, compatible Omarchy session. Corner is currently private: the installing account needs Git access to the repository. Review and trust the plugin before enabling it; plugins execute in the shell process. Note your current bar's plugin ID before switching if you may want to restore it.

```sh
omarchy plugin add https://github.com/Scottua25/omarchy-corner.git
omarchy plugin enable corner.bar
```

The manager clones and validates the plugin, and enabling it selects Corner as the replacement bar. Neither Island nor any prior Corner installation is required. Keep the installed checkout clean so native updates can fast-forward:

```sh
omarchy plugin update corner.bar
```

To return to the built-in bar, or to a previously used installed bar, enable it explicitly before removing Corner. The manager does not remember an arbitrary previously selected bar.

```sh
omarchy plugin enable omarchy.bar
omarchy plugin remove corner.bar
```

To restore another installed bar, substitute its ID for `omarchy.bar`. Omarchy's current implementation falls back to its built-in bar when the selected replacement is disabled or removed; explicitly choosing the desired bar avoids assuming it remembers your previous selection. Removal preserves Corner's external preferences, calendar accounts, credentials and cached data. The native manager does not provide Corner-specific data purge or automatic rollback to an older plugin version. Keep independent backups as appropriate. Its updater validates after the fast-forward and rolls back a validation failure; interrupted-update recovery and restoring an older version are not guaranteed by this plugin. Manifest validation does not guarantee runtime compatibility with every Omarchy version. The complete native lifecycle still needs testing on a clean stock Omarchy 4.5 installation.

Developer testing uses a separate checkout and a temporary, reversible Git revision in the existing native plugin checkout; see [DEVELOPMENT.md](DEVELOPMENT.md). Never run destructive lifecycle tests against a working desktop.

User preferences are outside the repository at `${XDG_CONFIG_HOME:-~/.config}/omarchy-corner/settings.json`. The dashboard footer gear opens embedded settings for supported appearance, workspaces, controls, weather, calendar and behavior preferences. Changes are validated, saved atomically and applied live; reset preserves unrecognized fields. Four screen-corner positions are selectable. Weather provider selection and configurable panel dismissal remain unavailable. Vertical workspace sidebar position can be set to Automatic, Left or Right. Calendar visibility filters use stable calendar IDs; legacy name-based filters are retained for compatibility. Calendar sync is opt-in and can be enabled in Calendar settings; its interval is 5–1440 minutes (default 15). Chronica calendar sources are stored separately in `${XDG_CONFIG_HOME:-~/.config}/omarchy-corner/calendars.json`, and its cache in `${XDG_STATE_HOME:-~/.local/state}/omarchy-corner/calendar/`. To add a Google feed, open Accounts in Corner settings, choose iCal feed, and enter a name and the secret address from Google Calendar Settings → your calendar → Integrate calendar. Paste that address only into Corner, not chat or logs. A working Secret Service and `secret-tool` are required; private subscription URLs and remote credentials are stored in the credential store and operations fail closed when unavailable. Account settings offer Google, custom browser URL or no web destination per calendar. A successful feed retrieval does not guarantee recent Google changes have reached its feed; cached data remains available on retrieval failure. Saving a browser draft is completed in Google Calendar and is not reported by Corner as synchronized. Keep credentials and personal data out of Git.

Calendar account setup is in the separate Accounts category. Google iCal is supported; CalDAV and iCloud are experimental. Hiding a calendar changes its presentation, not whether it is fetched. Individual caffeine, DND and mute indicators can be enabled independently. A failed preferences write is shown as unsaved with retry and reload controls. Recovery from a malformed settings file first copies it to a timestamped backup alongside the settings file. Resetting preferences leaves calendar accounts, credentials and cached data intact.

The user has accepted the settings refinements and both performance optimization rounds. The next priorities are clean-system installation and update verification, final regression testing and public release preparation. Multi-monitor support remains deferred.

## Troubleshooting

### Obsolete recurring Google Calendar events

Google's iCalendar feed can retain an open-ended recurring series even when future occurrences no longer appear in Google Calendar's web interface. Corner displays the events supplied by the feed; a successful refresh may continue to show them until the feed changes.

For a series you want to remove, the following workaround was verified in live testing:

1. Search Google Calendar for the obsolete recurring event.
2. Locate a historical occurrence that is still present.
3. Delete that occurrence and choose **This and following events**. This also deletes the selected historical occurrence.
4. Refresh the calendar feed in Corner. Google controls when feed changes become available, so the update may not appear immediately.

A [Google Calendar community discussion](https://www.reddit.com/r/GoogleCalendar/comments/1shrcrc/zombie_repeating_calendar_events_showing_up_in/) describes a similar issue and workaround.

## Validation

```sh
node tests/test_settings.js
TZ=America/New_York node tests/test_event_url.js
python3 -m unittest discover -s tests -p 'test_calendar*.py' -v
python3 -m py_compile calendar_backend/fetch-events.py calendar_backend/accounts.py calendar_backend/web_calendar.py
node tests/test_battery.js
node tests/test_media.js
omarchy plugin validate .
omarchy-shell corner.bar status
hyprctl monitors -j
```

The automated calendar tests use temporary XDG directories and disposable local events; the separate user acceptance tests covered the Google subscription and browser workflow. See [HANDOFF.md](HANDOFF.md) for the current state and limitations, and [THIRD_PARTY.md](THIRD_PARTY.md) for source and license attribution.

## Licensing

Corner’s original contributions are licensed under the [MIT License](LICENSE). Third-party components retain their own copyright and license notices, listed in [THIRD_PARTY.md](THIRD_PARTY.md).
