# Configuration

Open the dashboard and select the gear in its footer to change Corner's settings. Most changes apply immediately and are saved outside the plugin checkout. Resetting preferences does not remove calendar accounts, credentials or cached data.

## Appearance and controls

- **Appearance:** select any of the four corners, a 12- or 24-hour clock, idle clock size, quick-controls scale, and a date preset or custom Qt date format. Quick controls can be scaled from 25% to 200%; idle clock size is adjustable from 8 to 32 pixels. A preview shows the current format.
- **Workspaces:** choose horizontal or vertical indicators. The vertical sidebar can be placed on the left, right or automatically nearest the screen edge. Fixed mode shows one to ten workspaces; dynamic mode shows up to ten existing workspaces, including the active one. Hover a workspace button to preview its applications in the tray row.
- **Controls:** show, hide and reorder dashboard controls (including optional Omarchy Agents, hidden by default). The Wi-Fi control pill displays the connected network SSID (or `"Not connected"` when disconnected) using reactive NetworkManager state. Weather, calendar and media cards have separate visibility switches. Caffeine, Do Not Disturb, mute, external-power and low-battery warning indicators can be controlled individually.
- **Behavior:** configure hover expansion, hover-exit delay, surface animation and its duration, and confirmation for logout, restart and shutdown. Animations also respect the system setting.

Corner targets one monitor. Center positions, weather provider selection and configurable panel-dismissal behavior are not currently available.

## Weather

In **Weather**, enable or disable updates independently of the dashboard card. Choose a location or leave it blank for automatic location detection, select system, metric or imperial units, and set the refresh interval from 5 to 1,440 minutes. The default is 30 minutes. The weather panel shares this location setting.

Weather requires `curl` and an internet connection. It uses wttr.in and Open-Meteo; automatic location detection also contacts geo.omarchy.org. The weather card's refresh control requests an update without opening the panel. Cached results remain available after a failed request and stale information is identified. Disabling updates stops weather requests and retains the cache.

## Calendar

Calendar synchronization is optional and disabled by default. In **Calendar**, enable synchronization, set the interval (5–1,440 minutes; default 15), choose the first day of the week and control upcoming-event display and calendar visibility. Hiding a calendar affects presentation, not whether it is synchronized. Use the calendar panel's refresh control to request a sync. Cached events remain available when a feed cannot be reached.

In **Accounts**, add local calendars or read-only iCalendar subscriptions. For Google Calendar, obtain the secret iCal address from Google Calendar settings: select the calendar, then open **Integrate calendar**. Add it as an iCal feed in Corner and choose its name, color and visibility. Multiple feeds can be used together. Google controls when feed changes appear, so a successful Corner refresh does not guarantee that a recent edit has reached the feed.

Google event management uses the existing authenticated browser or Google Calendar web app. **Open Calendar** opens that destination; the new-event form opens a prefilled draft for you to review and save in Google Calendar. A browser draft is not treated as synchronized until it appears in a later feed. Account settings also support a custom HTTPS web destination. Google OAuth registration is not required.

CalDAV and iCloud account support is experimental. Native event editing for local and CalDAV calendars is not part of the current interface. Recurrence rules using `RANGE=THISANDFUTURE` or sub-daily frequencies are unsupported; a failed refresh preserves the previous cache. CalDAV accounts pin their trusted origin in Secret Service; reauthenticating a legacy account persists the currently stored origin for future checks, which does not establish the historical provenance of previously stored collection URLs.

Calendar operations use Python 3's standard library. Private feed URLs and remote credentials require `secret-tool` and an unlocked Secret Service. Corner stores them in the credential store, not the preferences file, and fails closed when it cannot access the store. Treat secret feed URLs and cached events as private data; do not include them in bug reports or commits.

## Agents

Omarchy Agents integration is optional and hidden by default. Enable **Agents** in **Settings → Controls** or **Settings → Agents** to show it in the dashboard control grid and reorder it alongside Wi-Fi, Bluetooth, Caffeine, Do Not Disturb, Battery and Audio. Both the icon and control body open the embedded Agents panel.

In **Settings → Agents**, you can choose which subscription and usage window the dashboard Agents pill displays:

- **Displayed provider:** Automatic (most depleted allowance across detected subscriptions) or a specific detected provider.
- **Displayed usage window:** Most depleted, 5-hour/session, Weekly, Both (5h & Weekly), or another usage window exposed by the selected provider (such as Monthly, Spend limit or Prepaid balance).

Both the dashboard pill subtitle and the embedded Agents panel display **remaining allowance**: the dashboard pill places the provider name on the left and compact usage on the right (`5h/45%`, `W/78%`, or `5h/45% - W/78%`), and the embedded panel shows `45% 5hr / 78% Weekly` inline on each provider row with reset countdowns and detailed quota metadata in hover tooltips. When quota data for a selected provider or window is unavailable, Corner reports it as unavailable instead of fabricating a percentage or substituting another window.

Corner reuses Omarchy's native `omarchy-agent-*` collectors, commands, localization and installed provider SVG marks, and inherits any `omarchy.agents` settings (such as `refreshIntervalSec`, per-provider toggles and optional cross-device sync) configured in Omarchy's `shell.json`. On Omarchy 4.6, multi-account providers use native notification thresholds (`50–100%`) and manual account switching; on Omarchy 4.5, Corner preserves autoswitch compatibility when supported by the installed utilities. Usage alarm thresholds match the stock Agents panel (≤ 10% remaining on an active rate-limit window or funded prepaid balance) and highlight the Agents control pill across all monitored providers and usage windows, independently of the selected pill subtitle.

When Agents is disabled (or when Omarchy's Agents utilities are unavailable), Corner does not run periodic usage collection or file/sync scans. Because Corner replaces Omarchy's built-in bar as the sole runtime owner of the Agents widget, disabling Agents in Corner also suspends its periodic usage refresh and associated multi-account threshold alerts or automatic switching until re-enabled. Active user-initiated account sign-in flows continue if Corner loses focus to the browser until completed or cancelled.

## Media and power

The media card can be enabled separately in **Controls**. It follows MPRIS-compatible players, including paused sessions, and integrates directly with a local **Music Player Daemon (MPD)** server when enabled. Selecting a player only selects its controls. Pressing Play requests a pause from other playing sessions that advertise an explicit pause capability (and pauses native MPD when starting an MPRIS player, or vice versa); if a session does not confirm within 1.5 seconds, Corner does not start the selected player. Players offering only a toggle are skipped. Pause affects only the selected player. Available playback controls and seeking depend on the player; MPRIS artwork supports local files and HTTPS.

Clicking artwork on a non-MPD MPRIS player opens it when it supports MPRIS Raise. Otherwise, Corner can activate an existing window when exactly one player and one window share its application ID. Artwork is not clickable if neither method is available or the match is ambiguous. Corner does not launch a new MPRIS player instance; some background and terminal players therefore cannot be opened from the card unless configured as an external MPD frontend (see **Music (MPD)** below).

## Music (MPD)

Corner includes native local **MPD** (`0.23+`, with `0.24+` recommended for native in-place playlist replacement) integration directly inside the dashboard media card and an embedded **Music** panel—without requiring `rmpc`, `mpc`, `mpd-mpris`, or any persistent background daemon.

- **Local-only discovery:** When **Native MPD integration** is set to **Automatic** (default), Corner checks local endpoints in order: `MPD_HOST`/`MPD_PORT` (only when pointing to a local filesystem Unix socket or loopback address `127.0.0.1`, `::1`, or `localhost`), `$XDG_RUNTIME_DIR/mpd/socket`, `/run/mpd/socket`, `127.0.0.1:6600`, and `[::1]:6600`. Remote MPD servers are rejected in `v1.3.0`. Corner never installs, configures, starts, restarts, or stops the MPD service and never traverses or modifies audio files on disk.
- **Visibility-scoped connection:** Corner connects to MPD only while the dashboard media card, Music panel, or Music settings tab is open. After closing Corner (following a 2-second grace period), Corner disconnects and exits its MPD helper cleanly, leaving zero MPD helper processes and zero open MPD sockets while idle.
- **`mpd-mpris` coexistence:** If you also run `mpd-mpris` against the same local MPD server, Corner suppresses the duplicate bridge entry in the media card only when native MPD is enabled, connected, and positive correlation confirms both refer to the same daemon. When correlation is ambiguous or native MPD is disabled or disconnected, Corner keeps both entries accessible rather than hiding a potentially separate player.

### Library, stored playlists, and the shared active playback queue

MPD separates your music catalog, saved playlists, and active playback sequence into three distinct concepts exposed across the six tabs of Corner's Music panel (**Queue**, **Artists**, **Albums**, **Folders**, **Genres**, and **Playlists**):

- **MPD Library (*Artists*, *Albums*, *Folders*, *Genres*, and *Global Search*):** MPD's indexed catalog of your music collection. Artists are grouped by `AlbumArtist` with fallback to `Artist`; Albums can be viewed as a compact thumbnail list or a 3-column artwork grid using the list/grid icon toggle; Folders browse MPD's indexed directory tree (`lsinfo`). Global Search queries MPD server-side across artists, albums, and tracks.
- **Stored Playlists (*Playlists* tab):** Named track lists saved and managed by MPD (`playlist_directory`). You can create, inspect, rename, delete, reorder, and add tracks or albums to stored playlists, or save the current queue as a stored playlist. Editing a stored playlist does not change what is currently queued for playback until you explicitly load it into the queue.
- **Active Playback Queue (*Queue* tab):** MPD's single shared playback sequence. Because MPD maintains one active queue per server, playback state, queue order, shuffle/repeat options, and queue edits are synchronized live across Corner and any other connected MPD client (`rmpc`, `mpc`, `ncmpcpp`, `mpd-mpris`, etc.).

All queue actions operate on the active playback queue **without silently clearing or replacing existing tracks**:

- **Play Now:** Inserts the selected track, album, artist, folder, genre, or stored playlist immediately after the currently playing track (or at the start of the queue when stopped) and starts playing it immediately. Existing tracks remain in the queue and continue sequentially afterward during normal playback. Clicking a track already in the **Queue** tab plays it in place without duplicating it.
- **Play Next:** Inserts the selection immediately after the current track without interrupting playback. Corner preserves MPD's active `random` (shuffle), `repeat`, `single`, and `consume` modes (showing passive `Single`/`Consume` badges when enabled externally). When shuffle is active, Play Next uses MPD's native track priority (`prioid`) so newly queued Play Next tracks play ahead of lower-priority queued tracks (bounded by MPD's `255` priority ceiling; MPD resets a boosted track's priority once playback of that track begins).
- **Append to Queue:** Appends the selection to the end of the active queue without affecting current playback.

Multi-track actions enforce a `500`-track batch limit and reject larger selections cleanly instead of silently truncating them. Reordering and removing queue items (via drag-and-drop or `Shift+Up`/`Shift+Down` and `Delete`) use stable MPD song IDs with stale-queue checks, and destructive actions (**Clear Queue**, **Delete Playlist**, and replacing an existing playlist on MPD `0.24+`) always require inline confirmation.

### Music settings

Open **Settings → Music** to configure MPD integration:

- **Integration:** Toggle **Native MPD integration** (**Automatic** / **Off**), choose **Media card activation** when clicking the native MPD card body or artwork (**Music panel** / **External frontend** / **None**), and optionally configure an **External MPD frontend** from detected presets (such as `rmpc`, `ncmpcpp`, or installed GUI MPD `.desktop` apps) or a validated executable path / `.desktop` identifier (launched directly without shell interpretation). When an external frontend is configured, the Music panel header also displays an **Open Ext ↗** button.
- **Library:** Choose the **Default album layout** (**List** or **Grid**), enable or disable **Remember browsing position** during the current shell session (enabled by default; large item lists are released immediately when closing the panel while compact tab, breadcrumb, and scroll positions are retained), and trigger **Update MPD library** (`update`), which reports MPD's active `updating_db` job without duplicating requests or fabricating progress percentages.
- **Audio:** Adjust **MPD playback volume** whenever MPD reports a valid volume (`volume >= 0`) and advertises `setvol` in its `commands` capability list—regardless of whether MPD implements that mixer in software or via a hardware mixer (`mixer_type "hardware"`). Enable or disable individual **MPD audio outputs** configured in `mpd.conf` (such as PipeWire, Pulse, ALSA/DAC, or HTTP outputs). Corner hides the volume slider when MPD reports no controllable volume (such as `mixer_type "none"`, an external/bit-perfect DAC mixer outside MPD control, or when all outputs are disabled) or when `setvol` is omitted by MPD command permissions. MPD outputs and mixer settings are separate from the system desktop output in Corner's **Audio** panel; per-application PipeWire stream routing is not included in `v1.3.0`.

## Power

The power panel uses UPower and PowerProfiles for state and reads detailed telemetry from sysfs while the panel is open. It displays only values exposed by the hardware. Battery power flow is not total system power consumption, and detailed readings currently use the first present system battery. A charge limit is shown only when available; a stopped charge is identified as threshold holding only when the hardware confirms it. In the idle pill, a miniature circular battery indicator aligns beside the clock (matching the caffeine and Do Not Disturb indicators) and opens the Power panel on click. It is hidden when no battery is present or while discharging at 15% or above; it appears while discharging below 15% (controlled by **Low-battery warnings**) and whenever connected to AC power (controlled by **External power indicator**). Its ring and center content share a level-based color regardless of charging state: red below 15%, amber from 15% to below 76%, and green at 76% and above. The center alternates every two seconds between the numeric percentage and a battery (on battery) or plug (on AC) symbol. While actively charging, the ring periodically sweeps clockwise from the actual charge level toward full and returns; below 5% on battery, the red ring and center flash together. When animations are disabled, it displays a steady numeric percentage and actual charge-level ring; idle animations also pause whenever the indicator is hidden.

## Files and privacy

The following locations use the XDG defaults when the corresponding environment variable is unset:

| Data | Location |
| --- | --- |
| Preferences | `${XDG_CONFIG_HOME:-~/.config}/omarchy-corner/settings.json` |
| Calendar account metadata | `${XDG_CONFIG_HOME:-~/.config}/omarchy-corner/calendars.json` |
| Calendar cache and local data | `${XDG_STATE_HOME:-~/.local/state}/omarchy-corner/calendar/` |
| Weather cache | `${XDG_CACHE_HOME:-~/.cache}/omarchy-corner/` |
| MPRIS media artwork thumbnail cache | `${XDG_CACHE_HOME:-~/.cache}/omarchy-corner/media-art/` |
| MPD album artwork thumbnail cache | `${XDG_CACHE_HOME:-~/.cache}/omarchy-corner/mpd-art/` |
| Omarchy Agents state (managed by Omarchy) | `${XDG_STATE_HOME:-~/.local/state}/omarchy/agents/` |
| Private subscription URLs and credentials | System Secret Service credential store |

Calendar caches can contain personal event data. If your local MPD server uses a password in `MPD_HOST`, Corner never logs it or writes it to `settings.json`. Removing the plugin through Omarchy does not remove these external files or credential-store entries. Protect backups and review files before sharing them.
