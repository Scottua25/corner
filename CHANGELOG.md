# Changelog

## 1.3.1

- Moved MPRIS artwork URLs out of both Python and `curl` process arguments (`media_artwork.py --url-stdin` and `curl --config -` over stdin) so authenticated artwork URLs are not exposed to local process inspection.
- Moved raw MPD track and stream URIs out of helper process arguments for MPD artwork retrieval (`--uri-stdin`) and queue/playlist track actions (`--uris-stdin`) using bounded stdin delivery in `BoundedProcess.qml`.
- Stripped embedded credentials, query strings, and fragments when deriving fallback display titles from untagged MPD stream or track URIs.

## 1.3.0

### Music & Native Local MPD Integration

- Added native local Music Player Daemon (MPD `0.23+`, `0.24+` recommended) integration directly inside Corner using Python 3's standard library, with visibility-scoped connections and zero persistent background helper processes while Corner is closed.
- Added an embedded **Music** panel featuring persistent Now Playing controls (album artwork, track metadata, transport, seek bar, shuffle/repeat toggles, and passive `Single`/`Consume` indicators), six browsable tabs (**Queue**, **Artists**, **Albums**, **Folders**, **Genres**, and **Playlists**), breadcrumb navigation, and debounced server-side **Global Search**.
- Added non-destructive **Play Now**, **Play Next** (preserving active playback modes and using MPD `prioid` priority under shuffle), and **Append to Queue** actions for tracks, albums, artists, folders, genres, and stored playlists, along with drag-and-drop and keyboard reordering (`Shift+Up`/`Shift+Down`, `Delete`), stable song-ID operations, inline confirmations for destructive actions, and full MPD stored-playlist management.
- Added bounded MPD binary album artwork retrieval (`readpicture` with `albumart` fallback) across the dashboard media card, Now Playing, and Albums list and grid views, decoded into validated `128×128` PNG thumbnails in a dedicated `mpd-art` LRU cache.
- Added a **Music** tab in Settings with automatic/off native MPD integration, media card click behavior, optional external MPD frontend presets and validated direct launching without shell interpretation, default album layout (list or grid), session browsing-position memory, duplicate-guarded library database updates, MPD audio output toggles, and capability-aware MPD playback volume control.
- Preserved full MPRIS player support, bidirectional MPRIS/MPD playback handoff, and correlation-based `mpd-mpris` deduplication so duplicate icons are suppressed only when both interfaces positively match the same local daemon.

### Desktop Controls, Indicators & Omarchy 4.6 Compatibility

- Added optional **Omarchy Agents** integration (hidden by default) with an embedded usage panel, configurable dashboard pill provider and usage-window display, cross-provider alarm highlighting, and capability-based compatibility across both Omarchy 4.5 (autoswitch) and Omarchy 4.6 (notification thresholds and manual account switching).
- Redesigned the idle battery and external-power indicator into a compact circular gauge aligned beside the clock with level-based coloring, alternating percentage/icon readout, active charging animation, critical low-battery alert, disabled-animation steady mode, and separate **External power indicator** and **Low-battery warnings** switches.
- Displayed the connected Wi-Fi network SSID directly in the dashboard Wi-Fi control pill using reactive NetworkManager state.
- Fixed Settings numeric input submission, unit suffix normalization (`%`/`px`), reset-while-focused reversion, Escape cancellation, live sizing readouts, and duplicate asynchronous submission handling.

### Security & Reliability Hardening

- Hardened remote and local media artwork handling with strict URL/header validation, `2 MiB` / `4096×4096` raster bounds, isolated subprocess thumbnail decoding (`magick` or `ffmpeg`) under memory and time limits, and restricted MPRIS fallback icons to safe theme icon names.
- Enforced CalDAV origin validation and Secret Service origin pinning across discovery, persistence, legacy reauthentication, and sync requests, along with symlink-safe calendar lock/cache file handling and strict HTTPS/webcal subscription URL validation.
- Standardized subprocess lifecycle management across Calendar, Agents, Network, Enterprise Wi-Fi, Audio, Power, Weather, and Music with pre-buffering stdout limits, `setsid` process-group teardown (`SIGTERM` to `SIGKILL`), execution deadlines, and safe credential handling.
- Hardened settings and weather cache loading with schema validation, symlink rejection, atomic cache writes, initial-load write guards, DST-safe wall-clock updates, and bounded input validation across network and account flows.

## 1.1.1

- Hardened weather, geocoding and IP-location retrieval with pre-buffering response-size limits, HTTP 200 verification, `curl` >= 8.4.0 compatibility gating, user curl configuration isolation and stricter payload validation while preserving last-known-good cached data on failure.
- Added an explicit Corner `User-Agent` header for Open-Meteo forecast and geocoding requests so daily forecast retrieval succeeds reliably.
- Added automated weather model and local mock-server integration tests and documented reliable shell restarts when testing local plugin QML changes.

## 1.1.0

- Added a configurable progressive low-battery warning beside the clock.
- Added artwork activation for players supporting MPRIS Raise or an unambiguous existing application window.
- Added live appearance settings for quick controls scale and idle clock size.
- Added workspace application previews when hovering over workspace buttons.
- Aligned the system tray to the dashboard's right edge while keeping workspace application icons on the left.

## 1.0.0

- Native Omarchy replacement bar with a persistent, theme-aware corner surface and no reserved screen space.
- Four corner positions, configurable clock and workspace indicators, dashboard controls, tray access and embedded management panels.
- Weather and calendar cards with cached data, optional synchronization and browser-based Google Calendar event management. CalDAV and iCloud support is experimental.
- MPRIS media playback controls and player selection, plus battery telemetry and an external-power indicator where supported by hardware.
- Embedded settings with external persistence, validation and recovery.
