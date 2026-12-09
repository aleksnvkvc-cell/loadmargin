#!/usr/bin/env python3
"""LoadMargin Outreach Studio — local campaign manager, Python standard library only."""
import argparse
from contextlib import contextmanager
import csv
import datetime as dt
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, make_msgid
import email
import imaplib
import io
import json
import os
from pathlib import Path
import re
import secrets
import smtplib
import sqlite3
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

STATIC = Path(__file__).parent / 'static'
EMAIL = re.compile(r'^[^@\s,;<>]+@[^@\s,;<>]+\.[A-Za-z]{2,}$')
DEFAULT_SUBJECT = 'Checking a load before you book it'
DEFAULT_BODY = '''Hi {first},

I built LoadMargin to help owner-operators check what a load leaves after loaded and empty miles, fuel and operating costs.

You can try the free calculator here:
https://loadmargin.com/load-calculator.html

If you want a second pair of eyes on a specific load, I offer a one-page Load Check for $49 by email.

{sender}
LoadMargin'''
FOLLOWUP = '''Hi {first},

One short follow-up, and then I'll leave you alone. Here is the free load calculator in case it helps with your next load:
https://loadmargin.com/load-calculator.html

{sender}
LoadMargin'''
TOKENS = {'first', 'company', 'sender'}


class Invalid(ValueError):
    pass


def clean(value, maximum=500):
    return str(value or '').strip()[:maximum]


def validate_template(value):
    unknown = set(re.findall(r'\{([^{}]+)\}', value)) - TOKENS
    if unknown:
        raise Invalid('Unknown template variables: ' + ', '.join(sorted(unknown)))


class Studio:
    def __init__(self, folder, enable_sending=False):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.folder / 'studio.sqlite3'
        self.enable_sending = enable_sending
        self.lock = threading.RLock()
        self.last_check = None
        self.worker_error = None
        with self.db() as db:
            db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), name TEXT, address TEXT, cap INTEGER);
            INSERT OR IGNORE INTO settings VALUES(1,'Aleksandar Novaković','',20);
            CREATE TABLE IF NOT EXISTS contacts (id INTEGER PRIMARY KEY, company TEXT NOT NULL, name TEXT, email TEXT UNIQUE COLLATE NOCASE NOT NULL, source TEXT, notes TEXT, status TEXT DEFAULT 'new', created TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS campaigns (id INTEGER PRIMARY KEY, name TEXT NOT NULL, subject TEXT, body TEXT, followup TEXT, delay INTEGER DEFAULT 5, status TEXT DEFAULT 'draft', created TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS enrollments (id INTEGER PRIMARY KEY, campaign_id INTEGER REFERENCES campaigns(id), contact_id INTEGER REFERENCES contacts(id), step INTEGER DEFAULT 0, due TEXT, status TEXT DEFAULT 'queued', UNIQUE(campaign_id,contact_id));
            CREATE TABLE IF NOT EXISTS sends (id INTEGER PRIMARY KEY, enrollment_id INTEGER, email TEXT, step INTEGER, day TEXT, subject TEXT, body TEXT, message_id TEXT, state TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(enrollment_id,step));
            CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, kind TEXT, message TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
            ''')
        os.chmod(self.path, 0o600)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def event(self, db, kind, message):
        db.execute('INSERT INTO events(kind,message) VALUES(?,?)', (kind, message))

    def connection(self):
        keys = ('LM_SMTP_HOST', 'LM_SMTP_USER', 'LM_SMTP_PASSWORD', 'LM_IMAP_HOST')
        ready = all(os.environ.get(k) for k in keys)
        return {'configured': ready, 'sendingEnabled': self.enable_sending,
                'sender': os.environ.get('LM_SMTP_USER', ''), 'linkedin': False,
                'lastCheck': self.last_check, 'error': self.worker_error}

    def state(self):
        with self.db() as db:
            contacts = [dict(r) for r in db.execute('SELECT * FROM contacts ORDER BY id DESC')]
            campaigns = [dict(r) for r in db.execute('''SELECT c.*, (SELECT count(*) FROM enrollments e WHERE e.campaign_id=c.id) AS enrolled FROM campaigns c ORDER BY id DESC''')]
            today = dt.date.today().isoformat()
            stats = {'contacts': len(contacts), 'sentToday': db.execute("SELECT count(*) FROM sends WHERE day=? AND state='accepted'", (today,)).fetchone()[0],
                     'sent': db.execute("SELECT count(*) FROM sends WHERE state='accepted'").fetchone()[0],
                     'replied': sum(r['status'] == 'replied' for r in contacts),
                     'pending': db.execute("SELECT count(*) FROM sends WHERE state='pending'").fetchone()[0]}
            return {'contacts': contacts, 'campaigns': campaigns, 'stats': stats,
                    'settings': dict(db.execute('SELECT * FROM settings').fetchone()),
                    'events': [dict(r) for r in db.execute('SELECT * FROM events ORDER BY id DESC LIMIT 100')],
                    'enrollments': [dict(r) for r in db.execute('SELECT * FROM enrollments')],
                    'connection': self.connection(), 'defaults': {'subject': DEFAULT_SUBJECT, 'body': DEFAULT_BODY, 'followup': FOLLOWUP}}

    def add_contact(self, data):
        address = clean(data.get('email')).lower()
        company = clean(data.get('company'), 200)
        if not EMAIL.fullmatch(address) or not company:
            raise Invalid('A company and valid email address are required.')
        with self.lock, self.db() as db:
            try:
                cursor = db.execute('INSERT INTO contacts(company,name,email,source,notes) VALUES(?,?,?,?,?)',
                                    (company, clean(data.get('name'), 200), address, clean(data.get('source')), clean(data.get('notes'), 4000)))
            except sqlite3.IntegrityError:
                raise Invalid('This email address already exists. Existing opt-outs are preserved.')
            self.event(db, 'contact', 'Added ' + company)
            return cursor.lastrowid

    def import_csv(self, text):
        rows = list(csv.DictReader(io.StringIO(text.lstrip('\ufeff'))))
        if len(rows) > 10000:
            raise Invalid('Import up to 10,000 rows at a time.')
        added = 0
        for row in rows:
            row = {str(k).strip().lower().replace(' ', '_'): v for k, v in row.items() if k}
            values = {'company': row.get('company') or row.get('legal_name'), 'email': row.get('email') or row.get('email_address'),
                      'name': row.get('name') or row.get('contact'), 'source': row.get('source') or 'CSV import', 'notes': row.get('notes')}
            try:
                cid = self.add_contact(values)
                imported_status = {'sent': 'contacted', 'do-not-contact': 'stop'}.get(row.get('status'), row.get('status'))
                if imported_status in ('contacted', 'replied', 'won', 'lost', 'stop'):
                    self.contact_status(cid, imported_status)
                added += 1
            except Invalid:
                if row.get('status') in ('stop', 'do-not-contact'):
                    with self.db() as db:
                        existing = db.execute('SELECT id FROM contacts WHERE email=?', (clean(values['email']).lower(),)).fetchone()
                    if existing:
                        self.contact_status(existing['id'], 'stop')
        return {'added': added, 'skipped': len(rows) - added}

    def save_campaign(self, data):
        name, subject, body = clean(data.get('name'), 200), clean(data.get('subject'), 200), clean(data.get('body'), 12000)
        followup = clean(data.get('followup'), 12000)
        if not name or not subject or not body or '\r' in subject or '\n' in subject:
            raise Invalid('Campaign name, a single-line subject and message are required.')
        for item in (subject, body, followup):
            validate_template(item)
        delay = int(data.get('delay', 5))
        if not 1 <= delay <= 30:
            raise Invalid('Follow-up delay must be between 1 and 30 days.')
        with self.lock, self.db() as db:
            cid = data.get('id')
            if cid:
                current = db.execute('SELECT status FROM campaigns WHERE id=?', (cid,)).fetchone()
                if not current:
                    raise Invalid('Campaign not found.')
                if current['status'] == 'active':
                    raise Invalid('Pause the campaign before editing.')
                db.execute('UPDATE campaigns SET name=?,subject=?,body=?,followup=?,delay=? WHERE id=?', (name, subject, body, followup, delay, cid))
            else:
                cid = db.execute('INSERT INTO campaigns(name,subject,body,followup,delay) VALUES(?,?,?,?,?)', (name, subject, body, followup, delay)).lastrowid
            self.event(db, 'campaign', 'Saved campaign: ' + name)
            return cid

    def enroll(self, cid, ids):
        with self.lock, self.db() as db:
            if not db.execute('SELECT id FROM campaigns WHERE id=?', (cid,)).fetchone():
                raise Invalid('Campaign not found.')
            added = 0
            for contact_id in set(map(int, ids)):
                contact = db.execute('SELECT * FROM contacts WHERE id=?', (contact_id,)).fetchone()
                if not contact or contact['status'] != 'new':
                    continue
                if db.execute("SELECT 1 FROM enrollments WHERE contact_id=? AND status IN ('queued','waiting','complete','uncertain')", (contact_id,)).fetchone():
                    continue
                added += db.execute('INSERT OR IGNORE INTO enrollments(campaign_id,contact_id) VALUES(?,?)', (cid, contact_id)).rowcount
            self.event(db, 'campaign', 'Enrolled %d contacts in campaign %s' % (added, cid))
            return {'added': added}

    def contact_status(self, cid, status):
        if status not in ('new', 'contacted', 'replied', 'won', 'lost', 'stop'):
            raise Invalid('Invalid contact status.')
        with self.lock, self.db() as db:
            row = db.execute('SELECT status FROM contacts WHERE id=?', (cid,)).fetchone()
            if not row:
                raise Invalid('Contact not found.')
            if row['status'] == 'stop' and status != 'stop':
                raise Invalid('An opt-out cannot be reset from this workspace.')
            db.execute('UPDATE contacts SET status=? WHERE id=?', (status, cid))
            if status != 'new':
                db.execute("UPDATE enrollments SET status='stopped' WHERE contact_id=? AND status IN ('queued','waiting')", (cid,))
            self.event(db, 'contact', 'Contact %s marked %s' % (cid, status))

    def campaign_status(self, cid, status):
        if status not in ('active', 'paused'):
            raise Invalid('Invalid campaign status.')
        with self.lock, self.db() as db:
            if not db.execute('SELECT id FROM campaigns WHERE id=?', (cid,)).fetchone():
                raise Invalid('Campaign not found.')
            if status == 'active':
                settings = db.execute('SELECT * FROM settings').fetchone()
                if not self.enable_sending or not self.connection()['configured']:
                    raise Invalid('Sending is disabled. Configure SMTP and IMAP, then restart with --enable-sending.')
                if not settings['address']:
                    raise Invalid('Add your postal address in Settings before activation.')
                if not db.execute('SELECT 1 FROM enrollments WHERE campaign_id=?', (cid,)).fetchone():
                    raise Invalid('Enroll contacts before activation.')
            db.execute('UPDATE campaigns SET status=? WHERE id=?', (status, cid))
            self.event(db, 'campaign', 'Campaign %s %s' % (cid, status))

    def settings(self, data):
        cap = int(data.get('cap', 20))
        name, address = clean(data.get('name'), 200), clean(data.get('address'), 1000)
        if not name or not 1 <= cap <= 50:
            raise Invalid('Sender name and a daily cap between 1 and 50 are required.')
        with self.lock, self.db() as db:
            db.execute('UPDATE settings SET name=?,address=?,cap=? WHERE id=1', (name, address, cap))
            if not address:
                db.execute("UPDATE campaigns SET status='paused' WHERE status='active'")
            self.event(db, 'settings', 'Sender settings updated')

    def preview(self, campaign, contact, settings, followup=False):
        values = {'first': (contact['name'] or '').split(' ')[0] or 'there', 'company': contact['company'], 'sender': settings['name']}
        def fill(text):
            for key, value in values.items():
                text = text.replace('{' + key + '}', value)
            return text
        body = fill(campaign['followup'] if followup else campaign['body'])
        body += '\n\n--\nIf you would rather not hear from me, reply "stop" and I will not email again.\n' + (settings['address'] or '[ADD POSTAL ADDRESS IN SETTINGS]')
        return {'to': contact['email'], 'subject': ('Following up: ' if followup else '') + fill(campaign['subject']), 'body': body}

    def scan_inbox(self):
        senders = set()
        with imaplib.IMAP4_SSL(os.environ['LM_IMAP_HOST'], ssl_context=ssl.create_default_context(), timeout=30) as inbox:
            inbox.login(os.environ.get('LM_IMAP_USER', os.environ['LM_SMTP_USER']), os.environ.get('LM_IMAP_PASSWORD', os.environ['LM_SMTP_PASSWORD']))
            if inbox.select('INBOX', readonly=True)[0] != 'OK':
                raise Invalid('Cannot read inbox; sending stopped.')
            status, result = inbox.search(None, 'ALL')
            if status != 'OK':
                raise Invalid('Inbox scan failed; sending stopped.')
            for mid in result[0].split():
                status, parts = inbox.fetch(mid, '(BODY.PEEK[HEADER.FIELDS (FROM)])')
                if status != 'OK':
                    raise Invalid('Inbox scan incomplete; sending stopped.')
                for part in parts:
                    if isinstance(part, tuple):
                        msg = email.message_from_bytes(part[1])
                        senders.update(addr.lower() for _, addr in getaddresses(msg.get_all('From', [])))
        return senders

    def cycle(self):
        if not self.enable_sending or not self.connection()['configured']:
            return
        # Serialize dispatch and API mutations, including pause and opt-out requests.
        with self.lock, self.db() as db:
            if not db.execute("SELECT 1 FROM campaigns WHERE status='active'").fetchone():
                return
            settings = dict(db.execute('SELECT * FROM settings').fetchone())
            if not settings['address']:
                return
            senders = self.scan_inbox()  # failure aborts the entire cycle
            for address in senders:
                db.execute("UPDATE contacts SET status='replied' WHERE email=? AND status IN ('new','contacted')", (address,))
                db.execute("UPDATE enrollments SET status='stopped' WHERE contact_id IN (SELECT id FROM contacts WHERE email=?) AND status IN ('queued','waiting')", (address,))
            db.commit()
            today = dt.date.today().isoformat()
            used = db.execute('SELECT count(*) FROM sends WHERE day=?', (today,)).fetchone()[0]
            left = max(0, settings['cap'] - used)
            if not left:
                return
            candidates = db.execute("""SELECT e.* FROM enrollments e JOIN campaigns c ON c.id=e.campaign_id JOIN contacts p ON p.id=e.contact_id WHERE c.status='active' AND p.status IN ('new','contacted') AND (e.status='queued' OR (e.status='waiting' AND e.due<=?)) ORDER BY e.id LIMIT ?""", (today, left)).fetchall()
            if not candidates:
                return
            sender = os.environ['LM_SMTP_USER']
            if not EMAIL.fullmatch(sender):
                raise Invalid('SMTP username must be the sending email address.')
            with smtplib.SMTP_SSL(os.environ['LM_SMTP_HOST'], int(os.environ.get('LM_SMTP_PORT', '465')), context=ssl.create_default_context(), timeout=30) as smtp:
                smtp.login(sender, os.environ['LM_SMTP_PASSWORD'])
                for enrollment in candidates:
                    e = dict(enrollment)
                    campaign = dict(db.execute('SELECT * FROM campaigns WHERE id=?', (e['campaign_id'],)).fetchone())
                    contact = dict(db.execute('SELECT * FROM contacts WHERE id=?', (e['contact_id'],)).fetchone())
                    step = e['step'] + 1
                    if step > 2 or db.execute("SELECT 1 FROM sends WHERE email=? AND state='pending'", (contact['email'],)).fetchone():
                        continue
                    draft = self.preview(campaign, contact, settings, step == 2)
                    msg = EmailMessage()
                    msg['From'], msg['To'] = formataddr((settings['name'], sender)), contact['email']
                    msg['Subject'], msg['Message-ID'] = draft['subject'], make_msgid(domain=sender.split('@')[1])
                    msg['Date'] = email.utils.formatdate(localtime=True)
                    msg.set_content(draft['body'])
                    db.execute('INSERT INTO sends(enrollment_id,email,step,day,subject,body,message_id,state) VALUES(?,?,?,?,?,?,?,?)', (e['id'], contact['email'], step, today, draft['subject'], draft['body'], msg['Message-ID'], 'pending'))
                    db.execute("UPDATE enrollments SET status='uncertain' WHERE id=?", (e['id'],))
                    db.commit()  # crash or ambiguous SMTP failure never triggers automatic retry
                    smtp.send_message(msg)
                    status = 'waiting' if step == 1 and campaign['followup'] else 'complete'
                    due = (dt.date.today() + dt.timedelta(days=campaign['delay'])).isoformat() if status == 'waiting' else None
                    db.execute("UPDATE contacts SET status='contacted' WHERE id=?", (contact['id'],))
                    db.execute("UPDATE sends SET state='accepted' WHERE enrollment_id=? AND step=?", (e['id'], step))
                    db.execute('UPDATE enrollments SET step=?,status=?,due=? WHERE id=?', (step, status, due, e['id']))
                    self.event(db, 'send', 'SMTP accepted message to ' + contact['company'])
                    db.commit()

    def worker(self, stop):
        while not stop.is_set():
            try:
                self.cycle()
                self.worker_error = None
            except Exception as exc:
                # Do not return provider responses or credentials to the browser.
                self.worker_error = 'Send cycle stopped (%s). Review your provider and connection settings.' % type(exc).__name__
                with self.db() as db:
                    self.event(db, 'error', self.worker_error)
            self.last_check = dt.datetime.now(dt.timezone.utc).isoformat()
            stop.wait(300)


def handler(studio, token, origin):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, data, status=200, content_type='application/json'):
            raw = json.dumps(data).encode() if content_type == 'application/json' else data
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(raw)

        def authorized_host(self):
            return self.headers.get('Host') == urlparse(origin).netloc

        def do_GET(self):
            if not self.authorized_host():
                return self.reply({'error': 'Invalid host'}, 403)
            path = urlparse(self.path).path
            if path == '/api/state':
                return self.reply(dict(studio.state(), token=token))
            if path == '/api/export':
                buffer = io.StringIO()
                columns = ['company', 'name', 'email', 'source', 'notes', 'status']
                writer = csv.DictWriter(buffer, columns, extrasaction='ignore')
                writer.writeheader()
                for row in studio.state()['contacts']:
                    safe = {k: ("'" + str(row[k]) if re.match(r'^[\s]*[=+@-]', str(row[k])) else row[k]) for k in columns}
                    writer.writerow(safe)
                return self.reply(buffer.getvalue().encode(), content_type='text/csv; charset=utf-8')
            files = {'/': ('index.html', 'text/html; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8'), '/style.css': ('style.css', 'text/css; charset=utf-8')}
            if path not in files:
                return self.reply({'error': 'Not found'}, 404)
            name, mime = files[path]
            self.reply((STATIC / name).read_bytes(), content_type=mime)

        def do_POST(self):
            if not self.authorized_host() or self.headers.get('Origin') != origin or not secrets.compare_digest(self.headers.get('X-Studio-Token', ''), token):
                return self.reply({'error': 'Request denied. Reload this workspace.'}, 403)
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 2_000_000:
                    return self.reply({'error': 'Request must be between 1 byte and 2 MB.'}, 413)
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise Invalid('Expected a JSON object.')
                path = urlparse(self.path).path
                result = {}
                if path == '/api/contacts':
                    result = {'id': studio.add_contact(data)}
                elif path == '/api/import':
                    result = studio.import_csv(data.get('csv', ''))
                elif path == '/api/contact/status':
                    studio.contact_status(int(data['id']), data['status'])
                elif path == '/api/campaigns':
                    result = {'id': studio.save_campaign(data)}
                elif path == '/api/enroll':
                    result = studio.enroll(int(data['campaign_id']), data['contact_ids'])
                elif path == '/api/campaign/status':
                    studio.campaign_status(int(data['id']), data['status'])
                elif path == '/api/settings':
                    studio.settings(data)
                else:
                    return self.reply({'error': 'Not found'}, 404)
                self.reply(result)
            except (ValueError, TypeError, KeyError) as exc:
                self.reply({'error': str(exc)}, 400)
            except Exception:
                self.reply({'error': 'Could not complete the operation. No success was confirmed.'}, 500)
    return Handler


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-dir', default=str(Path.home() / '.local/share/loadmargin-studio'))
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--enable-sending', action='store_true')
    ap.add_argument('--open-browser', action='store_true', help='Open the local workspace in your default browser')
    args = ap.parse_args()
    if not 1024 <= args.port <= 65535:
        ap.error('Use a port between 1024 and 65535.')
    studio = Studio(args.data_dir, args.enable_sending)
    origin = 'http://127.0.0.1:%d' % args.port
    server = ThreadingHTTPServer(('127.0.0.1', args.port), handler(studio, secrets.token_urlsafe(32), origin))
    stop = threading.Event()
    threading.Thread(target=studio.worker, args=(stop,), daemon=True).start()
    print('LoadMargin Outreach Studio: ' + origin, flush=True)
    print('Sending is ' + ('enabled when configured and a campaign is active.' if args.enable_sending else 'disabled. Preview and organize campaigns safely.'), flush=True)
    if args.open_browser:
        import webbrowser
        webbrowser.open(origin)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == '__main__':
    main()
