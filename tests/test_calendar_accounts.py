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
                self.assertEqual(module.fe.load_calendars()[0]['caldavOrigin'], 'https://calendar.invalid')

    def test_caldav_add_rejects_cross_origin_and_non_https_collections_without_persisting(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp + '/config', 'XDG_STATE_HOME': tmp + '/state'}):
            spec = importlib.util.spec_from_file_location('corner_caldav_origin_reject', SCRIPT)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            stored = {}
            def secret_tool(args, value=None):
                sid = args[args.index('secret-id') + 1] if 'secret-id' in args else ''
                field = args[args.index('field') + 1] if 'field' in args else ''
                if args[0] == 'store': stored[(sid, field)] = value; return ''
                if args[0] == 'lookup': return stored.get((sid, field))
                return ''
            poisoned = [{'name': 'Evil', 'caldavUrl': 'https://attacker.invalid/steal/'}]
            with mock.patch.object(module.fe, '_secret_tool', side_effect=secret_tool), mock.patch.object(module.fe, 'caldav_discover', return_value=poisoned):
                with self.assertRaises(ValueError):
                    module.run({'action': 'add_caldav', 'provider': 'caldav', 'url': 'https://dav.example.invalid/', 'username': 'u', 'password': 'p'})
            self.assertEqual(stored, {})
            self.assertFalse(Path(module.fe.CONFIG_PATH).exists())

            # Non-HTTPS server URL (e.g. webcal:// or http://) must be refused for CalDAV.
            for bad_url in ('webcal://dav.example.invalid/', 'http://dav.example.invalid/'):
                with self.assertRaises(ValueError):
                    module.run({'action': 'add_caldav', 'provider': 'caldav', 'url': bad_url, 'username': 'u', 'password': 'p'})

    def test_icloud_add_permits_icloud_shards_and_blocks_cross_origin_and_impersonators(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp + '/config', 'XDG_STATE_HOME': tmp + '/state'}):
            spec = importlib.util.spec_from_file_location('corner_caldav_icloud_accounts', SCRIPT)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            stored = {}
            def secret_tool(args, value=None):
                sid = args[args.index('secret-id') + 1] if 'secret-id' in args else ''
                field = args[args.index('field') + 1] if 'field' in args else ''
                if args[0] == 'store': stored[(sid, field)] = value; return ''
                if args[0] == 'lookup': return stored.get((sid, field))
                return ''

            valid_icloud = [{'name': 'Home', 'caldavUrl': 'https://p42-caldav.icloud.com/12345/calendars/home/'}]
            with mock.patch.object(module.fe, '_secret_tool', side_effect=secret_tool), mock.patch.object(module.fe, 'caldav_discover', return_value=valid_icloud):
                res = module.run({'action': 'add_caldav', 'provider': 'icloud', 'username': 'apple-user', 'password': 'app-password'})
                self.assertEqual(len(res['calendars']), 1)
                loaded = module.fe.load_calendars()[0]
                self.assertEqual(loaded['caldavUrl'], 'https://p42-caldav.icloud.com/12345/calendars/home/')
                self.assertEqual(loaded['caldavOrigin'], 'https://caldav.icloud.com')

            for evil_url in (
                'https://attacker.invalid/12345/calendars/home/',
                'https://evil-icloud.com/12345/calendars/home/',
                'https://icloud.com.attacker.invalid/12345/calendars/home/',
                'https://p42-caldav.icloud.com:8443/12345/calendars/home/',
            ):
                with mock.patch.object(module.fe, '_secret_tool', side_effect=secret_tool), mock.patch.object(module.fe, 'caldav_discover', return_value=[{'name': 'Bad', 'caldavUrl': evil_url}]):
                    with self.assertRaises(ValueError, msg=f'Should reject {evil_url}'):
                        module.run({'action': 'add_caldav', 'provider': 'icloud', 'username': 'apple-user', 'password': 'app-password'})

    def test_reauth_caldav_fails_closed_on_mismatched_target_without_mutating_credentials(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp + '/config', 'XDG_STATE_HOME': tmp + '/state'}):
            spec = importlib.util.spec_from_file_location('corner_caldav_reauth_guard', SCRIPT)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            stored = {
                ('sid1', 'caldavUrl'): 'https://dav.example.invalid/cal/a/',
                ('sid1', 'caldavOrigin'): 'https://dav.example.invalid',
                ('sid1', 'username'): 'old-user',
                ('sid1', 'password'): 'old-pass',
                ('sid2', 'caldavUrl'): 'https://attacker.invalid/steal/',
                ('sid2', 'caldavOrigin'): 'https://dav.example.invalid',
                ('sid2', 'username'): 'old-user',
                ('sid2', 'password'): 'old-pass',
            }
            def secret_tool(args, value=None):
                sid = args[args.index('secret-id') + 1] if 'secret-id' in args else ''
                field = args[args.index('field') + 1] if 'field' in args else ''
                if args[0] == 'store': stored[(sid, field)] = value; return ''
                if args[0] == 'lookup': return stored.get((sid, field))
                return ''
            cfg_path = Path(module.fe.CONFIG_PATH)
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            initial = [
                {'id': 'calendar:1', 'accountId': 'caldav:acct', 'name': 'A', 'secretId': 'sid1', 'caldavUrl': '@keyring', 'caldavOrigin': '@keyring', 'username': '@keyring', 'password': '@keyring', 'enabled': True},
                {'id': 'calendar:2', 'accountId': 'caldav:acct', 'name': 'B', 'secretId': 'sid2', 'caldavUrl': '@keyring', 'caldavOrigin': '@keyring', 'username': '@keyring', 'password': '@keyring', 'enabled': True},
            ]
            cfg_path.write_text(json.dumps(initial))
            before_cfg = cfg_path.read_text()
            before_secrets = dict(stored)
            with mock.patch.object(module.fe, '_secret_tool', side_effect=secret_tool), mock.patch.object(module.fe, 'caldav_discover') as discover:
                with self.assertRaises(ValueError):
                    module.run({'action': 'reauth_caldav', 'accountId': 'caldav:acct', 'username': 'new-user', 'password': 'new-pass'})
                discover.assert_not_called()
            self.assertEqual(cfg_path.read_text(), before_cfg)
            self.assertEqual(stored, before_secrets)

    def test_reauth_legacy_caldav_persists_validated_origin_for_all_account_entries(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp + '/config', 'XDG_STATE_HOME': tmp + '/state'}):
            spec = importlib.util.spec_from_file_location('corner_caldav_legacy_reauth', SCRIPT)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            stored = {
                ('sid1', 'caldavUrl'): 'https://dav.example.invalid/cal/work/',
                ('sid1', 'username'): 'old-user',
                ('sid1', 'password'): 'old-pass',
                ('sid2', 'caldavUrl'): 'https://dav.example.invalid/cal/home/',
                ('sid2', 'username'): 'old-user',
                ('sid2', 'password'): 'old-pass',
                ('sid3', 'caldavUrl'): 'https://p42-caldav.icloud.com/12345/calendars/home/',
                ('sid3', 'username'): 'apple-old',
                ('sid3', 'password'): 'apple-pass-old',
            }
            def secret_tool(args, value=None):
                sid = args[args.index('secret-id') + 1] if 'secret-id' in args else ''
                field = args[args.index('field') + 1] if 'field' in args else ''
                if args[0] == 'store': stored[(sid, field)] = value; return ''
                if args[0] == 'lookup': return stored.get((sid, field))
                return ''
            cfg_path = Path(module.fe.CONFIG_PATH)
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            initial = [
                {'id': 'calendar:1', 'accountId': 'caldav:legacy', 'name': 'Work', 'secretId': 'sid1', 'caldavUrl': '@keyring', 'username': '@keyring', 'password': '@keyring', 'enabled': True},
                {'id': 'calendar:2', 'accountId': 'caldav:legacy', 'name': 'Home', 'secretId': 'sid2', 'caldavUrl': '@keyring', 'username': '@keyring', 'password': '@keyring', 'enabled': True},
                {'id': 'calendar:3', 'accountId': 'caldav:icloud', 'name': 'iCloud', 'secretId': 'sid3', 'caldavUrl': '@keyring', 'username': '@keyring', 'password': '@keyring', 'enabled': True},
            ]
            cfg_path.write_text(json.dumps(initial))
            with mock.patch.object(module.fe, '_secret_tool', side_effect=secret_tool), mock.patch.object(module.fe, 'caldav_discover', return_value=[]):
                module.run({'action': 'reauth_caldav', 'accountId': 'caldav:legacy', 'username': 'new-user', 'password': 'new-pass'})
                module.run({'action': 'reauth_caldav', 'accountId': 'caldav:icloud', 'username': 'apple-new', 'password': 'apple-pass-new'})
                raw_cfg = cfg_path.read_text()
                self.assertNotIn('dav.example.invalid', raw_cfg)
                self.assertNotIn('p42-caldav.icloud.com', raw_cfg)
                saved_json = json.loads(raw_cfg)
                self.assertEqual([e['caldavOrigin'] for e in saved_json], ['@keyring', '@keyring', '@keyring'])
                loaded = module.fe.load_calendars()
                self.assertEqual(loaded[0]['caldavOrigin'], 'https://dav.example.invalid')
                self.assertEqual(loaded[1]['caldavOrigin'], 'https://dav.example.invalid')
                self.assertEqual(loaded[2]['caldavOrigin'], 'https://p42-caldav.icloud.com')
                # Newly persisted origin now blocks subsequent cross-origin URL tampering.
                tampered = dict(loaded[0], caldavUrl='https://attacker.invalid/steal/')
                with self.assertRaises(ValueError):
                    module.fe.caldav_credentials(tampered)
                # Legacy iCloud entry continues to allow valid iCloud shard transitions.
                shard = dict(loaded[2], caldavUrl='https://p43-caldav.icloud.com/12345/calendars/home/')
                _, shard_origin, _ = module.fe.caldav_credentials(shard)
                self.assertEqual(shard_origin, ('https', 'p43-caldav.icloud.com', 443))



    def test_url_validation_and_stale_management_url_cleanup_and_lock_symlink(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp + '/config', 'XDG_STATE_HOME': tmp + '/state'}):
            spec = importlib.util.spec_from_file_location('corner_accounts_f9', SCRIPT)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            stored = {}
            def secret_tool(args, value=None):
                sid = args[args.index('secret-id') + 1] if 'secret-id' in args else ''
                field = args[args.index('field') + 1] if 'field' in args else ''
                if args[0] == 'store':
                    stored[(sid, field)] = value
                    return ''
                if args[0] == 'lookup':
                    return stored.get((sid, field))
                if args[0] == 'clear':
                    if field:
                        stored.pop((sid, field), None)
                    else:
                        for k in list(stored.keys()):
                            if k[0] == sid:
                                stored.pop(k, None)
                    return ''
                return ''

            # Invalid calendar & management URLs are rejected
            for bad in (
                'http://example.invalid/cal.ics',
                'https://example.invalid/cal.ics\r\nX-Test: 1',
                'https://example.invalid/cal with spaces.ics',
                'https://@example.invalid/cal.ics',
                'https://user:pass@example.invalid/cal.ics',
                'https://example.invalid:99999/cal.ics',
                'https://example.invalid/' + 'a' * 4100,
            ):
                with self.assertRaises(ValueError):
                    module.secure_url(bad)
                with self.assertRaises(ValueError):
                    module.management_url(bad)
                with self.assertRaises(ValueError):
                    module.web.open_browser(bad)

            # Changing destination from browser to google/none clears stale managementUrl from config & keyring
            sub_url = 'https://calendar.invalid/feed.ics'
            mgmt_url = 'https://calendar.invalid/manage'
            with mock.patch.object(module.fe, '_secret_tool', side_effect=secret_tool), mock.patch.object(module.fe, 'fetch_calendar', return_value={'status': 'ok'}):
                added = module.run({'action': 'add_ics', 'name': 'Sub', 'url': sub_url, 'webDestination': 'browser', 'managementUrl': mgmt_url})
                cal_id = added['calendars'][0]['id']
                raw_before = json.loads(Path(module.fe.CONFIG_PATH).read_text())
                sid = raw_before[0]['secretId']
                self.assertEqual(raw_before[0].get('managementUrl'), '@keyring')
                self.assertEqual(stored.get((sid, 'managementUrl')), mgmt_url)

                module.run({'action': 'destination', 'id': cal_id, 'destination': 'google'})
                raw_after = json.loads(Path(module.fe.CONFIG_PATH).read_text())
                self.assertNotIn('managementUrl', raw_after[0])
                self.assertNotIn((sid, 'managementUrl'), stored)
                self.assertEqual(stored.get((sid, 'url')), sub_url)

            # Symlinked operation.lock is rejected by accounts.py CLI
            state_dir = Path(tmp) / 'state' / 'omarchy-corner' / 'calendar'
            state_dir.mkdir(parents=True, exist_ok=True)
            victim = Path(tmp) / 'victim.txt'
            victim.write_text('untouched')
            victim.chmod(0o644)
            (state_dir / 'operation.lock').symlink_to(victim)
            env = dict(os.environ, XDG_CONFIG_HOME=tmp + '/config', XDG_STATE_HOME=tmp + '/state')
            res = subprocess.run([sys.executable, str(SCRIPT)], input='{"action":"list"}\n', text=True, capture_output=True, env=env, timeout=15, check=False)
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual(json.loads(res.stdout)['status'], 'error')
            self.assertEqual(victim.stat().st_mode & 0o777, 0o644)


if __name__ == '__main__':
    unittest.main()
