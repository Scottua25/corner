import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from datetime import datetime
from datetime import timedelta
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / 'calendar_backend' / 'fetch-events.py'
spec = importlib.util.spec_from_file_location('corner_feed_tests', SCRIPT)
feed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feed)


class CalendarFeedTest(unittest.TestCase):
    def test_recurring_timezone_and_all_day_events(self):
        old = os.environ.get('TZ')
        try:
            os.environ['TZ'] = 'UTC'
            time.tzset()
            data = '''BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:weekly\nDTSTART;TZID=America/New_York:20260301T090000\nDTEND;TZID=America/New_York:20260301T100000\nRRULE:FREQ=WEEKLY;COUNT=3\nSUMMARY:Weekly\nEND:VEVENT\nBEGIN:VEVENT\nUID:holiday\nDTSTART;VALUE=DATE:20260302\nDTEND;VALUE=DATE:20260304\nSUMMARY:Holiday\nEND:VEVENT\nEND:VCALENDAR\n'''
            events = feed.parse_ics(data, {'name': 'Disposable'}, datetime(2026, 3, 1), datetime(2026, 3, 20))
            weekly = sorted((e for e in events if e['id'] == 'weekly'), key=lambda e: e['start_dt'])
            self.assertEqual([e['start_dt'].strftime('%Y-%m-%d %H:%M') for e in weekly], ['2026-03-01 14:00', '2026-03-08 13:00', '2026-03-15 13:00'])
            holiday = [e for e in events if e['id'] == 'holiday']
            self.assertEqual({e['date_key'] for e in holiday}, {'2026-03-02', '2026-03-03'})
            self.assertTrue(all(e['all_day'] for e in holiday))
        finally:
            if old is None: os.environ.pop('TZ', None)
            else: os.environ['TZ'] = old
            time.tzset()

    def test_event_link_excludes_private_feed_urls(self):
        self.assertTrue(feed.safe_event_web_url('https://calendar.google.com/calendar/event?eid=example'))
        self.assertEqual(feed.safe_event_web_url('https://calendar.google.com/calendar/ical/id/private-secret/basic.ics'), '')
        self.assertEqual(feed.safe_event_web_url('https://evil.invalid/calendar/event?eid=example'), '')

    def test_fallback_web_app_detection(self):
        web_path = SCRIPT.parent / 'web_calendar.py'
        web_spec = importlib.util.spec_from_file_location('corner_web_test', web_path)
        web = importlib.util.module_from_spec(web_spec)
        web_spec.loader.exec_module(web)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'XDG_DATA_HOME': tmp, 'XDG_DATA_DIRS': tmp + '/empty'}):
            app_dir = Path(tmp, 'applications'); app_dir.mkdir()
            self.assertIsNone(web.google_webapp())
            with mock.patch.object(web.webbrowser, 'open', return_value=True) as browser:
                web.open_google()
                browser.assert_called_once_with('https://calendar.google.com/')
            Path(app_dir, 'Calendar.desktop').write_text('[Desktop Entry]\nName=Calendar\nExec=omarchy-launch-webapp https://calendar.google.com/\n')
            self.assertEqual(web.google_webapp(), 'Calendar.desktop')
            with mock.patch.object(web.shutil, 'which', return_value='/usr/bin/gtk-launch'), mock.patch.object(web.subprocess, 'Popen') as launch:
                web.open_google()
                self.assertEqual(launch.call_args.args[0], ['gtk-launch', 'Calendar.desktop'])

    def test_multiple_subscriptions_cache_and_offline_preservation(self):
        account_path = SCRIPT.parent / 'accounts.py'
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp + '/config', 'XDG_STATE_HOME': tmp + '/state'}):
            account_spec = importlib.util.spec_from_file_location('corner_feed_account_test', account_path)
            accounts = importlib.util.module_from_spec(account_spec)
            account_spec.loader.exec_module(accounts)
            secrets = {}
            def keyring(args, value=None):
                sid = args[args.index('secret-id') + 1] if 'secret-id' in args else ''
                field = args[args.index('field') + 1] if 'field' in args else ''
                if args[0] == 'store': secrets[(sid, field)] = value; return ''
                if args[0] == 'lookup': return secrets.get((sid, field))
                return ''
            day = (datetime.now() + timedelta(days=1)).strftime('%Y%m%d')
            body = ('BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:item\nDTSTART;VALUE=DATE:' + day + '\nSUMMARY:Disposable\nEND:VEVENT\nEND:VCALENDAR\n').encode()
            def answer(*args, **kwargs):
                result = io.BytesIO(body); result.headers = {}; return result
            with mock.patch.object(accounts.fe, '_secret_tool', side_effect=keyring), mock.patch.object(accounts.fe.urllib.request, 'urlopen', side_effect=answer):
                accounts.run({'action':'add_ics', 'name':'Same', 'url':'https://feed.invalid/private-a'})
                accounts.run({'action':'add_ics', 'name':'Same', 'url':'https://feed.invalid/private-b'})
                self.assertEqual(accounts.fe.sync_all_events()['status'], 'success')
                cache = Path(accounts.fe.OUTPUT_PATH); before = cache.read_bytes()
                data = json.loads(before); events = next(iter(data['eventsByDate'].values()))
                self.assertEqual(len(events), 2)
                self.assertNotEqual(events[0]['calendarId'], events[1]['calendarId'])
                self.assertNotIn(b'private-a', Path(accounts.fe.CONFIG_PATH).read_bytes())
                with mock.patch.object(accounts.fe.urllib.request, 'urlopen', side_effect=OSError('offline')), mock.patch.object(accounts.fe.time, 'sleep'):
                    self.assertEqual(accounts.fe.sync_all_events()['status'], 'error')
                self.assertEqual(cache.read_bytes(), before)

    def test_legacy_google_api_entry_is_not_synchronized(self):
        account_path = SCRIPT.parent / 'accounts.py'
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp + '/config', 'XDG_STATE_HOME': tmp + '/state'}):
            account_spec = importlib.util.spec_from_file_location('corner_no_google_api', account_path)
            accounts = importlib.util.module_from_spec(account_spec)
            account_spec.loader.exec_module(accounts)
            config = Path(accounts.fe.CONFIG_PATH); config.parent.mkdir(parents=True)
            config.write_text(json.dumps([{'name': 'Legacy', 'googleCalendarId': 'example', 'enabled': True}]))
            with mock.patch.object(accounts.fe, 'fetch_google_api_calendar', side_effect=AssertionError('Google API called')):
                self.assertEqual(accounts.fe.sync_all_events()['status'], 'success')


if __name__ == '__main__': unittest.main()
