# Troubleshooting

## Installation, updates and removal

Corner requires a compatible Omarchy 4.5+ desktop (verified on Omarchy 4.6) and its native shell. Verify that Omarchy recognizes the plugin and validate its manifest:

```sh
omarchy plugin list
omarchy plugin validate ~/.config/omarchy/plugins/corner.bar
```

If an update fails, check connectivity and repository access. The native updater requires a Git-managed checkout and a fast-forwardable revision. Check `git -C ~/.config/omarchy/plugins/corner.bar status`; preserve any local changes before resolving them. A manifest validation failure causes Omarchy's updater to revert that update. Recovery from interruptions and rollback to an older version are not guaranteed.

To return to the built-in bar, run `omarchy plugin enable omarchy.bar` before `omarchy plugin remove corner.bar`. Substitute the ID of another installed bar if you prefer it. Native removal does not remember an arbitrary previous bar and does not delete Corner's settings, calendar data or credentials. The complete install, update and removal lifecycle still needs verification on a clean stock Omarchy system.

## Optional dependencies

If weather cannot refresh, check that `curl` (>= 8.4.0) is installed and network access is available. Media and MPD artwork thumbnailing uses Python 3, `curl` (>= 8.4.0) for remote HTTPS MPRIS artwork, and ImageMagick (`magick`) or `ffmpeg` to decode and resize artwork in an isolated subprocess; if neither decoder is available or artwork exceeds safety bounds, Corner falls back to the placeholder music icon. Native Music panel features require Python 3 and an optional local MPD server (`0.23+`; `0.24+` for native in-place playlist replacement). Calendar operations require Python 3; private subscriptions and remote credentials also require `secret-tool` and an unlocked Secret Service. A default browser or an Omarchy Google Calendar web app is needed for browser-based event management. The optional Agents control requires Python 3 and Omarchy's native `omarchy-agent-usage-update` / `omarchy-agent-*` utilities; disabling Agents in **Settings → Controls** stops its periodic refresh and multi-account threshold alerts or automatic switching while Corner is the active bar. Device controls also depend on the relevant Omarchy utilities and services, such as NetworkManager, BlueZ, PipeWire, UPower and power-profiles-daemon.

### Antigravity (AGY) usage percentages differ from `agy /usage`

Corner delegates Agents quota collection to Omarchy's native `omarchy-agent-usage-agy` collector and displays the remaining allowance derived from `${XDG_STATE_HOME:-~/.local/state}/omarchy/agents/usage/agy.json`. On affected Omarchy 4.5 builds where the collector's `retrieveUserQuotaSummary` response omitted the Gemini quota group, `omarchy-agent-usage-agy` fell back to the first returned group (such as 100%-remaining third-party Claude/GPT buckets) instead of Gemini usage. This was resolved upstream in Omarchy 4.6; Corner does not bypass or duplicate native collection.

## Preferences are not saved

Corner reports invalid entries inline and restores the previous valid value. If a save fails, use **Retry save** or **Reload saved** after resolving the filesystem or permissions issue. If settings are malformed, **Recover settings…** offers to back up the invalid file before restoring the last valid preferences. Resetting preferences in **About** leaves accounts, credentials and caches intact. See [Configuration](CONFIGURATION.md#files-and-privacy) for file locations.

## Calendar updates or events are missing

Confirm that synchronization is enabled in **Calendar**, the source is enabled for display, and the account is configured in **Accounts**. Check network access and unlock the credential store, then use the calendar refresh control. The previous cache remains available after a failed retrieval. A successful feed retrieval only confirms that Corner fetched the provider's current feed; Google may take longer to publish recent edits. Browser-created events must be saved in Google Calendar before they can appear in a subsequent feed.

Some recurrence rules, including `RANGE=THISANDFUTURE` and sub-daily frequencies, are unsupported. If a feed contains an unsupported rule, Corner preserves the prior cache instead of replacing it with incomplete results. CalDAV and iCloud support is experimental. CalDAV accounts pin their trusted origin in Secret Service to prevent cross-origin credential forwarding; reauthenticating a legacy CalDAV account persists that currently stored origin across the account's calendars going forward, but does not establish the historical provenance of previously stored URLs (remove and re-add the account if you do not trust an existing URL).

### Obsolete recurring Google events

Google's iCalendar feed can retain an open-ended series that is no longer visible in its web interface. Corner displays the events supplied by the feed. To remove a series you own:

1. Search Google Calendar for the event and find a historical occurrence.
2. Delete that occurrence and choose **This and following events**. This also deletes the selected historical occurrence.
3. Refresh Corner's feed. Google controls when the feed reflects the change.

A [Google Calendar community discussion](https://www.reddit.com/r/GoogleCalendar/comments/1shrcrc/zombie_repeating_calendar_events_showing_up_in/) describes a similar issue.

## Media playback

Enable the media card in **Controls** and confirm that the application exposes an MPRIS session. Controls and seeking are available only when the selected player advertises support. Local-file and HTTPS artwork are supported (with up to 3 HTTPS-only redirects and a 7-day thumbnail cache freshness window); other schemes show a placeholder. Player selector icons from MPRIS metadata without a matching installed desktop entry are restricted to theme icon names.

Selecting a player does not change playback. When Play is pressed in Corner, other playing sessions with explicit pause support are asked to pause first. If a player does not confirm within 1.5 seconds, Corner reports an error and does not start the selected session; pause that player separately and try again. Toggle-only players are skipped. Pressing Pause affects only the selected player.

If artwork does not respond to clicks on a non-MPD MPRIS player, the selected player may not support MPRIS Raise or have a uniquely identifiable open window. Open it using its usual interface. Corner does not start a new MPRIS player instance, and some background or terminal players cannot be activated from the card.

## Music (MPD)

### MPD shows as unavailable or will not connect

Verify that **Native MPD integration** is set to **Automatic** in **Settings → Music** and that your local MPD daemon is running and listening on a local Unix socket (`$XDG_RUNTIME_DIR/mpd/socket` or `/run/mpd/socket`) or loopback TCP (`127.0.0.1:6600` or `[::1]:6600`). Corner does not install, configure, start, or stop MPD.

If `MPD_HOST` is set in your session environment, verify that it resolves strictly to a local Unix socket path or loopback IP (`127.0.0.1`, `::1`, or `localhost` resolving to loopback). Remote MPD hosts are intentionally rejected in `v1.3.0`. Local `password@host` syntax in `MPD_HOST` is supported and never logged or saved to `settings.json`. If your MPD password restricts permissions, Corner hides or disables commands omitted from MPD's `commands` list.

### Queue behavior, stored playlists, and changes from other MPD clients

MPD maintains a single shared **active playback queue** per server, distinct from your **MPD library** (indexed catalog) and **stored playlists** (saved track lists). Changes made in Corner, `rmpc`, `mpc`, `ncmpcpp`, or `mpd-mpris` are reflected live across all connected clients:

- **Play Now**, **Play Next**, and **Append to Queue** add tracks to the active queue without silently clearing existing tracks. To empty the active queue, use **Clear** in the **Queue** tab (inline confirmation required).
- Editing a stored playlist modifies only the saved playlist file in MPD; it does not alter the active playback queue until you load that playlist into the queue.
- If another MPD client modifies the queue or a stored playlist while you reorder or delete an item, Corner detects the mismatch during its pre-flight check, aborts the position-dependent edit conservatively, refreshes from MPD, and displays an inline notice instead of corrupting track order.
- Selections exceeding `500` tracks are rejected rather than truncated. Non-windowed MPD commands (`list` and `lsinfo`) cap results at `2,000` items with an explicit banner. Stored playlists exceeding bounded verification limits disable positional reordering/removal safely.

### Shuffle Play Next order, Single/Consume badges, and playlist conflicts

Corner never silently alters MPD's `random`, `repeat`, `single`, or `consume` modes. If `single` or `consume` was enabled in another client, Corner displays passive `Single` / `Consume` badges in Now Playing and follows MPD's native advancement rules. Under `random=1`, Play Next boosts newly inserted tracks with `prioid` without lowering existing track priorities; strict ordering cannot be guaranteed if existing unplayed tracks already sit at priority `255` or beyond the bounded priority scan window, and MPD resets each boosted track's priority once playback of that track starts.

When saving the queue over an existing stored playlist name, Corner offers inline replacement confirmation only on MPD `0.24+` (using native `save <name> replace`). On older MPD versions (`< 0.24`), or when renaming onto an existing playlist name, Corner never deletes the existing playlist—choose a unique name instead.

### Duplicate MPD icon in the media card (`mpd-mpris`)

When both native MPD and `mpd-mpris` are active, Corner suppresses the duplicate `mpd-mpris` entry only after positive correlation confirms both represent the same local MPD daemon. If correlation is ambiguous (for example, multiple MPD bridges or instances, restricted process visibility, or disconnected native MPD), Corner preserves both icons rather than risking hiding a separate player. A brief (~15 ms) duplicate icon flash can occasionally appear while transitioning between the Dashboard and the expanded Music panel as the visibility-scoped watcher re-establishes correlation. To use `mpd-mpris` exclusively, set **Native MPD integration** to **Off** in **Settings → Music**.

### MPD volume slider is hidden or audio outputs are empty

Corner displays the **MPD playback volume** slider in **Settings → Music** whenever MPD reports a valid volume (`volume >= 0`) and exposes the `setvol` command capability—regardless of whether MPD implements that mixer in software or via a hardware mixer (`mixer_type "hardware"`). Corner hides the slider rather than showing a non-functional control only when MPD reports no available volume (for example, `mixer_type "none"`, an external/bit-perfect output with no MPD-controllable mixer, or all outputs disabled) or when `setvol` is omitted due to MPD command permissions. System desktop volume and default output remain in Corner's **Audio** panel.

### Album artwork is missing or shows the placeholder icon

Corner retrieves MPD album artwork strictly over the local MPD protocol (`readpicture` for embedded art, falling back to `albumart` for directory cover files) and decodes validated `128×128` PNG thumbnails in an isolated subprocess into `${XDG_CACHE_HOME:-~/.cache}/omarchy-corner/mpd-art/` (capped at `128` thumbnails / `16 MiB`, independent of the MPRIS `media-art` cache). If artwork does not appear:

- Confirm `magick` (ImageMagick) or `ffmpeg` is installed.
- Confirm cover images are valid PNG, JPEG, WebP, or GIF within `2 MiB` and `4096×4096` (`16 MP`); unsupported formats (such as SVG) and oversized images are rejected safely.
- Individual transfers enforce a `5 s` deadline so slow or sleeping storage (such as cold NAS mounts) never stalls the shell; timed-out items are not permanently negatively cached and can be retried once storage is awake. Missing or invalid artwork is negatively cached for the current session until MPD emits a `database` update event or Corner reconnects.

### External MPD frontend fails to launch

External frontends configured in **Settings → Music** are executed directly without a shell. Enter a plain executable name on `$PATH`, an absolute executable path, or a `.desktop` application ID—do not include shell syntax, spaces, or extra arguments. Terminal clients (`rmpc`, `ncmpcpp`, `ncmpc`, `vimpc`) require `xdg-terminal-exec` (or an available terminal launcher), and `.desktop` entries require `gtk-launch` or `gio`.

## Battery and device controls

Missing battery fields generally mean that the hardware does not expose them through sysfs. Detailed readings use the first present system battery. A charge threshold is not inferred from percentage or charging speed, and battery flow is not total system consumption. The external-power and low-battery indicators require a battery and have separate switches in **Controls**. Low-battery warnings appear below 15% while running on battery; they remain steady when animations are disabled.

For unavailable Wi-Fi, Bluetooth, audio or brightness controls, check the corresponding device, service and Omarchy utilities. Bluetooth discovery must be requested in its panel; leaving the panel stops a scan started by Corner.

## Display and compatibility

Corner targets a single monitor and supports the four screen corners on Omarchy 4.5 and 4.6. Center positions and multi-monitor operation are not supported release targets. For theme or display issues, verify the Omarchy and Hyprland session is running and test with animations enabled and disabled. If reporting a problem, describe the steps and relevant service errors; remove private calendar URLs, credentials and event details from any logs first.

### Scrolling workspace moves when interacting with Corner

Hyprland's scrolling layout can move to an underlying window when a layer surface such as Corner is clicked. This has been reported on Hyprland 0.56.2 and later versions. The [upstream discussion](https://github.com/hyprwm/Hyprland/discussions/13558) describes the behavior, and a [proposed fix](https://github.com/hyprwm/Hyprland/pull/17124) is awaiting review. Check the status of that fix and your installed Hyprland version when troubleshooting; no compositor configuration change is required by Corner. Pointer focus can also change as a normal consequence of your focus-follows-mouse settings.
