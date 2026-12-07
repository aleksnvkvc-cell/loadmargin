"""Import an official LinkedIn Connections.csv export into the private outreach list."""
import argparse
import csv
import io
from pathlib import Path
import re
import outreach as core


def import_contacts(source, folder):
    text = Path(source).read_text(encoding='utf-8-sig')
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if line.strip().startswith('First Name,Last Name,')), None)
    if start is None:
        raise core.OutreachError('Expected LinkedIn export header: First Name,Last Name,...')
    p = core.paths(str(folder))
    rows, fields = core.read_rows(p)
    fields = list(dict.fromkeys(fields + ['linkedin_url']))
    emails = {r['email'].lower() for r in rows if r['email']}
    urls = {r.get('linkedin_url') for r in rows if r.get('linkedin_url')}
    added = 0
    for item in csv.DictReader(io.StringIO(''.join(lines[start:]))):
        url = (item.get('URL') or '').strip()
        if url and not re.fullmatch(r'https://(?:www\.)?linkedin\.com/in/[A-Za-z0-9_%\-]+/?', url):
            url = ''
        address = (item.get('Email Address') or '').strip().lower()
        if not core.EMAIL_RE.fullmatch(address):
            address = ''
        if not address and not url:
            continue
        if (address and address in emails) or (url and url in urls):
            continue
        row = dict.fromkeys(fields, '')
        row.update(company=(item.get('Company') or '').strip(),
                   contact=' '.join((item.get(k) or '').strip() for k in ('First Name', 'Last Name')).strip(),
                   email=address, source='LinkedIn connections export', linkedin_url=url,
                   status='new', type='carrier')
        # A connection does not establish a carrier/broker role. Do not enroll automatically.
        row['status'] = 'call'
        row['notes'] = 'LinkedIn import: verify relevance, role and campaign before setting new.'
        rows.append(row)
        if address:
            emails.add(address)
        if url:
            urls.add(url)
        added += 1
    core.assign_ids(rows)
    core.write_rows(p, rows, fields)
    print('Imported %d LinkedIn contacts, held for campaign review (status=call).' % added)
    return added


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('csv_file')
    ap.add_argument('--dir', default=core.DEFAULT_DIR)
    args = ap.parse_args()
    try:
        import_contacts(args.csv_file, args.dir)
    except (core.OutreachError, OSError, csv.Error) as exc:
        ap.exit(2, str(exc) + '\n')


if __name__ == '__main__':
    main()
