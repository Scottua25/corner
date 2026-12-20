# Corner

**Your screen. Not your status bar's.**

A compact, customizable replacement for the Omarchy bar that lives in the corner of your screen without reserving any desktop space.

I wanted to reclaim the vertical screen space on my laptop without giving up convenient access to the clock, workspaces and system controls. Corner is the result.

![Corner at rest on an Omarchy desktop](docs/assets/desktop.webp)

[Installation](#installation) · [Configuration](docs/CONFIGURATION.md) · [Screenshots](docs/SCREENSHOTS.md) · [Troubleshooting](docs/TROUBLESHOOTING.md)

## Small when you don't need it

Corner stays out of the way until you need something. Hover over the clock for quick controls, or click it to open the dashboard. Choose any of the four screen corners.

| Idle | Hover |
| :---: | :---: |
| ![Clock and active indicators](docs/assets/idle.webp) | ![Expanded quick controls](docs/assets/hover.webp) |

<p align="center">
  <img src="docs/assets/interaction.gif" width="680" alt="Screen recording of Corner expanding from its idle clock to quick controls and the dashboard">
</p>

## Everything within reach

<p align="center">
  <img src="docs/assets/dashboard.webp" width="440" alt="Corner dashboard with system controls, calendar, weather and multiple media players">
</p>

- **System controls:** Wi-Fi (with connected network SSID), Bluetooth, audio, brightness, caffeine, Do Not Disturb, power profiles, optional Omarchy Agents usage panel and system tray.
- **Workspaces:** Horizontal or vertical layouts, with fixed or dynamic workspace counts and application previews.
- **Weather and calendar:** Current conditions, forecasts, upcoming events and multiple calendar subscriptions.
- **Media and Music (MPD):** Artwork, playback controls, seeking, player switching across MPRIS sessions, and optional native local **MPD** (`0.23+`) integration with an embedded Music panel (Now Playing, Queue, Artists, Albums list/grid with lazy cover art, Folders, Genres, Stored Playlists, and Global Search), optional external frontend launching, and MPD output/mixer controls in Settings.
- **Battery:** Miniature circular external-power and progressive low-battery indicator beside the clock, plus battery health, capacity and detailed power telemetry.

Corner follows your Omarchy theme. See the [screenshot gallery](docs/SCREENSHOTS.md) for the individual management panels and settings.

## Installation

Corner is a native plugin for **Omarchy 4.5 and 4.6** (verified on Omarchy 4.6). Install it through Omarchy's plugin manager using this repository URL:

```text
https://github.com/Scottua25/corner.git
```

Or use the terminal:

```sh
omarchy plugin add https://github.com/Scottua25/corner.git
omarchy plugin enable corner.bar
```

### Updating

```sh
omarchy plugin update corner.bar
```

### Removing

To return to the built-in bar:

```sh
omarchy plugin enable omarchy.bar
omarchy plugin remove corner.bar
```

Your Corner preferences, calendar accounts, credentials and caches are retained if you decide to reinstall later. If you use another replacement bar, enable it instead of `omarchy.bar`. See [troubleshooting](docs/TROUBLESHOOTING.md#installation-updates-and-removal) for validation and recovery guidance.

## Make it yours

Click the gear icon in the dashboard to open Corner's settings. Change the corner position, clock format and size, quick-controls scale, workspace layout, visible controls and indicators, animation behavior and more without restarting your desktop.

<p align="center">
  <img src="docs/assets/settings-appearance.webp" width="440" alt="Appearance settings with four corner positions and clock formatting">
</p>

Calendar synchronization is optional and disabled by default. Google Calendar can be connected using private iCal subscriptions, without a Google Cloud project or OAuth setup. Create and manage events in your browser; Corner displays the synchronized events.

See the [configuration guide](docs/CONFIGURATION.md) for setup instructions and available options.

## Designed to stay out of the way

Corner runs within Omarchy's existing Quickshell process. It uses native system services where possible and retrieves detailed information as needed.

- Zero reserved screen space.
- No additional persistent daemon (including zero MPD helper processes when closed).
- Event-driven system controls, visibility-scoped telemetry and bounded subprocess I/O.
- Configurable weather and calendar updates, with isolated thumbnail decoding and atomic external settings persistence.

## Compatibility

Corner currently targets single-monitor **Omarchy 4.5 and 4.6** installations (verified on Omarchy 4.6) and the four screen corners. Center positions and multi-monitor layouts are not currently supported.

Optional features degrade gracefully when their dependencies are unavailable:

- **Weather and remote MPRIS artwork:** Require `curl` (>= 8.4.0); weather retains last-known-good cached data on failure, and unavailable artwork falls back to the placeholder music icon.
- **Artwork thumbnails (MPRIS and MPD):** Require Python 3 and ImageMagick (`magick`) or `ffmpeg` (included in standard Omarchy installations) for isolated thumbnail decoding; falls back to the placeholder icon if unavailable.
- **Native Music (MPD):** Requires Python 3's standard library and an optional locally running **MPD** (`0.23+`; `0.24+` recommended for native in-place playlist replacement). Remote MPD servers and per-application PipeWire stream routing are not supported. Launching an optional external terminal or `.desktop` frontend uses `xdg-terminal-exec` or `gtk-launch`/`gio`. Existing MPRIS players continue to work independently with or without MPD.
- **Calendar:** Requires Python 3. Private iCalendar subscriptions and remote credentials also require `secret-tool` and an unlocked Secret Service (failing closed if unavailable). Browser-based Google Calendar event management requires a default browser or web app. CalDAV and iCloud support are experimental.
- **Omarchy Agents:** Optional and hidden by default; requires Python 3 and Omarchy's native `omarchy-agent-*` utilities (supports both Omarchy 4.5 and 4.6 account models).
- **Hardware and system controls:** Depend on NetworkManager, BlueZ, PipeWire, UPower, power-profiles-daemon, and hardware sysfs support.

See [troubleshooting](docs/TROUBLESHOOTING.md) for known limitations and help with optional features.

## Contributing

Bug reports, feedback and contributions are welcome. See [DEVELOPMENT.md](DEVELOPMENT.md) for development and testing instructions and [CHANGELOG.md](CHANGELOG.md) for release history.

## License & credits

Corner is released under the [MIT License](LICENSE). It incorporates and adapts work from Island, Omarchy and Chronica; their copyright and license notices are listed in [THIRD_PARTY.md](THIRD_PARTY.md).
