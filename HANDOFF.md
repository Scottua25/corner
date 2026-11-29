# Session handoff — release preparation

The accepted feature baseline is `d333f6d`, tagged `checkpoint-2026-11-28-power-media`. The user accepted the power telemetry, external-power indicator, media source selection and playback handoff. Settings, four-corner positioning, hybrid iCal/browser calendar and both optimization rounds are also accepted. Do not change functionality as part of this cleanup.

## Current release preparation

- The active native plugin-manager checkout was reconciled to `d333f6d` after checking its locally deployed power and media files against that commit. Its branch is clean and `omarchy plugin update corner.bar --yes` reported it current. The native registration, user settings, calendar accounts, keyring and caches were preserved. Corner responded to IPC and Hyprland reported zero reserved space; these are not visual interaction tests.
- A separate pre-reconciliation checkout snapshot is in `~/.local/state/omarchy-corner/recovery-snapshots/`. Earlier snapshots remain. The old `shell-before-corner.json` record was reconstructed from an older Island snapshot and is **not** a verified original Corner backup; the previous selected bar cannot be established from it. Git history retains the historical custom installer and recovery code.
- Native Omarchy plugin management is the supported end-user lifecycle. The former custom activation, rollback, removal and Island migration scripts and their tests are removed from the proposed release. Native removal selects the built-in fallback, not an arbitrary prior bar; users must explicitly select their preferred bar. Native management has no Corner-specific data purge or previous-version rollback. Update validation can revert a failed validation, but recovery from interruption and actual clean-system behavior need verification.
- The proposed distributable passed native manifest validation and QML parsing; settings, media, battery and event-URL JavaScript tests passed, as did 19 calendar tests inside an isolated filesystem/PID/network sandbox after obsolete OAuth-specific tests were removed. These checks do not establish clean-system installation or interactive UI behavior.
- The obsolete Google OAuth helper and direct API synchronization and event-management paths were removed. Legacy Google account records are still recognized and excluded from synchronization, and explicit removal can clean up old metadata and keyring entries. The supported workflow remains iCal/browser.
- The active checkout remains at the accepted feature baseline; this repository contains the subsequent release cleanup. The repository is private. See `DEVELOPMENT.md` for the reversible developer workflow. Do not change visibility without explicit authorization.

## Remaining release checks

1. Test native installation, enabling, update, fallback and removal on a disposable clean compatible Omarchy system, without Island and with optional dependencies absent. Verify external data retention. Do not run destructive tests against the active installation; automated lifecycle tests must use the fail-closed isolation described in AGENTS.md.
2. Run final interactive regression across the accepted features, four corners, theme changes, fullscreen, disabled animations, tray, panels and global shortcuts. Multi-monitor support remains deferred.
3. Review release versioning, licenses, dependencies, privacy and repository visibility before any publication. Corner’s original contributions are MIT licensed; retain the upstream notices. Keep the repository private until explicitly authorized.

## Known limitations

- Calendar uses private iCal subscriptions and browser-based event management, not Corner-managed Google OAuth. Google controls feed update timing; cached data survives failures. `RANGE=THISANDFUTURE` and sub-daily recurrence are unsupported and fail safely. iCloud/CalDAV remain experimental. Do not modify personal events in tests.
- Detailed power telemetry uses the first present system battery. External power and charge-limit reporting depend on available hardware data. A one-time suspend was traced to a spurious logind lid event; it was not a confirmed Corner defect.
- MPRIS selection is passive. Explicit Play requests pauses from other playing sessions that support explicit pause; a 1.5-second timeout prevents starting the selected player if a pause is unconfirmed. Toggle-only players are skipped, and Pause affects only the selected session. Unsupported artwork schemes use a placeholder. An earlier report of a different player resuming was not reproduced or attributed to Corner.
- A notification-service startup timeout was transient and is not a confirmed Corner defect. The performance audit is historical; both optimization rounds were accepted, and profiling need not be repeated without new evidence.
