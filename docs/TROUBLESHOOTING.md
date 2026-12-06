# Troubleshooting

## Installation, updates and removal

Corner requires a compatible Omarchy 4.5 desktop and its native shell. Verify that Omarchy recognizes the plugin and validate its manifest:

```sh
omarchy plugin list
omarchy plugin validate ~/.config/omarchy/plugins/corner.bar
```

If an update fails, check connectivity and repository access. The native updater requires a Git-managed checkout and a fast-forwardable revision. Check `git -C ~/.config/omarchy/plugins/corner.bar status`; preserve any local changes before resolving them. A manifest validation failure causes Omarchy's updater to revert that update. Recovery from interruptions and rollback to an older version are not guaranteed.

To return to the built-in bar, run `omarchy plugin enable omarchy.bar` before `omarchy plugin remove corner.bar`. Substitute the ID of another installed bar if you prefer it. Native removal does not remember an arbitrary previous bar and does not delete Corner's settings, calendar data or credentials. The complete install, update and removal lifecycle still needs verification on a clean stock Omarchy system.

## Optional dependencies

If weather cannot refresh, check that `curl` (>= 8.4.0) is installed and network access is available. Calendar operations require Python 3; private subscriptions and remote credentials also require `secret-tool` and an unlocked Secret Service. A default browser or an Omarchy Google Calendar web app is needed for browser-based event management. Device controls also depend on the relevant Omarchy utilities and services, such as NetworkManager, BlueZ, PipeWire, UPower and power-profiles-daemon.

## Preferences are not saved

Corner reports invalid entries inline and restores the previous valid value. If a save fails, use **Retry save** or **Reload saved** after resolving the filesystem or permissions issue. If settings are malformed, **Recover settings…** offers to back up the invalid file before restoring the last valid preferences. Resetting preferences in **About** leaves accounts, credentials and caches intact. See [Configuration](CONFIGURATION.md#files-and-privacy) for file locations.

## Calendar updates or events are missing

Confirm that synchronization is enabled in **Calendar**, the source is enabled for display, and the account is configured in **Accounts**. Check network access and unlock the credential store, then use the calendar refresh control. The previous cache remains available after a failed retrieval. A successful feed retrieval only confirms that Corner fetched the provider's current feed; Google may take longer to publish recent edits. Browser-created events must be saved in Google Calendar before they can appear in a subsequent feed.

Some recurrence rules, including `RANGE=THISANDFUTURE` and sub-daily frequencies, are unsupported. If a feed contains an unsupported rule, Corner preserves the prior cache instead of replacing it with incomplete results. CalDAV and iCloud support is experimental.

### Obsolete recurring Google events

Google's iCalendar feed can retain an open-ended series that is no longer visible in its web interface. Corner displays the events supplied by the feed. To remove a series you own:

1. Search Google Calendar for the event and find a historical occurrence.
2. Delete that occurrence and choose **This and following events**. This also deletes the selected historical occurrence.
3. Refresh Corner's feed. Google controls when the feed reflects the change.

A [Google Calendar community discussion](https://www.reddit.com/r/GoogleCalendar/comments/1shrcrc/zombie_repeating_calendar_events_showing_up_in/) describes a similar issue.

## Media playback

Enable the media card in **Controls** and confirm that the application exposes an MPRIS session. Controls and seeking are available only when the selected player advertises support. Local-file and HTTPS artwork are supported; other schemes show a placeholder.

Selecting a player does not change playback. When Play is pressed in Corner, other playing sessions with explicit pause support are asked to pause first. If a player does not confirm within 1.5 seconds, Corner reports an error and does not start the selected session; pause that player separately and try again. Toggle-only players are skipped. Pressing Pause affects only the selected player.

If artwork does not respond to clicks, the selected player may not support MPRIS Raise or have a uniquely identifiable open window. Open it using its usual interface. Corner does not start a new instance, and some background or terminal players cannot be activated from the card.

## Battery and device controls

Missing battery fields generally mean that the hardware does not expose them through sysfs. Detailed readings use the first present system battery. A charge threshold is not inferred from percentage or charging speed, and battery flow is not total system consumption. The external-power and low-battery indicators require a battery and have separate switches in **Controls**. Low-battery warnings appear below 15% while running on battery; they remain steady when animations are disabled.

For unavailable Wi-Fi, Bluetooth, audio or brightness controls, check the corresponding device, service and Omarchy utilities. Bluetooth discovery must be requested in its panel; leaving the panel stops a scan started by Corner.

## Display and compatibility

Corner targets a single monitor and supports the four screen corners. Center positions and multi-monitor operation are not supported release targets. For theme or display issues, verify the Omarchy and Hyprland session is running and test with animations enabled and disabled. If reporting a problem, describe the steps and relevant service errors; remove private calendar URLs, credentials and event details from any logs first.

### Scrolling workspace moves when interacting with Corner

Hyprland's scrolling layout can move to an underlying window when a layer surface such as Corner is clicked. This has been reported on Hyprland 0.56.2 and later versions. The [upstream discussion](https://github.com/hyprwm/Hyprland/discussions/13558) describes the behavior, and a [proposed fix](https://github.com/hyprwm/Hyprland/pull/17124) is awaiting review. Check the status of that fix and your installed Hyprland version when troubleshooting; no compositor configuration change is required by Corner. Pointer focus can also change as a normal consequence of your focus-follows-mouse settings.
