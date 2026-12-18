"""Read native Immowelt alerts in Gmail and send an English mobile digest.

Only public listing IDs and source-confirmation flags are persisted. Mail bodies,
tracking URLs, management links, mailbox IDs and credentials are never logged.
"""
import argparse
import email
import imaplib
import json
import os
import re
import smtplib
import ssl
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from email.message import EmailMessage
from email.policy import default
from email.utils import format_datetime, make_msgid, parseaddr
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from rental_email_layout import render_mobile_email

ROOT = Path(__file__).resolve().parent
STATE = ROOT / 'seen_cloud_rentals.json'
CONFIG = ROOT / 'rental_digest_config.json'
PUBLIC_ID = re.compile(r'^/expose/([A-Za-z0-9-]+)/?$')
PROVIDER_DOMAINS = ('immowelt.de', 'immowelt.com')


def trusted_host(host):
    return bool(host) and any(host == d or host.endswith('.' + d) for d in PROVIDER_DOMAINS)


def public_listing_url(url):
    parts = urlsplit(url)
    match = PUBLIC_ID.fullmatch(parts.path)
    if parts.scheme == 'https' and trusted_host(parts.hostname) and match:
        return 'https://www.immowelt.de/expose/' + match.group(1)
    return None


def resolve_listing(url):
    """Follow only provider-hosted tracking redirects, never management links."""
    for _ in range(6):
        canonical = public_listing_url(url)
        if canonical:
            return canonical
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or not trusted_host(parsed.hostname):
            return None
        try:
            response = requests.get(url, allow_redirects=False, timeout=15,
                                    headers={'User-Agent': 'Mozilla/5.0'})
        except requests.RequestException:
            return None
        if response.status_code not in (301, 302, 303, 307, 308):
            return None
        url = urljoin(url, response.headers.get('Location', ''))
    return None


def de_number(value):
    return Decimal(value.replace('.', '').replace(',', '.').replace('\xa0', '').strip())


def exact_grettstadt(location):
    clean = re.sub(r'\s*\([^)]*\)\s*$', '', location).strip()
    return bool(re.search(r'(?:^|,)\s*(?:97508\s+)?Grettstadt(?:\s+97508)?$', clean, re.I))


def parse_card(text, url, category, min_rooms=4, min_area=90):
    rooms = re.search(r'(\d+(?:[,.]\d+)?)\s*(?:Zimmer|Zi\.?)(?!\w)', text, re.I)
    area = re.search(r'([\d.,]+)\s*m[²2](?!\w|\s*Grund)', text, re.I)
    # Monthly totals may include /Monat. Keep unit and other rates out.
    rent = re.search(r'(?<![\d.,])(\d[\d.,]*)\s*€(?:\s*/\s*Monat\b)?(?!\s*/)', text, re.I)
    if not rooms or not area or not rent:
        return None
    room_count = float(rooms.group(1).replace(',', '.'))
    space = de_number(area.group(1))
    amount = de_number(rent.group(1))
    if room_count < min_rooms or space < min_area or space <= 0 or amount <= 0:
        return None
    # Address data must come from an address-like postcode/city sequence in the card.
    address = re.search(r'\b(\d{5})\s+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß .-]+?)(?=\s*[|•\n]|$)', text)
    if address:
        location = address.group(2).strip(' ,.-')
    else:
        reverse = re.search(r'([A-ZÄÖÜ][A-Za-zÄÖÜäöüß .-]+?)\s*\((\d{5})\)', text)
        location = reverse.group(1).strip(' ,.-') if reverse else 'Location not specified in alert'
    if len(location) > 100:
        location = 'Location not specified in alert'
    year = re.search(r'\b(?:Baujahr|Bj\.)\s*:?\s*((?:17|18|19|20)\d{2})\b', text, re.I)
    energy = re.search(r'(?:Energieklasse|Energieeffizienzklasse)\s*:?\s*(A\+|[A-H])\b', text, re.I)
    cold = bool(re.search(r'Kaltmiete|Nettokaltmiete', text, re.I))
    from listing_details import property_type
    kind = property_type(text)
    row = {
        'id': PUBLIC_ID.fullmatch(urlsplit(url).path).group(1), 'url': url,
        'category': category, 'location': location, 'rooms': room_count,
        'area_m2': str(space), 'cold_rent_eur': str(amount),
        'cold_rent_per_m2_eur': str((amount / space).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)),
        'year_built_display': year.group(1) if year else 'Not specified in alert',
        'year_built_source': 'Provider alert' if year else 'Not yet verified',
        'property_type': kind or 'Not specified in alert',
        'property_type_source': 'Provider alert' if kind else 'Not yet verified',
        'energy': energy.group(1).upper() if energy else 'Not specified',
        'available': 'See listing', 'notes': '',
        'per_m2_source': 'Calculated from provider alert',
        'rent_label': 'cold rent' if cold else 'advertised rent',
        'per_m2_label': 'Cold rent per m²' if cold else 'Advertised rent per m²',
        'exact_grettstadt': exact_grettstadt(location), 'new_to_monitor': True,
    }
    if not cold:
        row['notes'] = 'The alert does not specify whether this price is cold or warm rent. Confirm costs in the listing.'
    return row


def parse_alert(raw, resolver=resolve_listing):
    msg = email.message_from_bytes(raw, policy=default)
    sender_domain = parseaddr(str(msg.get('From', '')))[1].rsplit('@', 1)[-1].lower()
    if not trusted_host(sender_domain):
        return [], None, False
    parts = []
    for part in msg.walk():
        if part.get_content_type() == 'text/html' and part.get_content_disposition() != 'attachment':
            parts.append(part.get_content())
    soup = BeautifulSoup('\n'.join(parts), 'html.parser')
    text = soup.get_text(' ', strip=True)
    if 'grettstadt' not in (str(msg.get('Subject', '')) + ' ' + text).lower():
        return [], None, False
    # Saved-search service mail is not a property alert. Require the specific
    # app-onboarding heading and CTA, and no price, so ordinary alert footers
    # mentioning the app cannot suppress real (even changed-format) listings.
    if (re.search(r'Verbinde deine Suche mit der App', text, re.I)
            and re.search(r'Jetzt App starten', text, re.I)
            and '€' not in text):
        return [], None, False
    category = 'Houses' if re.search(r'\b(?:Haus|Häuser) zur Miete', text, re.I) else 'Apartments'
    if re.search(r'Suche erfolgreich gespeichert', text, re.I):
        # A confirmation is not a property alert and must never create a listing.
        valid = re.search(r'ab\s*4\s*Zi', text) and re.search(r'ab\s*90\s*m²', text)
        return [], category if valid else None, False
    rows = {}
    parsed_cards = set()
    resolved = {}
    for link in soup.select('a[href]'):
        context = None
        for parent in list(link.parents)[:7]:
            snippets = [parent.get_text('\n', strip=True)] + [im.get('alt', '') for im in parent.select('img[alt]')]
            candidate = '\n'.join(snippets)
            if re.search(r'\d\s*(?:Zimmer|Zi\.)', candidate, re.I) and re.search(r'm[²2]', candidate) and '€' in candidate:
                # Do not combine distinct properties from the whole newsletter.
                hrefs = {a.get('href') for a in parent.select('a[href]')}
                if len(hrefs) <= 5 and len(candidate) < 2500:
                    context = candidate
                    break
        if not context:
            continue
        # Plain non-provider links and footer controls are not followed.
        if not trusted_host(urlsplit(link['href']).hostname):
            continue
        if re.search(r'abmelden|deaktivieren|bearbeiten|einstell|privacy|unsubscribe', link.get_text(' ', strip=True), re.I):
            continue
        href = link['href']
        if href not in resolved:
            resolved[href] = resolver(href)
        url = resolved[href]
        if not url:
            continue
        # Native alerts omit the search's property type. Use an explicit house
        # description in the card when available (including German diminutives).
        card_category = category
        if re.search(r'\b(?:Haus|Häuschen|Häuser|Einfamilienhaus|Zweifamilienhaus|Reihenhaus|Reihenmittelhaus|Reihenendhaus|Doppelhaushälfte|Bungalow)\b', context, re.I):
            card_category = 'Houses'
        # A readable alternative below our limits is a valid, filtered card,
        # not a parser failure. Missing price/area/rooms still fails visibly.
        row = parse_card(context, url, card_category, min_rooms=0, min_area=0)
        if row:
            parsed_cards.add(row['id'])
            if row['rooms'] >= 4 and Decimal(row['area_m2']) >= 90:
                rows[row['id']] = row
    # Any non-confirmation Grettstadt provider alert without readable cards is a
    # visible parsing failure, never a successful "no new properties" result.
    return list(rows.values()), None, not parsed_cards


def fetch_mail():
    found = []
    since = (datetime.now(ZoneInfo('Europe/Berlin')) - timedelta(days=14)).strftime('%d-%b-%Y')
    with imaplib.IMAP4_SSL('imap.gmail.com', 993, timeout=30) as client:
        client.login(os.environ['GMAIL_USER'], os.environ['GMAIL_APP_PASSWORD'])
        status, _ = client.select('INBOX', readonly=True)
        if status != 'OK':
            raise RuntimeError('Monitoring inbox could not be opened')
        status, data = client.search(None, 'SINCE', since, 'OR', 'FROM', '"immowelt.de"', 'FROM', '"immowelt.com"')
        if status != 'OK':
            raise RuntimeError('Monitoring inbox search failed')
        ids = data[0].split()
        if len(ids) > 1000:
            raise RuntimeError('Mailbox result limit exceeded; source coverage is incomplete')
        for message_id in ids:
            status, data = client.fetch(message_id, '(BODY.PEEK[])')
            if status != 'OK':
                raise RuntimeError('A provider message could not be read')
            found.append(next(v[1] for v in data if isinstance(v, tuple)))
    return found


def send_mail(subject, text, html):
    sender = os.environ['GMAIL_USER']
    recipients = [r.strip() for r in os.environ['NOTIFY_EMAIL'].split(',') if r.strip()]
    if not recipients:
        raise RuntimeError('No digest recipients configured')
    message = EmailMessage()
    message['From'], message['To'], message['Subject'] = sender, ', '.join(recipients), subject
    message['Date'] = format_datetime(datetime.now(ZoneInfo('Europe/Berlin')))
    message['Message-ID'] = make_msgid()
    message.set_content(text)
    message.add_alternative(html, subtype='html')
    with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=30, context=ssl.create_default_context()) as smtp:
        smtp.login(sender, os.environ['GMAIL_APP_PASSWORD'])
        if smtp.send_message(message, to_addrs=recipients):
            raise RuntimeError('At least one recipient was refused; state has not advanced')


def delivery_due(state, now):
    local = now.astimezone(ZoneInfo('Europe/Berlin'))
    return local.hour >= 9 and state.get('last_successful_digest_date') != local.date().isoformat()


def update_archive(messages=None, now=None):
    from email.utils import parsedate_to_datetime
    from rental_archive import record_listings
    now = (now or datetime.now(ZoneInfo('Europe/Berlin'))).astimezone(ZoneInfo('Europe/Berlin'))
    rows, failures = [], 0
    for raw in fetch_mail() if messages is None else messages:
        parsed, _, failed = parse_alert(raw)
        # Replayed 14-day emails are dated observations, not live page checks.
        try:
            observed = parsedate_to_datetime(str(email.message_from_bytes(raw, policy=default).get('Date', '')))
            if observed.tzinfo is None:
                observed = observed.replace(tzinfo=ZoneInfo('Europe/Berlin'))
            observed = observed.astimezone(ZoneInfo('Europe/Berlin'))
            if observed > now:
                observed = now
        except (ValueError, TypeError, IndexError):
            observed = None
        if observed:
            for row in parsed:
                row['price_observed_at'] = observed.isoformat()
        else:
            for row in parsed:
                row['observation_date_unverified'] = True
        rows.extend(parsed)
        failures += int(failed)
    total = record_listings(rows, now.date().isoformat())
    print(f'Archive: {total} recorded listings; unparsed alerts: {failures}; no email sent.')
    if failures:
        raise RuntimeError('Archive coverage incomplete: provider alerts could not all be parsed')
    return total


def apply_archived_details(rows):
    from rental_archive import ARCHIVE
    if not ARCHIVE.exists():
        return rows
    records = {r['id']: r for r in json.loads(ARCHIVE.read_text())['listings']}
    for row in rows:
        saved = records.get(row['id'], {})
        for field in ('year_built_display', 'year_built_source', 'property_type', 'property_type_source', 'detail_status', 'detail_checked_at'):
            value = saved.get(field)
            if field == 'year_built_display' and value and not str(row.get(field, '')).isdigit():
                row[field] = value
                continue
            if value and not str(value).startswith(('Not specified', 'Not verified', 'Not yet')):
                row[field] = value
    return rows


def run(send=False, messages=None, now=None, force=False):
    now = (now or datetime.now(ZoneInfo('Europe/Berlin'))).astimezone(ZoneInfo('Europe/Berlin'))
    state = json.loads(STATE.read_text())
    if send and not force and not delivery_due(state, now):
        summary = 'Skipped: before 09:00 Berlin time or the daily digest was already sent successfully.'
        print(summary)
        if os.environ.get('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
                f.write('# Grettstadt cloud digest\n\n' + summary + '\n')
        return None
    seen = set(state['listing_ids'])
    sources = set(state.get('sources_confirmed', []))
    new = {}
    failures = 0
    messages = fetch_mail() if messages is None else messages
    for raw in messages:
        rows, confirmation, failed = parse_alert(raw)
        if confirmation:
            sources.add(confirmation)
        failures += int(failed)
        for row in rows:
            if row['id'] not in seen:
                new[row['id']] = row
    missing = {'Houses', 'Apartments'} - sources
    if missing:
        raise RuntimeError('One or more search subscription confirmations are missing')
    rows = apply_archived_details(list(new.values()))
    exact = sum(r['exact_grettstadt'] for r in rows)
    subject = (f'[Grettstadt Rental] NEW in Grettstadt: {exact} listing(s)' if exact else f'[Grettstadt Rental] Daily digest: {len(rows)} new matching alert listing(s)')
    if not rows:
        subject = '[Grettstadt Rental] Daily update: no new alerts - monitoring checked'
    if failures:
        subject = '[Grettstadt Rental] CHECK REQUIRED - some provider alerts could not be parsed'
    intro = [
        'Daily rental alert digest', f'Generated: {now:%d %B %Y, %H:%M %Z}.',
        'Provider searches: Grettstadt +20 km, 4+ rooms, 90+ m². Houses appear before apartments.',
        f'{len(rows)} previously unsent matching listings from received provider alerts.',
        'Rooms means the German total room count, not the number of bedrooms.',
        'This is a digest of native alert emails received by the monitoring mailbox, not a complete site recrawl. A zero-alert digest does not mean no properties are available.',
        'Construction year and property subtype use the alert, accessible listing details or a saved verified record. Each card names its source; unavailable details remain unverified. Check the listing for current availability and complete costs.',
        'Rent per m² is calculated from the rent and living area stated in the alert. Where cold/warm rent is not stated, the card explicitly labels the price as advertised rent.',
        f'Source emails checked: {len(messages)}. Confirmed feeds: houses and apartments. Unparsed relevant alerts: {failures}.',
    ]
    if failures:
        intro.append('Some alerts could not be converted into cards. Please review Immowelt directly; this run will be marked failed rather than claiming there were no new listings.')
    html = render_mobile_email(rows, intro, now)
    text = '\n\n'.join(intro) + '\n'
    for category in ('Houses', 'Apartments'):
        text += '\n' + category.upper() + '\n'
        for r in sorted((r for r in rows if r['category'] == category), key=lambda r: (not r['exact_grettstadt'], Decimal(r['cold_rent_eur']))):
            text += f"\n{'[GRETTSTADT - NEW] ' if r['exact_grettstadt'] else ''}{r['location']}\nType: {r.get('property_type', 'Not verified')}\nRooms: {r['rooms']:g}; living area: {r['area_m2']} m²; year built: {r['year_built_display']}\nYear source: {r.get('year_built_source', 'Not yet verified')}; type source: {r.get('property_type_source', 'Not yet verified')}\nEUR {r['cold_rent_eur']}/month ({r['rent_label']}); EUR {r['cold_rent_per_m2_eur']}/m²\n{r['url']}\n"
    if send:
        send_mail(subject, text, html)
        updated = {'listing_ids': sorted(seen | set(new)), 'sources_confirmed': sorted(sources),
                   'last_successful_digest_date': now.date().isoformat(),
                   'last_successful_digest_at': now.isoformat()}
        # A partial/diagnostic send must not suppress a later successful retry.
        if failures:
            updated.pop('last_successful_digest_date')
            updated.pop('last_successful_digest_at')
        temporary = STATE.with_suffix('.tmp')
        temporary.write_text(json.dumps(updated, indent=2) + '\n')
        temporary.replace(STATE)
    summary = f'Provider emails: {len(messages)}; new matching listings: {len(rows)}; exact Grettstadt: {exact}; unparsed alerts: {failures}; email submitted: {send}'
    print(summary)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
            f.write('# Grettstadt cloud digest\n\n' + summary + '\n\nCoverage: native provider alerts, not a complete property-site search.\n')
    if failures:
        raise RuntimeError('Relevant provider alerts could not all be parsed')
    return subject, text, html


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--send', action='store_true')
    parser.add_argument('--force', action='store_true', help='Intentionally resend even if today was already delivered')
    parser.add_argument('--archive-only', action='store_true', help='Update public listing history without sending email')
    parser.add_argument('--enrich-details', action='store_true', help='Fill archived details from public listing pages without sending')
    args = parser.parse_args()
    try:
        if args.enrich_details:
            from listing_details import enrich_archive
            enrich_archive()
        elif args.archive_only:
            update_archive()
        else:
            run(send=args.send, force=args.force)
    except Exception as exc:
        # Avoid exception URLs/messages that could contain mailbox or tracking tokens.
        print('Cloud digest failed:', type(exc).__name__)
        raise SystemExit(1)
