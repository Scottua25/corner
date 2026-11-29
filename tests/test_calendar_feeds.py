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
    def test_mixed_source_status_does_not_replace_cache_or_leak_errors(self):
        sources = [{'id': 'ics:good', 'url': 'https://example.invalid/a'}, {'id': 'ics:bad', 'url': 'https://example.invalid/b'}]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(feed, 'STATE_DIR', tmp), mock.patch.object(feed, 'LOCAL_EVENTS_PATH', tmp + '/none'), mock.patch.object(feed, 'ensure_config_exists'), mock.patch.object(feed, 'load_translation_cache'), mock.patch.object(feed, 'migrate_secrets_to_keyring'), mock.patch.object(feed, 'load_calendars', return_value=sources), mock.patch.object(feed, 'fetch_calendar_item', side_effect=lambda c, *_: {'status': 'ok', 'events': []} if c['id'] == 'ics:good' else {'status': 'error: private-detail', 'events': []}), mock.patch.object(feed, 'write_secure_json') as writer:
            result = feed.sync_all_events()
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['sourceStatuses'], [{'id': 'ics:good', 'status': 'ok'}, {'id': 'ics:bad', 'status': 'error'}])
        self.assertNotIn('private-detail', json.dumps(result))
        writer.assert_not_called()

    def test_recurring_modifications_cancellations_exdates_and_rdates(self):
        data = '''BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:series\nDTSTART:20261101T090000\nDTEND:20261101T100000\nRRULE:FREQ=DAILY;COUNT=5\nEXDATE:20261103T090000\nRDATE;VALUE=PERIOD:20261107T090000/20261107T113000\nSUMMARY:Original\nEND:VEVENT\nBEGIN:VEVENT\nUID:series\nRECURRENCE-ID:20261102T090000\nDTSTART:20261102T120000\nDTEND:20261102T130000\nSEQUENCE:2\nSUMMARY:Moved\nEND:VEVENT\nBEGIN:VEVENT\nUID:series\nRECURRENCE-ID:20261104T090000\nSTATUS:CANCELLED\nSEQUENCE:2\nEND:VEVENT\nEND:VCALENDAR\n'''
        result = feed.parse_ics(data, {'name':'Disposable'}, datetime(2026,11,1), datetime(2026,11,10))
        self.assertEqual([(e['start_dt'].strftime('%d %H:%M'), e['end_dt'].strftime('%H:%M')) for e in sorted(result, key=lambda e:e['start_dt'])], [('01 09:00','10:00'), ('02 12:00','13:00'), ('05 09:00','10:00'), ('07 09:00','11:30')])

    def test_latest_revision_replaces_old_series_and_cancelled_master(self):
        data = '''BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:revised\nDTSTART:20261101T090000\nRRULE:FREQ=DAILY;COUNT=10\nSEQUENCE:1\nEND:VEVENT\nBEGIN:VEVENT\nUID:revised\nDTSTART:20261101T090000\nRRULE:FREQ=DAILY;COUNT=2\nSEQUENCE:2\nEND:VEVENT\nBEGIN:VEVENT\nUID:removed\nDTSTART:20261101T090000\nRRULE:FREQ=DAILY;COUNT=5\nEND:VEVENT\nBEGIN:VEVENT\nUID:removed\nSEQUENCE:1\nSTATUS:CANCELLED\nEND:VEVENT\nEND:VCALENDAR\n'''
        result = feed.parse_ics(data, {'name':'Disposable'}, datetime(2026,11,1), datetime(2026,11,20))
        self.assertEqual([e['start_dt'].day for e in result], [1,2])
        self.assertTrue(all(e['id'] == 'revised' for e in result))

    def test_exdate_is_exact_and_until_is_inclusive(self):
        data = '''BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:two-daily\nDTSTART:20261101T090000\nRRULE:FREQ=DAILY;BYHOUR=9,15;UNTIL=20261102T150000\nEXDATE:20261101T090000\nEND:VEVENT\nEND:VCALENDAR\n'''
        result = feed.parse_ics(data, {'name':'Disposable'}, datetime(2026,11,1), datetime(2026,11,5))
        self.assertEqual([e['start_dt'].strftime('%d %H:%M') for e in result], ['01 15:00','02 09:00','02 15:00'])

    def test_unsupported_range_override_fails_closed(self):
        data = '''BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:series\nDTSTART:20261101T090000\nRRULE:FREQ=DAILY;COUNT=4\nEND:VEVENT\nBEGIN:VEVENT\nUID:series\nRECURRENCE-ID;RANGE=THISANDFUTURE:20261102T090000\nDTSTART:20261102T120000\nEND:VEVENT\nEND:VCALENDAR\n'''
        with self.assertRaises(ValueError):
            feed.parse_ics(data, {'name':'Disposable'}, datetime(2026,11,1), datetime(2026,11,10))

    def test_timezone_exceptions_survive_daylight_saving_change(self):
        old = os.environ.get('TZ')
        try:
            os.environ['TZ'] = 'UTC'; time.tzset()
            data = '''BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:zoned\nDTSTART;TZID=America/New_York:20260301T090000\nDTEND;TZID=America/New_York:20260301T100000\nRRULE:FREQ=WEEKLY;UNTIL=20260315T130000Z\nEXDATE;TZID=America/New_York:20260315T090000\nEND:VEVENT\nBEGIN:VEVENT\nUID:zoned\nRECURRENCE-ID;TZID=America/New_York:20260308T090000\nDTSTART;TZID=America/New_York:20260308T110000\nDTEND;TZID=America/New_York:20260308T120000\nEND:VEVENT\nEND:VCALENDAR\n'''
            events = feed.parse_ics(data, {'name':'Disposable'}, datetime(2026,3,1), datetime(2026,3,20))
            self.assertEqual([e['start_dt'].strftime('%Y-%m-%d %H:%M') for e in sorted(events, key=lambda e:e['start_dt'])], ['2026-03-01 14:00', '2026-03-08 15:00'])
        finally:
            if old is None: os.environ.pop('TZ', None)
            else: os.environ['TZ'] = old
            time.tzset()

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
                # A successful full-feed refresh reconciles deletions.
                body = b'BEGIN:VCALENDAR\nEND:VCALENDAR\n'
                self.assertEqual(accounts.fe.sync_all_events()['status'], 'success')
                before = cache.read_bytes()
                self.assertEqual(json.loads(before)['eventsByDate'], {})
                body = b'BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:x\nDTSTART:20261101T090000\nRRULE:FREQ=DAILY;COUNT=4\nEND:VEVENT\nBEGIN:VEVENT\nUID:x\nRECURRENCE-ID;RANGE=THISANDFUTURE:20261102T090000\nDTSTART:20261102T120000\nEND:VEVENT\nEND:VCALENDAR\n'
                self.assertEqual(accounts.fe.sync_all_events()['status'], 'error')
                self.assertEqual(cache.read_bytes(), before)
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
            original = [{'name': 'Legacy', 'googleCalendarId': 'example', 'enabled': True}]
            config.write_text(json.dumps(original))
            with mock.patch.object(accounts.fe.urllib.request, 'urlopen', side_effect=AssertionError('Network called')):
                self.assertEqual(accounts.fe.sync_all_events()['status'], 'success')
                with self.assertRaises(ValueError):
                    accounts.fe.fetch_calendar_item(original[0], datetime.now(), datetime.now())
            self.assertEqual(json.loads(config.read_text()), original)


if __name__ == '__main__': unittest.main()
