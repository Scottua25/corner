import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'calendar_backend' / 'accounts.py'


class CalendarAccountsTest(unittest.TestCase):
    def test_local_account_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, XDG_CONFIG_HOME=tmp + '/config', XDG_STATE_HOME=tmp + '/state')
            def invoke(payload):
                result = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(payload) + '\n', text=True, capture_output=True, env=env, timeout=20, check=True)
                return json.loads(result.stdout)
            added = invoke({'action': 'add_local', 'name': 'Disposable'})['calendars'][0]
            self.assertEqual(added['provider'], 'local')
            self.assertEqual(invoke({'action': 'list'})['calendars'][0]['id'], added['id'])
            invoke({'action': 'remove', 'accountId': added['accountId']})
            self.assertEqual(invoke({'action': 'list'})['calendars'], [])

    def test_private_url_requires_keyring_and_is_not_written(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp + '/config', 'XDG_STATE_HOME': tmp + '/state'}):
            spec = importlib.util.spec_from_file_location('corner_accounts_test', SCRIPT)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            url = 'https://calendar.invalid/private-token'
            with mock.patch.object(module.fe, '_secret_tool', return_value=None), mock.patch.object(module.fe, 'fetch_calendar', return_value={'status': 'ok'}):
                with self.assertRaises(RuntimeError):
                    module.run({'action': 'add_ics', 'name': 'Private', 'url': url})
            self.assertFalse(Path(module.fe.CONFIG_PATH).exists())

    def test_private_subscription_url_is_only_stored_in_keyring(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp + '/config', 'XDG_STATE_HOME': tmp + '/state'}):
            spec = importlib.util.spec_from_file_location('corner_accounts_secret', SCRIPT)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            stored = {}
            def secret_tool(args, value=None):
                sid = args[args.index('secret-id') + 1] if 'secret-id' in args else ''
                field = args[args.index('field') + 1] if 'field' in args else ''
                if args[0] == 'store': stored[(sid, field)] = value; return ''
                if args[0] == 'lookup': return stored.get((sid, field))
                return ''
            url = 'https://calendar.invalid/private-token'
            with mock.patch.object(module.fe, '_secret_tool', side_effect=secret_tool), mock.patch.object(module.fe, 'fetch_calendar', return_value={'status': 'ok'}):
                result = module.run({'action': 'add_ics', 'name': 'Private', 'url': url})
                identifier = result['calendars'][0]['id']
                renamed = module.run({'action': 'rename', 'id': identifier, 'name': 'Renamed'})
                self.assertEqual(renamed['calendars'][0]['name'], 'Renamed')
                self.assertEqual(renamed['calendars'][0]['id'], identifier)
                data = Path(module.fe.CONFIG_PATH).read_text()
                self.assertNotIn(url, data)
                self.assertEqual(json.loads(data)[0]['url'], '@keyring')
                self.assertEqual(module.fe.load_calendars()[0]['url'], url)
                with self.assertRaises(ValueError):
                    module.run({'action': 'destination', 'id': identifier, 'destination': 'browser', 'managementUrl': url + '?copy=1'})
                destination = 'https://calendar.invalid/manage?private=value'
                module.run({'action': 'destination', 'id': identifier, 'destination': 'browser', 'managementUrl': destination})
                self.assertNotIn(destination, Path(module.fe.CONFIG_PATH).read_text())
                with mock.patch.object(module.web, 'open_browser') as opener:
                    module.run({'action': 'open', 'id': identifier})
                    opener.assert_called_once_with(destination)

    def test_calendar_ids_distinguish_duplicate_names(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp + '/config', 'XDG_STATE_HOME': tmp + '/state'}):
            spec = importlib.util.spec_from_file_location('corner_accounts_ids', SCRIPT)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            a = module.public_entry({'id': 'ics:a', 'name': 'Same', 'url': '@keyring'})
            b = module.public_entry({'id': 'ics:b', 'name': 'Same', 'url': '@keyring'})
            self.assertNotEqual(a['id'], b['id'])

    def test_discovered_caldav_credentials_are_stored_only_in_keyring(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp + '/config', 'XDG_STATE_HOME': tmp + '/state'}):
            spec = importlib.util.spec_from_file_location('corner_caldav_secret', SCRIPT)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            stored = {}
            def secret_tool(args, value=None):
                sid = args[args.index('secret-id') + 1] if 'secret-id' in args else ''
                field = args[args.index('field') + 1] if 'field' in args else ''
                if args[0] == 'store': stored[(sid, field)] = value; return ''
                if args[0] == 'lookup': return stored.get((sid, field))
                return ''
            found = [{'name': 'Same', 'caldavUrl': 'https://calendar.invalid/private/a/'}, {'name': 'Same', 'caldavUrl': 'https://calendar.invalid/private/b/'}]
            with mock.patch.object(module.fe, '_secret_tool', side_effect=secret_tool), mock.patch.object(module.fe, 'caldav_discover', return_value=found):
                result = module.run({'action': 'add_caldav', 'provider': 'caldav', 'url': 'https://calendar.invalid/', 'username': 'private-user', 'password': 'private-password'})
                data = Path(module.fe.CONFIG_PATH).read_text()
                self.assertNotIn('private-user', data)
                self.assertNotIn('private-password', data)
                self.assertNotIn('/private/', data)
                self.assertNotEqual(result['calendars'][0]['id'], result['calendars'][1]['id'])
                self.assertEqual(module.fe.load_calendars()[0]['username'], 'private-user')



if __name__ == '__main__':
    unittest.main()
