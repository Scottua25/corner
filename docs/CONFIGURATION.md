# Configuration

Open the dashboard and select the gear in its footer to change Corner's settings. Most changes apply immediately and are saved outside the plugin checkout. Resetting preferences does not remove calendar accounts, credentials or cached data.

## Appearance and controls

- **Appearance:** select any of the four corners, a 12- or 24-hour clock, idle clock size, quick-controls scale, and a date preset or custom Qt date format. Quick controls can be scaled from 25% to 200%; idle clock size is adjustable from 8 to 32 pixels. A preview shows the current format.
- **Workspaces:** choose horizontal or vertical indicators. The vertical sidebar can be placed on the left, right or automatically nearest the screen edge. Fixed mode shows one to ten workspaces; dynamic mode shows up to ten existing workspaces, including the active one. Hover a workspace button to preview its applications in the tray row.
- **Controls:** show, hide and reorder dashboard controls. Weather, calendar and media cards have separate visibility switches. Caffeine, Do Not Disturb, mute, external-power and low-battery indicators can be controlled individually.
- **Behavior:** configure hover expansion, hover-exit delay, surface animation and its duration, and confirmation for logout, restart and shutdown. Animations also respect the system setting.

Corner targets one monitor. Center positions, weather provider selection and configurable panel-dismissal behavior are not currently available.

## Weather

In **Weather**, enable or disable updates independently of the dashboard card. Choose a location or leave it blank for automatic location detection, select system, metric or imperial units, and set the refresh interval from 5 to 1,440 minutes. The default is 30 minutes. The weather panel shares this location setting.

Weather requires `curl` and an internet connection. It uses wttr.in and Open-Meteo; automatic location detection also contacts geo.omarchy.org. The weather card's refresh control requests an update without opening the panel. Cached results remain available after a failed request and stale information is identified. Disabling updates stops weather requests and retains the cache.

## Calendar

Calendar synchronization is optional and disabled by default. In **Calendar**, enable synchronization, set the interval (5–1,440 minutes; default 15), choose the first day of the week and control upcoming-event display and calendar visibility. Hiding a calendar affects presentation, not whether it is synchronized. Use the calendar panel's refresh control to request a sync. Cached events remain available when a feed cannot be reached.

In **Accounts**, add local calendars or read-only iCalendar subscriptions. For Google Calendar, obtain the secret iCal address from Google Calendar settings: select the calendar, then open **Integrate calendar**. Add it as an iCal feed in Corner and choose its name, color and visibility. Multiple feeds can be used together. Google controls when feed changes appear, so a successful Corner refresh does not guarantee that a recent edit has reached the feed.

Google event management uses the existing authenticated browser or Google Calendar web app. **Open Calendar** opens that destination; the new-event form opens a prefilled draft for you to review and save in Google Calendar. A browser draft is not treated as synchronized until it appears in a later feed. Account settings also support a custom HTTPS web destination. Google OAuth registration is not required.

CalDAV and iCloud account support is experimental. Native event editing for local and CalDAV calendars is not part of the current interface. Recurrence rules using `RANGE=THISANDFUTURE` or sub-daily frequencies are unsupported; a failed refresh preserves the previous cache.

Calendar operations use Python 3's standard library. Private feed URLs and remote credentials require `secret-tool` and an unlocked Secret Service. Corner stores them in the credential store, not the preferences file, and fails closed when it cannot access the store. Treat secret feed URLs and cached events as private data; do not include them in bug reports or commits.

## Media and power

The media card can be enabled separately in **Controls**. It follows MPRIS-compatible players, including paused sessions. Selecting a player only selects its controls. Pressing Play requests a pause from other playing sessions that advertise an explicit pause capability; if one does not confirm within 1.5 seconds, Corner does not start the selected player. Players offering only a toggle are skipped. Pause affects only the selected player. Available playback controls and seeking depend on the player; artwork supports local files and HTTPS.

Clicking artwork opens the selected player when it supports MPRIS Raise. Otherwise, Corner can activate an existing window when exactly one player and one window share its application ID. Artwork is not clickable if neither method is available or the match is ambiguous. Corner does not launch a new player instance; some background and terminal players therefore cannot be opened from the card.

The power panel uses UPower and PowerProfiles for state and reads detailed telemetry from sysfs while the panel is open. It displays only values exposed by the hardware. Battery power flow is not total system power consumption, and detailed readings currently use the first present system battery. A charge limit is shown only when available; a stopped charge is identified as threshold holding only when the hardware confirms it. The optional bolt by the clock is amber while charging and green when connected to external power without charging. An independently configurable low-battery warning blinks orange below 15%, alternates orange and red below 10%, and blinks red below 5%. Warnings remain steady when animations are disabled. The bolt is hidden when no battery is present.

## Files and privacy

The following locations use the XDG defaults when the corresponding environment variable is unset:

| Data | Location |
| --- | --- |
| Preferences | `${XDG_CONFIG_HOME:-~/.config}/omarchy-corner/settings.json` |
| Calendar account metadata | `${XDG_CONFIG_HOME:-~/.config}/omarchy-corner/calendars.json` |
| Calendar cache and local data | `${XDG_STATE_HOME:-~/.local/state}/omarchy-corner/calendar/` |
| Weather cache | `${XDG_CACHE_HOME:-~/.cache}/omarchy-corner/` |
| Private subscription URLs and credentials | System Secret Service credential store |

Calendar caches can contain personal event data. Removing the plugin through Omarchy does not remove these external files or credential-store entries. Protect backups and review files before sharing them.
