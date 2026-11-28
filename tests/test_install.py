#!/usr/bin/env python3
"""Isolated installer lifecycle checks; no real shell, keyring or user data."""
import json
import os
from pathlib import Path
import signal
import shutil
import subprocess
import tempfile
import time
import unittest

REPO = Path(__file__).resolve().parents[1]

class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.repo = self.home / 'checkout'
        shutil.copytree(REPO, self.repo, ignore=shutil.ignore_patterns('.git', '__pycache__', 'shell-before-corner.json'))
        self.bin = self.home / 'bin'; self.bin.mkdir()
        self.omarchy = self.home / 'omarchy'; (self.omarchy / 'shell/Ui').mkdir(parents=True)
        (self.omarchy / 'shell/Ui/Panel.qml').write_text('// fake API')
        (self.omarchy / 'config/omarchy').mkdir(parents=True)
        (self.omarchy / 'config/omarchy/shell.json').write_text('{"version":1,"bar":{"position":"top"}}')
        self.stub('omarchy', 'printf "%s\\n" "${FAKE_VERSION:-4.5.0-3}"')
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
        self.env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / '.config'),
                        XDG_STATE_HOME=str(self.home / 'state'), XDG_DATA_HOME=str(self.home / 'data'),
                        XDG_CACHE_HOME=str(self.home / 'cache'), OMARCHY_PATH=str(self.omarchy),
                        PATH=str(self.bin) + ':' + os.environ['PATH'])
        self.config = self.home / '.config/omarchy/shell.json'
        self.link = self.home / '.config/omarchy/plugins/corner.bar'
        self.user_data = self.home / '.config/omarchy-corner'
        self.user_data.mkdir(parents=True); (self.user_data / 'settings.json').write_text('{"custom":true}')
        (self.user_data / 'calendars.json').write_text('[]')

    def tearDown(self): self.tmp.cleanup()
    def stub(self, name, body):
        f = self.bin / name; f.write_text('#!/usr/bin/env bash\nset -e\n' + body + '\n'); f.chmod(0o755)
    def run_script(self, name, *args, env=None, data=None, success=True):
        e = dict(self.env); e.update(env or {})
        p = subprocess.run([str(self.repo / 'scripts' / name), *args], input=data, text=True,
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
        env = dict(self.env, HANG_RESCAN='1')
        p = subprocess.Popen([str(self.repo / 'scripts/activate')], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            deadline = time.monotonic() + 20
            while not (self.home / 'rescan-started').exists() and time.monotonic() < deadline: time.sleep(.1)
            self.assertTrue((self.home / 'rescan-started').exists())
            os.kill(p.pid, signal.SIGKILL); p.wait(timeout=3)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if self.link.is_symlink() and self.link.resolve() == previous and self.bar() == 'corner.bar': break
                time.sleep(.2)
            self.assertEqual(self.link.resolve(), previous); self.assertEqual(self.bar(), 'corner.bar')
        finally:
            if p.poll() is None: p.kill(); p.wait()
            try: os.killpg(p.pid, signal.SIGTERM)
            except ProcessLookupError: pass

if __name__ == '__main__': unittest.main()
