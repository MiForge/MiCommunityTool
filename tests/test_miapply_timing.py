import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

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

    def test_result_survives_bad_timestamp_and_retry(self):
        start = datetime(2026, 1, 1, 23, 59, 59, tzinfo=timezone.utc)
        response = Mock()
        response.json.return_value = {
            'ts': 'bad', 'code': 0, 'data': {'apply_result': 1}
        }
        with ExitStack() as stack:
            mock = stack.enter_context
            mock(patch.object(cli, 'acquire_termux_wakelock'))
            mock(patch.object(cli, 'get_headers', return_value={}))
            mock(patch.object(cli, 'state', side_effect=[{}, {'code': 1}]))
            mock(patch.object(cli, 'get_ntp', return_value=0))
            mock(patch.object(cli, 'anchor', return_value=(start, 0)))
            mock(patch('builtins.input', return_value='500'))
            output = mock(patch('sys.stdout', new_callable=StringIO))
            session = mock(patch.object(cli.requests, 'Session')).return_value
            session.post.side_effect = [TimeoutError(), response]
            clock = mock(patch.object(cli, 'time'))
            clock.monotonic.side_effect = [0.5, 0.5, 0.75]
            cli.main()
        self.assertEqual(session.post.call_count, 2)
        self.assertIn('23:59:59.750000', output.getvalue())
        self.assertNotIn('[Server response At]', output.getvalue())
        self.assertIn('Application Successful', output.getvalue())
