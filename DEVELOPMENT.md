# Development

## Architecture

Corner is a native Omarchy 4.5+ replacement-bar plugin (verified on Omarchy 4.6). It runs inside the existing Omarchy Quickshell process, using a persistent, animated corner surface with zero reserved screen space and an input region confined to the visible content. Embedded management views use supported Omarchy and Quickshell services. Omarchy continues to handle notifications and OSDs.

Prefer event-driven service bindings and on-demand work. Poll panel details only while the relevant panel is visible; enabled weather and calendar synchronization may run in the background. Calendar helpers run asynchronously and exit after each operation. Preserve persistent visual components where needed for smooth transitions without keeping their data collection active.

The initial release targets a single monitor and four corner positions. See [THIRD_PARTY.md](THIRD_PARTY.md) for adapted components and license notices.

## Contribution and validation

Develop in a separate checkout. Keep credentials, private calendar URLs, personal events, caches, settings and backups out of Git. Test calendar writes only with disposable data. Preserve upstream attribution and avoid adding persistent processes or dependencies without a clear need.

Run the focused automated checks appropriate to a change:

```sh
omarchy plugin validate .
/usr/lib/qt6/bin/qmllint BoundedProcess.qml music/Backend.qml calendar/Backend.qml BatteryIndicator.qml weather/BoundedFetch.qml
node tests/test_settings.js
node tests/test_workspace_apps.js
node tests/test_battery.js
node tests/test_battery_warning.js
/usr/lib/qt6/bin/qmltestrunner -input tests/tst_battery_indicator.qml -platform offscreen
python3 -W error::ResourceWarning -m unittest tests/test_sizing_settings.py -v
node tests/test_network.js
python3 -W error::ResourceWarning -m unittest tests/test_wifi_pill.py -v
node tests/test_media.js
node tests/test_music_model.js
python3 -W error::ResourceWarning -m unittest tests/test_media_artwork.py -v
node tests/test_weather_model.js
python3 -W error::ResourceWarning -m unittest tests/test_weather_fetch.py -v
node tests/test_agents_model.js
python3 -W error::ResourceWarning -m unittest tests/test_agents_integration.py -v
TZ=America/New_York node tests/test_event_url.js
python3 -W error::ResourceWarning -m unittest discover -s tests -p 'test_calendar*.py' -v
python3 -W error::ResourceWarning -m unittest tests/test_process_lifecycle.py tests/test_hardening_remaining.py -v
python3 -W error::ResourceWarning -m unittest tests/test_mpd_client.py tests/test_mpd_real.py tests/test_music_integration.py tests/test_music_settings.py tests/test_music_panel.py tests/test_music_library.py tests/test_music_playlists.py tests/test_mpd_artwork.py -v
python3 -m py_compile media_artwork.py agents/bounded_io.py calendar_backend/fetch-events.py calendar_backend/accounts.py calendar_backend/web_calendar.py music/mpd_client.py music/mpd_ops.py music/frontend_probe.py
```

Calendar tests use temporary XDG directories and disposable events. For stronger isolation, run them with the real home and user runtime hidden, a read-only host filesystem and an isolated network. All installation, removal and purge tests must use that fail-closed filesystem, PID and network isolation with only a temporary checkout and temporary HOME/XDG directories writable; never run destructive lifecycle tests against the active installation. A sandbox must fail rather than fall back to unisolated execution. Changing `HOME` alone does not isolate checkout-relative files.

Validate the manifest and QML, inspect shell logs and test the affected interaction in a running session when appropriate. An IPC response alone does not prove correct visual behavior. Native installation, update, removal and recovery still need verification on a disposable clean Omarchy system; do not treat manifest validation or simulated tests as proof of that lifecycle.

Run `qml6 tools/BatteryWarningPreview.qml` to preview simulated battery states, visibility settings, corner positions, animation modes, and idle clock sizes. The preview uses the indicator component without reading or changing system battery state. Its surrounding surface is illustrative; verify final placement in Corner as well.

## Reversible live testing

The installed plugin is managed by Omarchy. Work in a separate Git checkout; do not edit the installed checkout directly, replace it with a symlink, or use the removed custom lifecycle scripts. Settings, accounts, keyring credentials and caches stay in their external XDG locations. Never place personal data or credentials in the source tree.

Run focused tests and `omarchy plugin validate .` first. Lifecycle tests must use the fail-closed filesystem, PID and network sandbox described in AGENTS.md; never run installation or removal tests on the active desktop. The native lifecycle still requires verification on a disposable clean Omarchy desktop.

For live testing, first create a reviewable local commit on a development branch when authorized. Ensure the installed checkout is clean and record its branch and revision. The following example temporarily tests that committed local branch without pushing it or changing the native plugin registration:

```sh
set -e
plugin="$HOME/.config/omarchy/plugins/corner.bar"
source_repo="/path/to/your/checkout"  # use your separate checkout
branch="your-test-branch"
git -C "$plugin" status --short --branch
# Stop if it is dirty or not on the normal installed branch.
git -C "$plugin" fetch "$source_repo" "$branch"
# Validate the exact committed tree before changing the active checkout.
stage=$(mktemp -d)
git -C "$plugin" archive FETCH_HEAD | tar -x -C "$stage"
omarchy plugin validate "$stage"
rm -rf -- "$stage"  # only the temporary directory just created above
git -C "$plugin" switch --detach FETCH_HEAD
omarchy-shell shell rescanPlugins
omarchy-restart-shell
```

`omarchy-shell shell rescanPlugins` re-evaluates plugin registrations, but Qt 6's `QQmlEngine` can retain previously compiled QML and JavaScript components at the same file URL (`Qt.clearComponentCache` is unavailable from QML JS). Running `omarchy-restart-shell` reliably reloads the shell process so modified QML and JS files take effect; do not run it while the session is locked.

Test the live UI and shell logs. The checkout is detached during this test, so do not use native updates until it has been restored. When finished, with a clean installed checkout, switch back to the recorded branch (normally `master`), rescan and restart the shell:

```sh
git -C "$plugin" switch master  # use the recorded branch if different
omarchy-shell shell rescanPlugins
omarchy-restart-shell
omarchy plugin update corner.bar
```

This workflow changes plugin files but not external user data. It assumes the original branch still points to the recorded revision and that the test commit is compatible. The staged manifest validation is not a complete runtime compatibility test. Keep an independent local snapshot for recovery; `rescanPlugins` alone is not proof that updated QML/JS files replaced cached components in memory or loaded cleanly. If a test does not load, switch back immediately and run `omarchy-shell shell rescanPlugins` followed by `omarchy-restart-shell` (or restore the recorded branch and restart the Omarchy shell using its standard controls if the shell is unavailable). Do not reset or discard a dirty checkout. Native updates fetch the remote default HEAD, not this local test branch; restore the normal branch before updating. Obtain explicit authorization before committing or pushing when required by the task.
