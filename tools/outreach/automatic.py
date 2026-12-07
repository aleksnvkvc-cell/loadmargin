"""Automatic SMTP sender. Preview by default; --live enables delivery. Linux/macOS."""
import argparse
import datetime as dt
import email
from email.message import EmailMessage
from email.utils import getaddresses, make_msgid, formataddr
import fcntl
import imaplib
import os
from pathlib import Path
import smtplib
import sqlite3
import ssl
import outreach as core


def eligible(r, cfg, today):
    touches = int(r['touches'] or 0)
    if touches >= cfg['max_touches']:
        return False
    if r['status'] in ('new', 'drafted'):
        return touches == 0
    due = core.parse_date(r['next_follow_up'])
    return r['status'] == 'sent' and touches > 0 and due is not None and due <= today


def replies(host, user, password):
    senders = set()
    with imaplib.IMAP4_SSL(host, ssl_context=ssl.create_default_context()) as inbox:
        inbox.login(user, password)
        if inbox.select('INBOX', readonly=True)[0] != 'OK':
            raise core.OutreachError('Inbox unavailable')
        status, data = inbox.search(None, 'ALL')
        if status != 'OK':
            raise core.OutreachError('Inbox search failed')
        for uid in data[0].split():
            status, parts = inbox.fetch(uid, '(BODY.PEEK[HEADER.FIELDS (FROM)])')
            if status != 'OK':
                raise core.OutreachError('Incomplete inbox scan')
            for part in parts:
                if isinstance(part, tuple):
                    msg = email.message_from_bytes(part[1])
                    senders.update(a.lower() for _, a in getaddresses(msg.get_all('From', [])))
    return senders


def run(folder, live=False):
    p = core.paths(str(folder))
    with open(Path(folder) / 'automatic.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise core.OutreachError('Another cycle is running')
        rows, fields = core.read_rows(p)
        cfg = core.load_config(p)
        if not cfg['address'] or not cfg['name']:
            raise core.OutreachError('Set sender name and postal_address')
        if not 1 <= cfg['cap'] <= 50 or cfg['follow_up_days'] < 1 or not 1 <= cfg['max_touches'] <= 2:
            raise core.OutreachError('Limits: cap 1–50, follow_up_days >= 1, max_touches 1–2')
        if len({r['id'] for r in rows}) != len(rows):
            raise core.OutreachError('Duplicate IDs')
        for r in rows:
            if int(r['touches'] or 0) < 0:
                raise core.OutreachError('Invalid touches')
        dnc = core.load_dnc(p) | {r['email'] for r in rows if r['status'] == 'do-not-contact'}
        today = dt.date.today()
        candidates = [r for r in rows if eligible(r, cfg, today) and core.EMAIL_RE.fullmatch(r['email']) and not core.blocked(r['email'], dnc)]
        if not live:
            for r in candidates[:cfg['cap']]:
                core.compose(r, cfg, r['status'] == 'sent')
                print('Preview:', r['id'])
            print('No email sent. Live mode checks inbox and persistent daily limit.')
            return
        required = ('LM_SMTP_HOST', 'LM_SMTP_USER', 'LM_SMTP_PASSWORD', 'LM_IMAP_HOST')
        if any(not os.environ.get(k) for k in required):
            raise core.OutreachError('Set ' + ', '.join(required))
        sender = os.environ['LM_SMTP_USER']
        if not core.EMAIL_RE.fullmatch(sender):
            raise core.OutreachError('SMTP user must be the sending email address')
        seen = replies(os.environ['LM_IMAP_HOST'], os.environ.get('LM_IMAP_USER', sender), os.environ.get('LM_IMAP_PASSWORD', os.environ['LM_SMTP_PASSWORD']))
        for r in rows:
            if r['email'] in seen and r['status'] not in core.CLOSED:
                r.update(status='replied', next_follow_up='')
        core.write_rows(p, rows, fields)
        with sqlite3.connect(Path(folder) / 'automatic.sqlite3') as db:
            db.execute('CREATE TABLE IF NOT EXISTS sends (email TEXT, touch INTEGER, day TEXT, status TEXT, message_id TEXT, PRIMARY KEY(email,touch))')
            used = db.execute('SELECT count(*) FROM sends WHERE day=?', (str(today),)).fetchone()[0]
            used += sum(1 for r in rows if r['last_contacted'] == str(today) and not db.execute('SELECT 1 FROM sends WHERE email=? AND day=?', (r['email'], str(today))).fetchone())
            left = max(0, cfg['cap'] - used)
            if not left:
                print('Daily cap reached')
                return
            with smtplib.SMTP_SSL(os.environ['LM_SMTP_HOST'], int(os.environ.get('LM_SMTP_PORT', '465')), timeout=30, context=ssl.create_default_context()) as smtp:
                smtp.login(sender, os.environ['LM_SMTP_PASSWORD'])
                for r in rows:
                    if not left:
                        break
                    if not eligible(r, cfg, today) or not core.EMAIL_RE.fullmatch(r['email']) or core.blocked(r['email'], dnc):
                        continue
                    touch = int(r['touches'] or 0) + 1
                    if db.execute("SELECT 1 FROM sends WHERE email=? AND (touch=? OR status='pending')", (r['email'], touch)).fetchone():
                        continue
                    key, subject, body = core.compose(r, cfg, touch > 1)
                    msg = EmailMessage()
                    msg['From'] = formataddr((cfg['name'], sender))
                    msg['To'] = r['email']
                    msg['Subject'] = subject
                    msg['Date'] = email.utils.formatdate(localtime=True)
                    msg['Message-ID'] = make_msgid(domain=sender.split('@')[1])
                    msg.set_content(body)
                    db.execute('INSERT INTO sends VALUES (?,?,?,?,?)', (r['email'], touch, str(today), 'pending', msg['Message-ID']))
                    db.commit()
                    smtp.send_message(msg)
                    db.execute("UPDATE sends SET status='accepted' WHERE email=? AND touch=?", (r['email'], touch))
                    db.commit()
                    r.update(status='sent', touches=str(touch), last_subject=subject, template=r['template'] or key, last_contacted=str(today), next_follow_up=str(today + dt.timedelta(days=cfg['follow_up_days'])) if touch < cfg['max_touches'] else '')
                    core.write_rows(p, rows, fields)
                    left -= 1
                    print('SMTP accepted:', r['id'])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--dir', default=core.DEFAULT_DIR)
    ap.add_argument('--live', action='store_true')
    args = ap.parse_args()
    try:
        run(args.dir, args.live)
        return 0
    except (core.OutreachError, OSError, ValueError, smtplib.SMTPException, imaplib.IMAP4.error) as exc:
        print('Stopped:', type(exc).__name__, str(exc))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
