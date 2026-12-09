import contextlib
import datetime as dt
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from http.server import ThreadingHTTPServer
sys.path.insert(0, str(Path(__file__).parent))
from server import Studio, Invalid, handler, DEFAULT_BODY, FOLLOWUP


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.app = Studio(self.folder.name)
        self.app.settings({'name':'Alex','address':'Test street 1','cap':20})
        self.cid = self.app.add_contact({'company':'Example Carrier','email':'alex@example.com','name':'Alex'})
        self.campaign = self.app.save_campaign({'name':'Test','subject':'Hello {first}','body':DEFAULT_BODY,'followup':FOLLOWUP,'delay':5})
        self.app.enroll(self.campaign,[self.cid])
        self.env = patch.dict(os.environ, {'LM_SMTP_HOST':'smtp.example.com','LM_SMTP_USER':'sender@example.com','LM_SMTP_PASSWORD':'TEST-ONLY','LM_IMAP_HOST':'imap.example.com'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.inbox_patch = patch.object(self.app,'scan_inbox',return_value=set())
        self.inbox = self.inbox_patch.start()
        self.addCleanup(self.inbox_patch.stop)
        self.smtp_patch = patch('server.smtplib.SMTP_SSL')
        self.smtp = self.smtp_patch.start().return_value.__enter__.return_value
        self.addCleanup(self.smtp_patch.stop)

    def activate(self):
        self.app.enable_sending = True
        self.app.campaign_status(self.campaign,'active')

    def test_default_cannot_send_or_activate(self):
        with self.assertRaises(Invalid):
            self.app.campaign_status(self.campaign,'active')
        self.app.cycle()
        self.inbox.assert_not_called()
        self.smtp.send_message.assert_not_called()

    def test_duplicate_import_keeps_optout(self):
        self.app.contact_status(self.cid,'stop')
        result = self.app.import_csv('company,email\nCarrier,alex@example.com\nSecond,other@example.com\nBad,broken\n')
        self.assertEqual(result,{'added':1,'skipped':2})
        self.assertEqual(next(c for c in self.app.state()['contacts'] if c['id']==self.cid)['status'],'stop')
        with self.assertRaises(Invalid):
            self.app.contact_status(self.cid,'new')

    def test_imported_sent_and_optout_statuses_are_preserved(self):
        result = self.app.import_csv('company,email,status\nFormer,former@example.com,sent\nBlocked,blocked@example.com,do-not-contact\nExisting,alex@example.com,stop\n')
        self.assertEqual(result, {'added': 2, 'skipped': 1})
        statuses = {r['email']: r['status'] for r in self.app.state()['contacts']}
        self.assertEqual(statuses['former@example.com'], 'contacted')
        self.assertEqual(statuses['blocked@example.com'], 'stop')
        self.assertEqual(statuses['alex@example.com'], 'stop')

    def test_enrollment_deduplicates_across_campaigns(self):
        second = self.app.save_campaign({'name':'Second','subject':'Test','body':'Hello'})
        self.assertEqual(self.app.enroll(second,[self.cid,self.cid]),{'added':0})

    def test_template_variable_validation(self):
        with self.assertRaises(Invalid):
            self.app.save_campaign({'name':'Test','subject':'Hi','body':'Hello {unverified_result}'})

    def test_send_once_and_followup_once(self):
        self.activate()
        self.app.cycle()
        self.app.cycle()
        self.assertEqual(self.smtp.send_message.call_count,1)
        with self.app.db() as db:
            db.execute('UPDATE enrollments SET due=?', (dt.date.today().isoformat(),))
        self.app.cycle()
        self.app.cycle()
        self.assertEqual(self.smtp.send_message.call_count,2)
        self.assertEqual(self.app.state()['enrollments'][0]['status'],'complete')

    def test_inbox_reply_stops_followup(self):
        self.activate()
        self.app.cycle()
        self.inbox.return_value={'alex@example.com'}
        with self.app.db() as db:
            db.execute('UPDATE enrollments SET due=?',(dt.date.today().isoformat(),))
        self.app.cycle()
        self.assertEqual(self.smtp.send_message.call_count,1)
        self.assertEqual(self.app.state()['contacts'][0]['status'],'replied')

    def test_inbox_failure_is_fail_closed(self):
        self.activate()
        self.inbox.side_effect=OSError('Offline')
        with self.assertRaises(OSError):
            self.app.cycle()
        self.smtp.send_message.assert_not_called()

    def test_uncertain_delivery_never_retries(self):
        self.activate()
        self.smtp.send_message.side_effect=OSError('Connection lost after DATA')
        with self.assertRaises(OSError):
            self.app.cycle()
        self.smtp.send_message.side_effect=None
        self.app.cycle()
        self.assertEqual(self.smtp.send_message.call_count,1)
        self.assertEqual(self.app.state()['stats']['pending'],1)

    def test_cap_persists_after_restart(self):
        self.app.settings({'name':'Alex','address':'Test 1','cap':1})
        second=self.app.add_contact({'company':'Second','email':'second@example.com'})
        self.app.enroll(self.campaign,[second])
        self.activate()
        self.app.cycle()
        restarted=Studio(self.folder.name,True)
        with patch.object(restarted,'scan_inbox',return_value=set()):
            restarted.cycle()
        self.assertEqual(self.smtp.send_message.call_count,1)

    def test_preview_renders_without_sending(self):
        state=self.app.state()
        draft=self.app.preview(state['campaigns'][0],state['contacts'][0],state['settings'])
        self.assertIn('Hi Alex,',draft['body'])
        self.assertIn('reply "stop"',draft['body'])
        self.assertIn('Test street 1',draft['body'])
        self.smtp.send_message.assert_not_called()

    def test_pause_and_optout_stop_sends(self):
        self.activate()
        self.app.campaign_status(self.campaign,'paused')
        self.app.cycle()
        self.activate()
        self.app.contact_status(self.cid,'stop')
        self.app.cycle()
        self.smtp.send_message.assert_not_called()

    def test_active_sequence_cannot_change(self):
        self.activate()
        with self.assertRaises(Invalid):
            self.app.save_campaign({'id':self.campaign,'name':'Changed','subject':'Hi','body':'Test'})

    def test_http_security_and_state(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),handler(self.app,'secret','http://127.0.0.1:8765'))
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        conn=http.client.HTTPConnection('127.0.0.1',server.server_port)
        try:
            conn.request('GET','/api/state',headers={'Host':'127.0.0.1:8765'})
            response=conn.getresponse()
            self.assertEqual(response.status,200)
            self.assertEqual(json.loads(response.read())['stats']['contacts'],1)
            conn.request('POST','/api/settings',body='{}',headers={'Host':'127.0.0.1:8765','Origin':'https://evil.example','X-Studio-Token':'secret','Content-Type':'application/json'})
            response=conn.getresponse()
            self.assertEqual(response.status,403)
            response.read()
            conn.request('GET','/api/state',headers={'Host':'evil.example'})
            response=conn.getresponse()
            self.assertEqual(response.status,403)
            response.read()
        finally:
            conn.close()
            server.shutdown()
            server.server_close()


if __name__=='__main__':
    unittest.main()
