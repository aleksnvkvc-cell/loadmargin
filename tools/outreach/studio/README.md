# LoadMargin Outreach Studio

An English-language, local campaign manager with a shared SQLite database, responsive dashboard, CSV contacts, a sequence builder, personalized previews, a pipeline and a factual activity log. Python 3.10+ is required. No Python packages or JavaScript build step are needed.

## Start on your computer

From the repository root:

```sh
python3 tools/outreach/studio/server.py
```

On Windows, install Python 3.10+ from its official distribution and double-click `start.cmd`, or run:

```powershell
py -3 tools/outreach/studio/server.py
```

Open **http://127.0.0.1:8765** on the same computer. Keep the terminal open while using Studio. The app binds only to loopback and validates Host, Origin and a per-process write token. It is intended for one trusted local user; it is not a hosted multi-user product. Do not expose it through a public proxy.

All application screens, status messages, templates and documentation are in English. The application starts with real zero counts; it contains no seeded contacts or fabricated analytics. The example contact in message preview is explicitly labeled as sample data.

## Workflow

1. Add contacts manually or import a UTF-8 CSV with `company,name,email,source,notes` headers. `legal_name`, `email_address` and `contact` aliases are accepted. Imports deduplicate email addresses; exported `stop`, `replied`, `won` and `lost` statuses are preserved. Imported opt-outs also suppress an existing duplicate address. The CSV importer does not search for prospects or verify deliverability.
2. Create a campaign. Edit the first message, optional single follow-up and a delay of 1–30 days. Use `{first}`, `{company}` and `{sender}`. Unknown placeholders are rejected. Preview with a real contact or the clearly labeled fictional sample. An opt-out footer and sender address are added automatically.
3. Select contacts, select a draft/paused campaign and enroll them. An address can belong to only one ongoing or completed sequence, preventing repeat campaigns from silently recontacting the same person. Replied, won, lost and opted-out contacts cannot be enrolled.
4. Complete sender name, postal address and the shared daily limit (1–50) in Settings.
5. Configure email and enable the worker only when you are ready. Review a campaign and activate it. An active sequence cannot be edited until paused.
6. Track replies, mark outcomes and preserve opt-outs. Removing the sender postal address pauses active campaigns. Sending metrics mean SMTP acceptance, not final delivery or opens.

## Email provider configuration

The Gmail connector in ChatGPT and this local app have separate authorization. This app uses SMTP with implicit TLS (usually port 465) and an IMAP inbox. OAuth-only accounts and STARTTLS-only SMTP endpoints are not supported by this version. Use credentials that your provider permits for those protocols.

Set these environment variables on the host, without committing them:

```text
LM_SMTP_HOST=your-provider-smtp-host
LM_SMTP_PORT=465
LM_SMTP_USER=your-sending-address@example.com
LM_SMTP_PASSWORD=your-provider-credential
LM_IMAP_HOST=your-provider-imap-host
LM_IMAP_USER=your-inbox-address@example.com
LM_IMAP_PASSWORD=your-inbox-credential
```

The last two variables are optional if the same username/password work for both services. Credentials stay in the process environment and are not stored in the database or returned to the browser. The UI only shows whether the required variables are present; it does not claim that provider authentication has been tested.

Restart with:

```sh
python3 tools/outreach/studio/server.py --enable-sending
```

No campaign is enabled automatically by this flag. Campaign activation also requires enrolled contacts and a postal address. If a previously active campaign is in the database, restarting with this flag resumes it; pause campaigns before restarting if that is not intended. The background worker checks every five minutes while the process and machine are running. This is not a cloud scheduler. Stopping the process stops sends. There is no live provider delivery validation included in the automated tests.

## Reply handling and reliability

Before a send cycle the worker scans every From header in INBOX, including read messages. Any message from a prospect stops that contact's sequence conservatively, even if unrelated. Archived messages, replies from other addresses and forwarded messages might not match. Mark these contacts manually. Replying “stop” is treated as a reply and stops further sending; marking **Do not contact** creates a permanent opt-out in this workspace. Bounce handling, thread matching and one-click unsubscribe are not implemented.

The SQLite send ledger records each attempt before SMTP. Unknown delivery leaves an `uncertain` enrollment and `pending` attempt; it is never retried automatically. Review provider logs before manually reconciling uncertain records. The daily cap counts accepted and uncertain attempts across all campaigns and survives restarts. SMTP acceptance is not confirmation of delivery. An interrupted accepted send may require manual database reconciliation; do not delete records merely to retry.

The worker and mutations are serialized. A pause/opt-out requested during a cycle takes effect after the in-progress cycle returns; do not treat the UI as an emergency recall of an already dispatched message. Stop the process to prevent further sends immediately. Only run one Studio process per data directory.

## Private data and backup

Data defaults to `~/.local/share/loadmargin-studio/studio.sqlite3`, outside the public repository. Use `--data-dir /your/private/folder` to change it. The database holds contacts, campaigns, outcomes, message bodies, the send ledger and the last 100 displayed activity events (all events remain stored). Stop Studio before copying the database for a consistent full backup. CSV export is only a contact export, not a full campaign backup. CSV formula prefixes are neutralized on export.

The older `outreach.html` desk and `outreach.py` CSV helper keep their own stores. Studio replaces that split for its own operations but does not automatically migrate them. Import exported contacts if needed; verify suppression statuses before activating any campaign. LinkedIn direct messages, LinkedIn API integration, cloud Gmail OAuth, AI drafting and automatic lead discovery are not implemented in this release. There are no billable external dependencies.

## Tests

```sh
python3 -m unittest discover -s tools/outreach/studio -p 'test_*.py'
python3 -m unittest discover -s tools/outreach -p 'test_*.py'
node --check tools/outreach/studio/static/app.js
```

Tests cover the send cap across restarts, opt-outs, duplicate enrollment, reply suppression, a single follow-up, fail-closed inbox checks, uncertain delivery, message previews and local HTTP request security. SMTP and IMAP are mocked; tests do not send real emails.


Optional UI integration test (requires Node.js and the `jsdom` development dependency): install `jsdom` in a scratch development directory, start a fresh Studio instance with sending disabled, and run `test_ui.cjs` with that directory on `NODE_PATH`. It checks the actual API and DOM workflow, including HTML injection escaping and activation gates. It does not validate browser layout, CSS rendering or mobile screenshots. Visual testing was unavailable in the implementation environment; no live SMTP/IMAP send was performed.
