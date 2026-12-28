import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from micommunity.miapply import cli


class TimingTests(unittest.TestCase):
    def test_seconds_and_milliseconds(self):
        tz = timezone(timedelta(hours=8))
        for ts, expected in (
            (1700000000, '06:13:20'),
            (1700000000000, '06:13:20'),
            ('1700000000123', '06:13:20.123'),
            (1700000000123, '06:13:20.123'),
            (1700000000.123456, '06:13:20.123456'),
        ):
            with self.subTest(ts=ts):
                stamp = cli.server_time_from_ts(ts, tz)
                self.assertEqual(cli.format_server_time(stamp), expected)

    def test_unusable_timestamp(self):
        for ts in (None, False, True, 0, '', 'bad', {}, [], 'NaN', 'inf',
                   1700000000000000, 10 ** 400):
            with self.subTest(ts=ts):
                self.assertIsNone(cli.server_time_from_ts(ts, timezone.utc))

    def test_inconclusive_refresh(self):
        samples = [('a', SimpleNamespace(offset=0.290, delay=0.001)),
                   ('b', SimpleNamespace(offset=0.342, delay=0.002))]
        self.assertAlmostEqual(cli.select_offset(samples), 0.316)
        for group in ([], samples[:1], samples):
            self.assertIsNone(cli.select_offset(group, refresh=True))

    def test_unusable_sources_are_excluded_before_selection(self):
        def sample(**changes):
            fields = dict(mode=4, leap=0, stratum=2, recv_timestamp=1,
                          tx_timestamp=2, offset=0.5, delay=0.001)
            fields.update(changes)
            return SimpleNamespace(**fields)

        invalid = [sample(leap=3), sample(stratum=0), sample(stratum=16)]
        with patch.object(cli.ntplib.NTPClient, 'request') as request:
            request.side_effect = invalid + [sample(mode=3)]
            self.assertIsNone(cli.get_ntp())
            request.side_effect = [sample(delay=-0.1), sample(delay=10),
                                   sample(recv_timestamp=3), sample(tx_timestamp=float('inf'))]
            self.assertIsNone(cli.get_ntp())
            request.side_effect = invalid + [sample(offset=0.1)]
            with patch('sys.stdout', new_callable=StringIO) as output:
                self.assertEqual(cli.get_ntp(), 0.1)
            self.assertIn('Only one valid source', output.getvalue())
            request.side_effect = invalid + [sample(offset=0.1)]
            self.assertIsNone(cli.get_ntp(refresh=True))


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        mock = stack.enter_context
        mock(patch.object(cli, 'acquire_termux_wakelock'))
        mock(patch.object(cli, 'get_headers', return_value={}))
        mock(patch.object(cli, 'get_ntp', return_value=0))
        mock(patch('builtins.input', return_value='500'))
        self.output = mock(patch('sys.stdout', new_callable=StringIO))
        self.session = mock(patch.object(cli.requests, 'Session')).return_value
        self.session.get.return_value.json.return_value = {
            'code': 0, 'data': {'button_state': 1}
        }
        self.response = self.session.post.return_value
        self.response.json.return_value = {'code': 0, 'data': {'apply_result': 1}}
        self.start = datetime(2026, 1, 1, 23, 59, 59, tzinfo=timezone.utc)
        self.anchor = mock(patch.object(cli, 'anchor', return_value=(self.start, 0)))
        self.clock = mock(patch.object(cli, 'time'))
        self.clock.monotonic.return_value = 0.5

    def test_result_survives_bad_timestamp(self):
        self.response.json.return_value['ts'] = 'bad'
        cli.main()
        self.session.post.assert_called_once()
        self.assertIn('23:59:59.500000', self.output.getvalue())
        self.assertNotIn('[Server response At]', self.output.getvalue())
        self.assertIn('Application Successful', self.output.getvalue())

    def test_next_submission_waits_for_next_day(self):
        # First response arrives 100 ms after target, still before midnight.
        self.anchor.side_effect = [(self.start, 0), (self.start, 0)]
        first = Mock()
        first.json.return_value = {'code': 0, 'data': {'apply_result': 6}}
        self.session.post.side_effect = [first, self.response]
        self.clock.monotonic.side_effect = [0.5, 0.5, 0.6, 86400.5, 86400.5]
        cli.main()
        self.clock.sleep.assert_called_once_with(30)
        self.assertEqual(self.session.post.call_count, 2)
        self.assertIn('Application Successful', self.output.getvalue())

    def test_success_ends_the_loop_even_if_status_would_lag(self):
        cli.main()
        self.session.get.assert_called_once()
        self.session.post.assert_called_once()

    def test_post_timeout_is_not_replayed(self):
        self.session.post.side_effect = cli.http_errors.ReadTimeout()
        self.assertEqual(cli.main(), 1)
        self.session.post.assert_called_once()
        self.assertFalse(self.session.post.call_args[1]['allow_redirects'])
        self.assertIn('outcome unknown', self.output.getvalue())

    def test_invalid_application_response(self):
        self.response.json.side_effect = ValueError('not JSON')
        self.assertEqual(cli.main(), 1)
        self.session.post.assert_called_once()
        self.assertIn('Invalid application response', self.output.getvalue())

    def test_invalid_status_prevents_submission(self):
        self.session.get.return_value.json.side_effect = ValueError('not JSON')
        self.assertEqual(cli.main(), 1)
        self.session.post.assert_not_called()

    def test_status_retries_are_bounded(self):
        self.session.get.side_effect = cli.http_errors.Timeout()
        self.assertEqual(cli.main(), 1)
        self.assertEqual(self.session.get.call_count, 3)
        self.assertEqual(self.clock.sleep.call_args_list, [call(1), call(2)])
        self.session.post.assert_not_called()

    def test_status_recovers_from_transient_failure(self):
        self.session.get.side_effect = [TimeoutError(), self.session.get.return_value]
        cli.main()
        self.assertEqual(self.session.get.call_count, 2)
        self.session.post.assert_called_once()

    def test_only_explicitly_eligible_status_can_submit(self):
        for code in (1, 3, 4, -1, None, 99):
            with self.subTest(code=code), patch.object(cli, 'state', return_value={'code': code}):
                self.assertEqual(cli.main(), None if code == 1 else 1)
        self.anchor.assert_not_called()
        self.session.post.assert_not_called()

    def test_missed_initial_target_waits_until_next_night(self):
        start = self.start + timedelta(milliseconds=800)
        self.anchor.return_value = (start, 0)
        self.clock.monotonic.side_effect = [0, 86399.7, 86399.7]
        cli.main()
        self.clock.sleep.assert_called_once_with(30)
        self.assertIn('2026-01-02 23:59:59.500000', self.output.getvalue())
        self.session.post.assert_called_once()

    def test_late_wakeup_does_not_skip_the_day(self):
        self.clock.monotonic.side_effect = [0.499, 0.502, 0.502]
        cli.main()
        self.clock.sleep.assert_called_once_with(0.0001)
        self.session.post.assert_called_once()

    def test_warmup_session_is_used_only_after_get_finishes(self):
        for busy in (True, False):
            with self.subTest(busy=busy), patch.object(cli.threading, 'Thread') as thread:
                warm = Mock()
                warm.post.return_value = self.response
                self.session.post.reset_mock()
                cli.requests.Session.side_effect = [self.session, warm]
                thread.return_value.is_alive.return_value = busy
                self.anchor.return_value = (self.start - timedelta(seconds=5), 0)
                self.clock.monotonic.side_effect = [0, 5.5, 5.5]
                cli.main()
                self.assertIs(thread.call_args[1]['args'][0], warm)
                thread.return_value.join.assert_not_called()
                self.assertEqual(self.session.post.call_count, int(busy))
                self.assertEqual(warm.post.call_count, int(not busy))
