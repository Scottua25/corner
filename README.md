# Corner

Corner (`corner.bar`) is an experimental native Omarchy 4.5 replacement-bar plugin. It runs in the existing Omarchy Quickshell process and uses a persistent, screen-sized layer surface with an input region confined to the visible corner when idle. It reserves no screen space. This is a development prototype, not a finished release.

The surface can be anchored at any of the four screen corners, which the user has live-tested. Center positions are intentionally outside the project scope. The initial release targets a single monitor; multi-monitor support is deferred until it can be tested with suitable hardware. The surface shows a clock and active status indicators, expands inward on hover, and opens a dashboard on click. The dashboard includes workspaces, a launcher, controls, sliders, system tray, weather and calendar cards. Network, Bluetooth, power, audio, weather and calendar views are adapted into the surface. Existing Omarchy notification and OSD plugins remain in use.

Bluetooth discovery starts only when requested in its management view. Use **Scan for devices** or press `S` to start or stop it; leaving the view stops a scan started by Corner.

The dashboard media card follows MPRIS sessions and offers playback controls, seeking when supported and direct selection from a scrollable strip of application icons. Selecting a player is passive. When Play is pressed in Corner, it first requests a pause from other currently playing sessions that advertise an explicit Pause operation; Pause affects only the selected session. If another player does not confirm its pause within 1.5 seconds, Corner reports an error and does not start the selected player. Toggle-only players are skipped. The card can be hidden independently in Controls settings. Artwork is loaded on demand from local files or HTTPS URLs while the dashboard is open; other URL schemes use a placeholder.

The power view reads available battery telemetry directly from sysfs while open. Battery flow is measured at the battery and is not total system consumption. On systems with multiple batteries, detailed telemetry currently uses the first present system battery. An exposed charge limit is displayed, but a stopped charge is not labeled as threshold holding unless hardware explicitly reports that state. A bolt beside the clock indicates external power: amber while charging and green while plugged in without charging. Its visibility can be changed independently in Controls settings.

The calendar view displays cached events from local calendars, read-only iCalendar subscriptions and experimental CalDAV sources. Google Calendar uses a private iCalendar subscription for display; no Google Cloud project or OAuth registration is required. The calendar panel can open an existing Google Calendar web app or the default browser, and its New event form opens a prefilled Google Calendar draft for the user to review and save. Native editing for local and CalDAV calendars remains future work. Two private Google feeds have been exercised in the running installation; other remote providers remain unverified.

The hybrid Google iCalendar and browser integration is feature-complete for the initial release. User acceptance covered multiple subscriptions, combined agenda and scrolling, recurrence, visibility and markers, navigation, browser event drafts, feed updates after event changes, offline recovery, and persistence across reboot. Google controls feed update timing; browser drafts must still be saved by the user.

The agenda scrolls independently of the month grid and uses separate time and title columns. Feed reconciliation handles deletions and supported recurrence exceptions while preserving the cache on failed retrieval. `RANGE=THISANDFUTURE` and sub-daily recurrence rules are unsupported and fail safely instead of replacing the cache with partial results. See [HANDOFF.md](HANDOFF.md) for remaining visual tests.

## Requirements

- Omarchy 4.5 with a running native shell, Quickshell, Hyprland and a Wayland session. The installer checks the 4.5 version and shell API, and requires `bash`, `jq`, `flock`, `hyprctl`, `quickshell`, `omarchy-shell`, `omarchy-plugin-validate`, standard core utilities and Qt's `qmlformat`.
- Panel features use Omarchy utilities and desktop services including NetworkManager, PipeWire, UPower and BlueZ where available. Brightness uses `brightnessctl`; audio and network management use tools such as `pactl` and `nmcli`.
- Optional calendar operations use Python 3's standard library. Private subscriptions and credentials require `secret-tool` and an unlocked Secret Service. Weather requests require `curl`. These optional dependencies are checked with warnings and do not block core installation.

Weather uses the Island/Omarchy wttr.in, Open-Meteo and, for automatic location, geo.omarchy.org flows. Corner's weather location is shared by its settings and weather panel; a blank location selects automatic detection. An older location stored only in Omarchy's separate weather settings must be entered in Corner to keep using it. Weather updates can be disabled in Weather settings independently of card visibility; disabling stops weather requests while retaining cached data and preferences. The refresh interval is local; the last response is cached under `${XDG_CACHE_HOME:-~/.cache}/omarchy-corner/`.

## Installation, updates and removal

From a local checkout on a compatible running Omarchy session:

```sh
./scripts/activate
```

The installer validates the manifest and QML, stages a release under `${XDG_DATA_HOME:-~/.local/share}/omarchy-corner/releases/`, and links it at Omarchy's user plugin location `~/.config/omarchy/plugins/corner.bar`. It records the prior bar selection under `${XDG_STATE_HOME:-~/.local/state}/omarchy-corner/installation/`, selects Corner, rescans, and waits for the staged build to answer. It changes only the bar ID in `shell.json`, preserving the other settings. Island is not required; if its service was active, the installer stops it and records that for restoration. It does not uninstall Island or edit packaged Omarchy files. Existing Corner settings, accounts, keyring entries and caches stay outside the release copies.

For an update, obtain the new source in the checkout and run `./scripts/activate` again. It validates before switching and keeps the preceding release. If an update fails, the installer restores the prior link and bar selection. A transient watchdog also recovers after an interrupted installer; after a whole-machine interruption, the next lifecycle command recovers an unfinished transaction. Omarchy's built-in bar remains the shell's fallback if a replacement fails to load. These protections cannot guarantee recovery from storage failure or a broken Omarchy shell. For the older checkout-linked development installation, run activation before changing the checkout: it imports the old bar backup and captures the checkout's current files as a previous release. It cannot reconstruct a different version that was already overwritten in that checkout.

To return to the previous Corner release while keeping Corner selected:

```sh
./scripts/rollback --update
```

To restore the bar selected before Corner, offline if necessary:

```sh
./scripts/rollback
```

Rollback restores the saved `bar.id` only if Corner is still selected, removes its managed link, and restarts Island only if it was previously active or the legacy Island rollback record was imported. Other shell configuration is not overwritten. A reconstructed legacy record is not a verified original backup: check its provenance and limitations before relying on it. If the shell is not running, the restored configuration applies on its next start. Rollback retains release copies and user data. Removal waits for the running shell to unload Corner before deleting managed releases; if it cannot verify that, it preserves them for a retry. To restore the previous bar and remove Corner's managed release copies while keeping preferences, accounts, credentials and caches:

```sh
./scripts/remove
```

For complete removal of Corner-owned settings, calendar data, caches and credential-store entries, use `./scripts/remove --purge-data` and type `DELETE` at the prompt. The command also deletes the legacy `shell-before-corner.json` backup in this checkout if present. It requires `secret-tool` and a working credential store; if credential deletion cannot be confirmed, it leaves user data in place for a retry. It never deletes the checkout or other applications' keyring entries.

The lifecycle tests require bubblewrap and use simulated shell and service interfaces in a temporary checkout with the host filesystem read-only, the real home and user runtime hidden, and networking isolated. They fail rather than run without the sandbox. A fresh installation, runtime activation, update, rollback and removal still need verification on a clean compatible Omarchy system before release.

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
bash -n scripts/activate scripts/manage scripts/rollback scripts/remove
python3 -m unittest discover -s tests -p 'test_install.py' -v
omarchy-shell corner.bar status
hyprctl monitors -j
```

The automated calendar tests use temporary XDG directories and disposable local events; the separate user acceptance tests covered the Google subscription and browser workflow. See [HANDOFF.md](HANDOFF.md) for the current state and limitations, and [THIRD_PARTY.md](THIRD_PARTY.md) for source and license attribution.
