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
            def sync():
                run = subprocess.run([sys.executable, str(SCRIPT)], text=True, capture_output=True, env=env, timeout=30, check=True)
                return json.loads(run.stdout)
            self.assertEqual(sync()['status'], 'success')
            cache = Path(root, 'state/omarchy-corner/calendar/calendar-events.json')
            before = cache.read_bytes()
            config.write_text(json.dumps([{'name': 'Missing', 'url': 'file://' + root + '/missing.ics', 'enabled': True}]))
            self.assertEqual(sync()['status'], 'error')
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

if __name__ == '__main__':
    unittest.main()
