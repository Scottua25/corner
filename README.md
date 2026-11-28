# Corner

Corner (`corner.bar`) is an experimental native Omarchy 4.5 replacement-bar plugin. It runs in the existing Omarchy Quickshell process and uses a persistent, screen-sized layer surface with an input region confined to the visible corner when idle. It reserves no screen space. This is a development prototype, not a finished release.

The surface can be anchored at any of the four screen corners, which the user has live-tested. Center positions are intentionally outside the project scope. The initial release targets a single monitor; multi-monitor support is deferred until it can be tested with suitable hardware. The surface shows a clock and active status indicators, expands inward on hover, and opens a dashboard on click. The dashboard includes workspaces, a launcher, controls, sliders, system tray, weather and calendar cards. Network, Bluetooth, power, audio, weather and calendar views are adapted into the surface. Existing Omarchy notification and OSD plugins remain in use.

Bluetooth discovery starts only when requested in its management view. Use **Scan for devices** or press `S` to start or stop it; leaving the view stops a scan started by Corner.

The calendar view displays cached events from local calendars, read-only iCalendar subscriptions and experimental CalDAV sources. Google Calendar uses a private iCalendar subscription for display; no Google Cloud project or OAuth registration is required. The calendar panel can open an existing Google Calendar web app or the default browser, and its New event form opens a prefilled Google Calendar draft for the user to review and save. Native editing for local and CalDAV calendars remains future work. Two private Google feeds have been exercised in the running installation; other remote providers remain unverified.

The hybrid Google iCalendar and browser integration is feature-complete for the initial release. User acceptance covered multiple subscriptions, combined agenda and scrolling, recurrence, visibility and markers, navigation, browser event drafts, feed updates after event changes, offline recovery, and persistence across reboot. Google controls feed update timing; browser drafts must still be saved by the user.

The agenda scrolls independently of the month grid and uses separate time and title columns. Feed reconciliation handles deletions and supported recurrence exceptions while preserving the cache on failed retrieval. `RANGE=THISANDFUTURE` and sub-daily recurrence rules are unsupported and fail safely instead of replacing the cache with partial results. See [HANDOFF.md](HANDOFF.md) for remaining visual tests.

## Requirements

- Omarchy 4.5 with its shell and supported Quickshell services; Hyprland and a Wayland session.
- Existing Omarchy utilities and installed desktop services used by the adapted panels, including NetworkManager, PipeWire, UPower and BlueZ as applicable.
- Python 3 for optional calendar synchronization and tests; `secret-tool` and a working Secret Service will be required for credentials. Weather uses `curl` and network services. The shell uses `hyprctl` and `jq` to read the border.

Weather uses the Island/Omarchy wttr.in, Open-Meteo and, for automatic location, geo.omarchy.org flows. Corner's weather location is shared by its settings and weather panel; a blank location selects automatic detection. An older location stored only in Omarchy's separate weather settings must be entered in Corner to keep using it. Weather updates can be disabled in Weather settings independently of card visibility; disabling stops weather requests while retaining cached data and preferences. The refresh interval is local; the last response is cached under `${XDG_CACHE_HOME:-~/.cache}/omarchy-corner/`.

## Local activation and rollback

These scripts are designed for the existing Island installation used during development, not as a general installer. Inspect them before use. From the checkout:

```sh
./scripts/activate
```

Activation records the current shell configuration in the ignored `shell-before-corner.json`, links this checkout into the user plugin directory, temporarily stops `omarchy-island.service`, selects `corner.bar`, and requests a shell rescan. It does not uninstall Island. The backup is machine-specific: do not delete or commit it while relying on this rollback. Keep the checkout at the same path while its plugin symlink is active.

To restore the previous bar selection and start Island:

```sh
./scripts/rollback
```

Rollback restores only the previous `bar.id` from the backup, removes the link if it points to this checkout, rescans, and starts the Island service. It does not restore a complete snapshot of every desktop setting. This procedure was exercised during the prototype handover; verify the result in the running session.

User preferences are outside the repository at `${XDG_CONFIG_HOME:-~/.config}/omarchy-corner/settings.json`. The dashboard footer gear opens embedded settings for supported appearance, workspaces, controls, weather, calendar and behavior preferences. Changes are validated, saved atomically and applied live; reset preserves unrecognized fields. Four screen-corner positions are selectable. Weather provider selection and configurable panel dismissal remain unavailable. Vertical workspace sidebar position can be set to Automatic, Left or Right. Calendar visibility filters use stable calendar IDs; legacy name-based filters are retained for compatibility. Calendar sync is opt-in and can be enabled in Calendar settings; its interval is 5–1440 minutes (default 15). Chronica calendar sources are stored separately in `${XDG_CONFIG_HOME:-~/.config}/omarchy-corner/calendars.json`, and its cache in `${XDG_STATE_HOME:-~/.local/state}/omarchy-corner/calendar/`. To add a Google feed, open Accounts in Corner settings, choose iCal feed, and enter a name and the secret address from Google Calendar Settings → your calendar → Integrate calendar. Paste that address only into Corner, not chat or logs. A working Secret Service and `secret-tool` are required; private subscription URLs and remote credentials are stored in the credential store and operations fail closed when unavailable. Account settings offer Google, custom browser URL or no web destination per calendar. A successful feed retrieval does not guarantee recent Google changes have reached its feed; cached data remains available on retrieval failure. Saving a browser draft is completed in Google Calendar and is not reported by Corner as synchronized. Keep credentials and personal data out of Git.

Calendar account setup is in the separate Accounts category. Google iCal is supported; CalDAV and iCloud are experimental. Hiding a calendar changes its presentation, not whether it is fetched. Individual caffeine, DND and mute indicators can be enabled independently. A failed preferences write is shown as unsaved with retry and reload controls. Recovery from a malformed settings file first copies it to a timestamped backup alongside the settings file. Resetting preferences leaves calendar accounts, credentials and cached data intact.

The user has live-tested the settings refinements through `6205390` and reports that the settings and controls function as intended. The next development priorities are performance profiling, installation/update/rollback reliability, final regression testing and public-release preparation. Multi-monitor support remains deferred.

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
bash -n scripts/activate scripts/rollback
omarchy-shell corner.bar status
hyprctl monitors -j
```

The automated calendar tests use temporary XDG directories and disposable local events; the separate user acceptance tests covered the Google subscription and browser workflow. See [HANDOFF.md](HANDOFF.md) for the current state and limitations, and [THIRD_PARTY.md](THIRD_PARTY.md) for source and license attribution.
