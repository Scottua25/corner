import json
import importlib.util
from unittest import mock
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'calendar_backend' / 'fetch-events.py'

class LocalCalendarTest(unittest.TestCase):
    def test_failed_sync_preserves_last_successful_cache(self):
        with tempfile.TemporaryDirectory() as root:
            env = dict(os.environ, XDG_CONFIG_HOME=root + '/config', XDG_STATE_HOME=root + '/state')
            config = Path(root, 'config/omarchy-corner/calendars.json')
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps([{'name': 'Local', 'type': 'local', 'enabled': True}]))
            def sync(expect_ok=True):
                run = subprocess.run([sys.executable, str(SCRIPT)], text=True, capture_output=True, env=env, timeout=30, check=False)
                if expect_ok:
                    self.assertEqual(run.returncode, 0)
                else:
                    self.assertNotEqual(run.returncode, 0)
                return json.loads(run.stdout)
            self.assertEqual(sync(expect_ok=True)['status'], 'success')
            cache = Path(root, 'state/omarchy-corner/calendar/calendar-events.json')
            before = cache.read_bytes()
            config.write_text(json.dumps([{'name': 'Missing', 'url': 'file://' + root + '/missing.ics', 'enabled': True}]))
            self.assertEqual(sync(expect_ok=False)['status'], 'error')
            self.assertEqual(cache.read_bytes(), before)

    def test_refuses_to_save_password_without_keyring(self):
        spec = importlib.util.spec_from_file_location("corner_calendar", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as root, mock.patch.object(module, "CONFIG_PATH", root + "/accounts.json"), mock.patch.object(module, "_secret_tool", return_value=None):
            with self.assertRaises(RuntimeError):
                module.save_calendars([{"name": "Disposable", "password": "example"}])
            self.assertFalse(Path(root, "accounts.json").exists())

    def test_disposable_local_event_lifecycle(self):
        with tempfile.TemporaryDirectory() as root:
            env = dict(os.environ, XDG_CONFIG_HOME=root + '/config', XDG_STATE_HOME=root + '/state')
            def invoke(flag=None, payload=None):
                args = [sys.executable, str(SCRIPT)] + ([flag] if flag else [])
                run = subprocess.run(args, input=json.dumps(payload) if payload else None, text=True, capture_output=True, env=env, timeout=30, check=True)
                return json.loads(run.stdout)
            event = {'calendar': 'local', 'title': 'Disposable test', 'start': '2026-11-25T12:00:00', 'end': '2026-11-25T13:00:00', 'allDay': False}
            result = invoke('--create-event', event)
            self.assertEqual(result['status'], 'success')
            event['id'] = result['id']
            local = Path(root) / 'state/omarchy-corner/calendar/local-events.json'
            self.assertEqual(json.loads(local.read_text())[0]['title'], 'Disposable test')
            cache = json.loads((local.parent / 'calendar-events.json').read_text())
            self.assertEqual(cache['eventsByDate']['2026-11-25'][0]['id'], event['id'])
            event['title'] = 'Edited disposable test'
            self.assertEqual(invoke('--update-event', event)['status'], 'success')
            self.assertEqual(json.loads(local.read_text())[0]['title'], 'Edited disposable test')
            cache = json.loads((local.parent / 'calendar-events.json').read_text())
            self.assertEqual(cache['eventsByDate']['2026-11-25'][0]['title'], 'Edited disposable test')
            self.assertEqual(invoke('--delete-event', {'id': event['id'], 'calendar': 'local'})['status'], 'success')
            self.assertEqual(json.loads(local.read_text()), [])
            self.assertTrue((local.parent / 'calendar-events.json').exists())

    def test_symlink_lock_json_and_non_regular_local_ics_rejected(self):
        spec = importlib.util.spec_from_file_location("corner_calendar_f9", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            # safe_load_json and write_secure_json must NOT follow symlinked target files
            target = root_path / 'target.json'
            target.write_text('{"keep": true}')
            link = root_path / 'link.json'
            link.symlink_to(target)
            with self.assertRaises(OSError):
                module.safe_load_json(str(link))
            with self.assertRaises((OSError, ValueError)):
                module.write_secure_json(str(link), {'overwritten': True})
            self.assertEqual(json.loads(target.read_text()), {'keep': True})

            # read_local_ics_file rejects FIFOs (without blocking), symlinks, and directories
            fifo = root_path / 'pipe.ics'
            os.mkfifo(fifo)
            with self.assertRaises(ValueError):
                module.read_local_ics_file(str(fifo))
            real_ics = root_path / 'real.ics'
            real_ics.write_text('BEGIN:VCALENDAR\nEND:VCALENDAR\n')
            ics_link = root_path / 'link.ics'
            ics_link.symlink_to(real_ics)
            with self.assertRaises(OSError):
                module.read_local_ics_file('file://' + str(ics_link))
            with self.assertRaises((OSError, ValueError)):
                module.read_local_ics_file(str(root_path))

            # Symlinked operation.lock is rejected by fetch-events.py CLI
            state_dir = root_path / 'state' / 'omarchy-corner' / 'calendar'
            state_dir.mkdir(parents=True, exist_ok=True)
            victim = root_path / 'victim.lock'
            victim.write_text('keep')
            victim.chmod(0o644)
            (state_dir / 'operation.lock').symlink_to(victim)
            env = dict(os.environ, XDG_CONFIG_HOME=str(root_path / 'config'), XDG_STATE_HOME=str(root_path / 'state'))
            run = subprocess.run([sys.executable, str(SCRIPT)], text=True, capture_output=True, env=env, timeout=15, check=False)
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(json.loads(run.stdout)['status'], 'error')
            self.assertEqual(victim.stat().st_mode & 0o777, 0o644)


if __name__ == '__main__':
    unittest.main()
