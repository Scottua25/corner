# Development and live testing

The installed plugin is managed by Omarchy. Work in a separate Git checkout; do not edit the installed checkout directly, replace it with a symlink, or use the removed custom lifecycle scripts. Settings, accounts, keyring credentials and caches stay in their external XDG locations. Never place personal data or credentials in the source tree.

Run focused tests and `omarchy plugin validate .` first. Lifecycle tests must use the fail-closed filesystem, PID and network sandbox described in AGENTS.md; never run installation or removal tests on the active desktop. The native lifecycle still requires verification on a disposable clean Omarchy desktop.

For live testing, first create a reviewable local commit on a development branch when authorized. Ensure the installed checkout is clean and record its branch and revision. The following example temporarily tests that committed local branch without pushing it or changing the native plugin registration:

```sh
set -e
plugin="$HOME/.config/omarchy/plugins/corner.bar"
source_repo="$HOME/Projects/omarchy-corner"  # adjust to your separate checkout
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
```

Test the live UI and shell logs. The checkout is detached during this test, so do not use native updates until it has been restored. When finished, with a clean installed checkout, switch back to the recorded branch (normally `master`) and rescan:

```sh
git -C "$plugin" switch master  # use the recorded branch if different
omarchy-shell shell rescanPlugins
omarchy plugin update corner.bar
```

This workflow changes plugin files but not external user data. It assumes the original branch still points to the recorded revision and that the test commit is compatible. The staged manifest validation is not a complete runtime compatibility test. Keep an independent local snapshot for recovery; `rescanPlugins` is not proof of successful interactive loading. If a test does not load, switch back immediately and rescan; if the shell itself is unavailable, restore the recorded branch and restart the Omarchy shell using its standard controls. Do not reset or discard a dirty checkout. Native updates fetch the remote default HEAD, not this local test branch; restore the normal branch before updating. Obtain explicit authorization before committing or pushing when required by the task.
