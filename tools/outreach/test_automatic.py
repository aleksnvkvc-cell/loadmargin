import contextlib
import datetime as dt
import io
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock
sys.path.insert(0, str(Path(__file__).parent))
import automatic
import outreach as core


class AutomaticTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.paths = core.paths(str(self.folder))
        Path(self.paths['config']).write_text(core.CONFIG_TEMPLATE.replace('postal_address =', 'postal_address = Test address 1'))
        self.row = dict.fromkeys(core.COLUMNS, '')
        self.row.update(id='P001', company='Example', email='lead@example.com', type='carrier', status='new')
        self.save([self.row])
        self.env = patch.dict(os.environ, {'LM_SMTP_HOST': 'smtp.example.com', 'LM_SMTP_USER': 'sender@example.com', 'LM_SMTP_PASSWORD': 'test', 'LM_IMAP_HOST': 'imap.example.com'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.smtp_patch = patch.object(automatic.smtplib, 'SMTP_SSL')
        self.smtp = self.smtp_patch.start().return_value.__enter__.return_value
        self.addCleanup(self.smtp_patch.stop)
        self.replies_patch = patch.object(automatic, 'replies', return_value=set())
        self.inbox = self.replies_patch.start()
        self.addCleanup(self.replies_patch.stop)

    def save(self, rows):
        core.write_rows(self.paths, rows, core.COLUMNS)

    def run_cycle(self, live=True):
        with contextlib.redirect_stdout(io.StringIO()):
            automatic.run(self.folder, live)

    def test_preview_has_no_network_or_send(self):
        self.run_cycle(False)
        self.inbox.assert_not_called()
        self.smtp.send_message.assert_not_called()
        self.assertEqual(core.read_rows(self.paths)[0][0]['status'], 'new')

    def test_send_once_and_schedule_followup(self):
        self.run_cycle()
        self.run_cycle()
        self.assertEqual(self.smtp.send_message.call_count, 1)
        row = core.read_rows(self.paths)[0][0]
        self.assertEqual(row['touches'], '1')
        self.assertEqual(row['next_follow_up'], str(dt.date.today() + dt.timedelta(days=5)))

    def test_inbox_reply_stops_send(self):
        self.inbox.return_value = {'lead@example.com'}
        self.run_cycle()
        self.smtp.send_message.assert_not_called()
        self.assertEqual(core.read_rows(self.paths)[0][0]['status'], 'replied')

    def test_inbox_failure_stops_send(self):
        self.inbox.side_effect = OSError('Unavailable')
        with self.assertRaises(OSError):
            self.run_cycle()
        self.smtp.send_message.assert_not_called()

    def test_unknown_delivery_is_not_retried(self):
        self.smtp.send_message.side_effect = OSError('Disconnected after DATA')
        with self.assertRaises(OSError):
            self.run_cycle()
        self.smtp.send_message.side_effect = None
        self.run_cycle()
        self.assertEqual(self.smtp.send_message.call_count, 1)

    def test_domain_suppression_and_duplicates(self):
        Path(self.paths['dnc']).write_text('@example.com\n')
        self.run_cycle()
        self.smtp.send_message.assert_not_called()
        Path(self.paths['dnc']).write_text('')
        self.save([self.row, dict(self.row, id='P002')])
        self.run_cycle()
        self.assertEqual(self.smtp.send_message.call_count, 1)

    def test_daily_cap_persists_between_runs(self):
        Path(self.paths['config']).write_text(Path(self.paths['config']).read_text().replace('daily_cap = 20', 'daily_cap = 1'))
        self.save([self.row, dict(self.row, id='P002', email='second@example.com')])
        self.run_cycle()
        self.run_cycle()
        self.assertEqual(self.smtp.send_message.call_count, 1)

    def test_one_due_followup_only(self):
        self.row.update(status='sent', touches='1', next_follow_up=str(dt.date.today()))
        self.save([self.row])
        self.run_cycle()
        self.run_cycle()
        self.assertEqual(self.smtp.send_message.call_count, 1)
        row = core.read_rows(self.paths)[0][0]
        self.assertEqual(row['touches'], '2')
        self.assertEqual(row['next_follow_up'], '')


if __name__ == '__main__':
    unittest.main()
