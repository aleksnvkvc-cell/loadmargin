# Automatic outreach

`automatic.py` sends template emails through an SMTP account and checks an IMAP inbox before every cycle. It needs Python 3.8+ and Linux/macOS. The included systemd scheduler targets Linux. It does not discover or import new prospects automatically; add reviewed recipients to `prospects.csv`. The browser desk's local data and this sender are separate stores: marking a reply or stop in the browser does not update the automatic sender. Use the CLI's `mark` command or the private CSV for this sender.

## Prepare

Use an always-on Linux machine. Place the repository at `/opt/loadmargin` (or change `ExecStart` in the service).

```sh
python3 /opt/loadmargin/tools/outreach/outreach.py --dir "$HOME/.local/share/loadmargin/outreach" init
```

Edit the generated `outreach.ini` to set the sender's real name, postal address and daily cap (1–50). Default: 20 total sends per day, one follow-up after five days. Review `templates.py` and recipients before enabling delivery. Each row must have a unique ID, valid email and verified facts. Initially leave `status=new` and `touches` empty. The sender uses templates, not the optional AI worker.

Create `~/.config/loadmargin/outreach.env`, accessible only to your account (`chmod 600`), containing provider credentials:

```ini
LM_SMTP_HOST=smtp.your-provider.example
LM_SMTP_PORT=465
LM_SMTP_USER=your-sending-address@example.com
LM_SMTP_PASSWORD=your-provider-app-password
LM_IMAP_HOST=imap.your-provider.example
# Optional if the inbox uses separate credentials:
# LM_IMAP_USER=your-sending-address@example.com
# LM_IMAP_PASSWORD=your-provider-app-password
```

Never commit this file or lead data. Only implicit TLS SMTP is supported; STARTTLS port 587 and OAuth-only providers need another adapter. Use the matching receiving inbox, keep replies in INBOX, and ensure replies are delivered there. Every message currently in INBOX is scanned by From header, including read mail; any message from a prospect suppresses sending conservatively, even if unrelated. Archived replies, forwarding and alternate reply addresses are not detected. Inbox failure stops the whole send cycle. Bounce processing and domain authentication checks are not implemented. SMTP acceptance does not confirm delivery.

## Preview, then enable

```sh
python3 /opt/loadmargin/tools/outreach/automatic.py --dir "$HOME/.local/share/loadmargin/outreach"
mkdir -p "$HOME/.config/systemd/user"
cp /opt/loadmargin/tools/outreach/systemd/loadmargin-outreach.* "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now loadmargin-outreach.timer
systemctl --user list-timers loadmargin-outreach.timer
journalctl --user -u loadmargin-outreach.service
```

The timer runs hourly and sends only eligible contacts up to the remaining daily cap. For operation after logout, the machine needs user lingering enabled by its administrator. Disable with:

```sh
systemctl --user disable --now loadmargin-outreach.timer
```

To stop a particular recipient immediately:

```sh
python3 /opt/loadmargin/tools/outreach/outreach.py --dir "$HOME/.local/share/loadmargin/outreach" mark P001 do-not-contact
```

Schedule CSV edits and CLI `mark` operations between cycles; the automatic process locks against other automatic cycles, but the existing manual CLI does not acquire that lock. Stop the timer and any active service before editing data. Daily accounting uses the server's local date; set its timezone to the desired operating timezone.

## Delivery ledger

Keep `automatic.sqlite3` beside the CSV and back it up with the lead data. It persists recipient/touch records and counts first emails and follow-ups against the daily cap across runs. The sender records `pending` **before** SMTP. An ambiguous transport failure keeps that record and blocks future automatic attempts to the address. There is no automatic retry of uncertain delivery. If SMTP accepted a message but CSV persistence failed, the ledger prevents sending that touch again; reconcile the CSV manually using server logs. Do not delete ledger rows to retry without checking delivery first.

Local process locking prevents concurrent automatic cycles. This is a single-machine sender; do not run multiple installations against separate copies of the same campaign. Replies detected in the inbox stop further sends. The template footer asks recipients to reply “stop”; processing a reply marks the lead `replied`, which also prevents future automatic sends. Explicit `do-not-contact` rows and the separate domain/email suppression file are honored across duplicate records.

## Validation

```sh
python3 -m unittest discover -s tools/outreach -p 'test_*.py'
```

Automated tests mock SMTP and IMAP; no live provider delivery has been tested. The scheduler is supplied, not installed or enabled by creating these files.

## LinkedIn contacts

Import your official LinkedIn connections export (including its optional preamble):

```sh
python3 /opt/loadmargin/tools/outreach/import_linkedin.py Connections.csv --dir "$HOME/.local/share/loadmargin/outreach"
```

Names, companies, profile URLs and available email addresses are preserved. Contacts are deduplicated by email and profile URL. They start in `call` status so unrelated contacts are not enrolled in a trucking campaign. Verify the business role (`carrier` or `broker`), campaign and facts, then use `mark P001 new` to enroll a contact with an email. No email address is inferred from a profile. Contacts without an email remain available for manual LinkedIn contact. The sender does not automate LinkedIn invitations, scraping or direct messages. The browser CSV importer is separate; use this importer for the scheduled sender.
