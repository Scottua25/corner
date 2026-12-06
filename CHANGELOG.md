# Changelog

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
