#!/usr/bin/env python3
"""Isolated installer lifecycle checks; no real shell, keyring or user data."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]

class Lifecycle(unittest.TestCase):
    def setUp(self):
        # Fail closed: lifecycle scripts may delete checkout-relative files as
        # well as HOME/XDG data, so every subprocess runs inside a mount and
        # network namespace with only this temporary directory writable.
        self.bwrap = shutil.which('bwrap')
        if not self.bwrap:
            self.fail('bubblewrap is required for isolated lifecycle tests')
        for key in ('HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR'):
            value = os.environ.get(key)
            if value and not (Path(value).resolve().is_relative_to('/home') or Path(value).resolve().is_relative_to('/run/user')):
                self.fail('live environment is outside the sandbox masks: ' + key)
        if not REPO.resolve().is_relative_to('/home'):
            self.fail('live checkout is outside the sandbox masks')
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp')
        self.home = Path(self.tmp.name).resolve()
        self.repo = self.home / 'checkout'
        self.repo.mkdir()
        tracked = subprocess.check_output(['git', '-C', str(REPO), 'ls-files', '-z']).split(b'\0')
        for raw in filter(None, tracked):
            relative = Path(os.fsdecode(raw))
            source = REPO / relative
            if relative.is_absolute() or '..' in relative.parts or source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(REPO.resolve()):
                self.fail('unsafe tracked source path')
            destination = self.repo / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        self.bin = self.home / 'bin'; self.bin.mkdir()
        self.omarchy = self.home / 'omarchy'; (self.omarchy / 'shell/Ui').mkdir(parents=True)
        (self.omarchy / 'shell/Ui/Panel.qml').write_text('// fake API')
        (self.omarchy / 'config/omarchy').mkdir(parents=True)
        (self.omarchy / 'config/omarchy/shell.json').write_text('{"version":1,"bar":{"position":"top"}}')
        self.stub('omarchy', 'printf "%s\\n" "${FAKE_VERSION:-4.5.0-3}"')
        self.stub('omarchy-plugin-validate', 'exec /usr/share/omarchy/bin/omarchy-plugin-validate "$@"')
        self.stub('omarchy-shell', '''
if [[ $1 == shell && $2 == rescanPlugins ]]; then
  if [[ ${FAIL_RESCAN:-0} == 1 ]]; then exit 1; fi
  if [[ ${HANG_RESCAN:-0} == 1 ]] && mkdir "$HOME/rescan-started" 2>/dev/null; then sleep 30; fi
  exit 0
fi
if [[ $1 == shell && $2 == ping ]]; then exit 0; fi
if [[ $1 == corner.bar && $2 == status ]]; then
  [[ $(jq -r '.bar.id // ""' "$HOME/.config/omarchy/shell.json") == corner.bar ]] || exit 1
  if [[ ${BAD_BUILD:-0} == 1 ]]; then echo '{"screens":1,"build":"old"}'; exit 0; fi
  jq -cn --arg build "$(jq -r '.cornerBuild // ""' "$HOME/.config/omarchy/plugins/corner.bar/manifest.json")" '{screens:1,build:$build}'; exit 0
fi
exit 1''')
        self.stub('systemctl', 'echo "$*" >>"$HOME/systemctl.log"; if [[ $* == *is-active* ]]; then exit 1; fi; exit 0')
        self.stub('secret-tool', 'exit "${FAIL_SECRET:-0}"')
        self.env = dict(HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / '.config'),
                        XDG_STATE_HOME=str(self.home / 'state'), XDG_DATA_HOME=str(self.home / 'data'),
                        XDG_CACHE_HOME=str(self.home / 'cache'), OMARCHY_PATH=str(self.omarchy),
                        XDG_RUNTIME_DIR=str(self.home / 'runtime'), PATH=str(self.bin) + ':/usr/bin:/bin',
                        LANG='C.UTF-8')
        (self.home / 'runtime').mkdir()
        self.config = self.home / '.config/omarchy/shell.json'
        self.link = self.home / '.config/omarchy/plugins/corner.bar'
        self.user_data = self.home / '.config/omarchy-corner'
        self.user_data.mkdir(parents=True); (self.user_data / 'settings.json').write_text('{"custom":true}')
        (self.user_data / 'calendars.json').write_text('[]')

    def tearDown(self): self.tmp.cleanup()
    def stub(self, name, body):
        f = self.bin / name; f.write_text('#!/usr/bin/env bash\nset -e\n' + body + '\n'); f.chmod(0o755)
    def sandbox(self, *command):
        return [self.bwrap, '--unshare-net', '--unshare-pid', '--ro-bind', '/', '/',
                '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/home', '--tmpfs', '/run/user',
                '--bind', str(self.home), str(self.home), '--chdir', str(self.home),
                '--', *map(str, command)]
    def run_script(self, name, *args, env=None, data=None, success=True):
        e = dict(self.env); e.update(env or {})
        p = subprocess.run(self.sandbox(self.repo / 'scripts' / name, *args), input=data, text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e, timeout=45)
        self.assertEqual(p.returncode == 0, success, p.stderr)
        return p
    def bar(self): return json.loads(self.config.read_text()).get('bar', {}).get('id')

    def test_fresh_repeat_update_failure_rollback_and_remove(self):
        self.run_script('activate'); self.assertEqual(self.bar(), 'corner.bar')
        first = self.link.resolve(); self.assertTrue((first / '.corner-owned').exists())
        self.run_script('activate'); second = self.link.resolve(); self.assertNotEqual(first, second)
        self.run_script('activate', env={'FAIL_RESCAN':'1'}, success=False)
        self.assertEqual(self.link.resolve(), second); self.assertEqual(self.bar(), 'corner.bar')
        self.run_script('rollback', '--update'); self.assertEqual(self.link.resolve(), first)
        self.run_script('rollback'); self.assertIsNone(self.bar()); self.assertFalse(self.link.exists())
        self.assertTrue((self.user_data / 'calendars.json').exists())
        self.run_script('activate'); self.run_script('remove')
        self.assertIsNone(self.bar()); self.assertFalse(self.link.exists())
        self.assertTrue((self.user_data / 'settings.json').exists())

    def test_incompatible_and_purge_confirmation(self):
        self.run_script('activate', env={'FAKE_VERSION':'4.4.9'}, success=False)
        self.assertFalse(self.link.exists())
        self.run_script('activate')
        self.run_script('remove', '--purge-data', data='no\n', success=False)
        self.assertTrue(self.link.exists()); self.assertTrue(self.user_data.exists())
        self.run_script('remove', '--purge-data', data='DELETE\n')
        self.assertFalse(self.user_data.exists()); self.assertIsNone(self.bar())

    def test_previous_bar_preserved_and_offline_rollback(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps({'version': 1, 'bar': {'id': 'custom.bar', 'position': 'bottom'}, 'other': 7}))
        self.run_script('activate')
        self.run_script('rollback', env={'FAIL_RESCAN':'1'})
        restored = json.loads(self.config.read_text())
        self.assertEqual(restored['bar'], {'id': 'custom.bar', 'position': 'bottom'})
        self.assertEqual(restored['other'], 7)

    def test_rejects_unconfirmed_runtime_build(self):
        self.run_script('activate'); old = self.link.resolve()
        self.run_script('activate', env={'BAD_BUILD':'1'}, success=False)
        self.assertEqual(self.link.resolve(), old); self.assertEqual(self.bar(), 'corner.bar')

    def test_foreign_plugin_is_not_modified(self):
        self.link.parent.mkdir(parents=True)
        foreign = self.home / 'unrelated'; foreign.mkdir()
        self.link.symlink_to(foreign)
        self.run_script('activate', success=False)
        self.assertEqual(self.link.resolve(), foreign)
        self.assertFalse(self.config.exists())

    def test_purge_failure_preserves_calendar_and_settings(self):
        self.run_script('activate')
        self.run_script('remove', '--purge-data', env={'FAIL_SECRET':'1'}, data='DELETE\n', success=False)
        self.assertTrue((self.user_data / 'calendars.json').exists())
        self.assertTrue((self.user_data / 'settings.json').exists())
        self.run_script('remove', '--purge-data', data='DELETE\n')
        self.assertFalse(self.user_data.exists())

    def test_invalid_shell_configuration_is_untouched(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text('{invalid')
        self.run_script('activate', success=False)
        self.assertEqual(self.config.read_text(), '{invalid')
        self.assertFalse(self.link.exists())

    def test_legacy_island_rollback_migration(self):
        (self.repo / 'shell-before-corner.json').write_text('{"version":1,"bar":{"id":"omarchy.bar"}}')
        self.config.parent.mkdir(parents=True)
        self.config.write_text('{"version":1,"bar":{"id":"corner.bar"}}')
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to(self.repo)
        self.run_script('activate')
        previous = (self.home / 'state/omarchy-corner/installation/previous').read_text().strip()
        self.assertTrue((Path(previous) / '.corner-owned').exists())
        self.assertNotEqual(Path(previous), self.repo)
        self.run_script('rollback', '--update')
        self.assertEqual(self.link.resolve(), Path(previous))
        self.run_script('rollback')
        self.assertEqual(self.bar(), 'omarchy.bar')
        self.assertIn('start omarchy-island.service', (self.home / 'systemctl.log').read_text())

    def test_interrupted_update_recovers(self):
        self.run_script('activate'); previous = self.link.resolve()
        env = dict(self.env, HANG_RESCAN='1', EXPECTED_PREVIOUS=str(previous))
        # Keep the namespace alive while the watchdog recovers the killed
        # installer. Host processes and the real desktop remain inaccessible.
        script = '''
"$HOME/checkout/scripts/activate" >/dev/null 2>&1 & child=$!
for i in {1..200}; do [[ -d "$HOME/rescan-started" ]] && break; sleep .1; done
[[ -d "$HOME/rescan-started" ]] || exit 1
kill -KILL "$child"; wait "$child" 2>/dev/null || true
for i in {1..100}; do
  [[ $(readlink -f "$HOME/.config/omarchy/plugins/corner.bar") == "$EXPECTED_PREVIOUS" ]] && exit 0
  sleep .1
done
exit 1
'''
        result = subprocess.run(self.sandbox('/bin/bash', '-c', script), env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        self.assertEqual(self.link.resolve(), previous); self.assertEqual(self.bar(), 'corner.bar')

if __name__ == '__main__': unittest.main()
