"""Observed asking prices and availability. Never infer a completed lease."""
import re
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup


def timestamp(value):
    # Date-only baseline records deliberately retain date precision.
    return value if 'T' in value else datetime.fromisoformat(value).replace(tzinfo=ZoneInfo('Europe/Berlin')).isoformat()


def order(value):
    return datetime.fromisoformat(timestamp(value)).timestamp()


def initialise(row):
    if 'price_history' not in row:
        row['price_history'] = [{
            'observed_at': row['first_discovered_date'],
            'rent_eur': row['cold_rent_eur'], 'area_m2': row['area_m2'],
            'rent_basis': row.get('rent_label', 'cold rent'),
            'source': 'Initial saved monitor record',
        }]
        row['last_price_observed_at'] = row['first_discovered_date']
        row['last_active_observed_at'] = row['first_discovered_date']
    row.setdefault('availability_history', [])


def observe_price(row, amount, area, basis, observed_at, source):
    initialise(row)
    if Decimal(str(amount)) <= 0 or Decimal(str(area)) <= 0:
        return
    entry = dict(observed_at=observed_at, rent_eur=str(Decimal(str(amount))),
                 area_m2=str(Decimal(str(area))), rent_basis=basis, source=source)
    identity = lambda p: (Decimal(p['rent_eur']), Decimal(p['area_m2']), p['rent_basis'])
    history = row['price_history']
    if entry not in history:
        history.append(entry)
    history.sort(key=lambda p: order(p['observed_at']))
    # Store change points, not duplicate daily quotes or replayed old emails.
    compact = []
    for event in history:
        if not compact or identity(event) != identity(compact[-1]):
            compact.append(event)
    row['price_history'] = compact
    latest = compact[-1]
    previous_latest = row.get('last_price_observed_at', row['first_discovered_date'])
    if order(observed_at) >= order(previous_latest):
        row['last_price_observed_at'] = observed_at
    row['latest_observed_rent_eur'] = latest['rent_eur']
    row['latest_observed_rent_basis'] = latest['rent_basis']
    row['latest_observed_area_m2'] = latest['area_m2']
    # Only update the main price when its comparison basis is still cold rent.
    if latest['rent_basis'] == row.get('rent_label', 'cold rent'):
        row['cold_rent_eur'] = latest['rent_eur']
        row['area_m2'] = latest['area_m2']
        row['cold_rent_per_m2_eur'] = str((Decimal(latest['rent_eur']) / Decimal(latest['area_m2'])).quantize(Decimal('.01')))


def observe_check(row, status, observed_at, source):
    initialise(row)
    # Errors describe the check only, never a disappearance or completed rental.
    event = {'observed_at': observed_at, 'result': status, 'source': source}
    history = row['availability_history']
    # Keep one check per date/result/source, replacing it with the latest time.
    same = [x for x in history if x['observed_at'][:10] == observed_at[:10]
            and x['result'] == status and x['source'] == source]
    if same:
        if order(same[-1]['observed_at']) < order(observed_at):
            history.remove(same[-1]); history.append(event)
    else:
        history.append(event)
    history.sort(key=lambda x: order(x['observed_at']))
    if status == 'active':
        last = row.get('last_active_observed_at', row['first_discovered_date'])
        if order(observed_at) > order(last):
            row['last_active_observed_at'] = observed_at
    row['latest_availability_check'] = history[-1]


def parse_market_snapshot(html, expected_url):
    from cloud_rental_digest import public_listing_url, de_number
    soup = BeautifulSoup(html, 'html.parser')
    canonical = soup.select_one('link[rel="canonical"]')
    if canonical and public_listing_url(canonical.get('href', '')) != expected_url:
        return {'market_status': 'identity_unverified'}
    for element in soup.select('nav, footer, aside, script, style'):
        element.decompose()
    main = soup.find('main') or soup.body or soup
    text = main.get_text('\n', strip=True)
    if re.search(r'captcha|verification required|you have been blocked|access denied', text, re.I):
        return {'market_status': 'blocked'}
    text = re.split(r'Ähnliche (?:Immobilien|Angebote)|Weitere passende Angebote', text, flags=re.I)[0]
    heading = main.find('h1')
    title = heading.get_text(' ', strip=True) if heading else ''
    if re.search(r'(?:Angebot|Anzeige|Immobilie).{0,35}(?:nicht mehr verfügbar|nicht gefunden|deaktiviert)', title, re.I):
        return {'market_status': 'unavailable'}
    if re.search(r'bereits vermietet|(?:Objekt|Immobilie|Wohnung|Haus)\s+(?:ist\s+)?vermietet', title, re.I):
        return {'market_status': 'provider_marked_rented'}
    # Require a rental heading so a generic error/recommendation page cannot
    # become a current quote for the original ID.
    if not re.search(r'\b(?:Miete|mieten|vermieten)\b', title, re.I):
        return {'market_status': 'unreadable'}
    amounts = set()
    for label in re.finditer(r'\b(?:Kaltmiete|Nettokaltmiete)\b', text, re.I):
        after = re.split(r'Warmmiete|Nebenkosten|Heizkosten|Kaution|Stellplatz', text[label.end():label.end()+100], flags=re.I)[0]
        found = re.findall(r'(?<![\d.,])([\d.,]+)\s*€(?!\s*/)', after)
        if found:
            amounts.add(de_number(found[0]))
        else:
            before = re.search(r'(?<![\d.,])([\d.,]+)\s*€\s*$', text[max(0,label.start()-30):label.start()])
            if before:
                amounts.add(de_number(before.group(1)))
    if len(amounts) != 1 or next(iter(amounts)) <= 0:
        return {'market_status': 'price_unverified'}
    result = {'market_status': 'active', 'observed_rent_eur': str(next(iter(amounts))),
              'observed_rent_basis': 'cold rent'}
    area = re.search(r'Wohnfläche\s*(?:ca\.?\s*)?([\d.,]+)\s*m[²2]', text, re.I)
    if not area:
        area = re.search(r'([\d.,]+)\s*m[²2]\s*Wohnfläche', text, re.I)
    if area and de_number(area.group(1)) > 0:
        result['observed_area_m2'] = str(de_number(area.group(1)))
    return result


def history_lines(row, today=None):
    initialise(row)
    today = today or datetime.now(ZoneInfo('Europe/Berlin')).date().isoformat()
    days = max(0, (datetime.fromisoformat(today).date() - datetime.fromisoformat(row['first_discovered_date']).date()).days)
    result = [f'- Time since first discovery: {days} days (not verified days on market)',
              '- Asking-price observations (not completed-lease prices):']
    for p in row['price_history']:
        result.append(f"  - {p['observed_at'][:10]}: €{p['rent_eur']}/month ({p['rent_basis']}); {p['area_m2']} m² · {p['source']}")
    first, last = row['price_history'][0], row['price_history'][-1]
    result.append(f"- Latest recorded quote: €{last['rent_eur']}/month ({last['rent_basis']}); last price observation {row.get('last_price_observed_at', last['observed_at'])[:10]}")
    if len(row['price_history']) > 1:
        if first['rent_basis'] == last['rent_basis'] and Decimal(first['area_m2']) == Decimal(last['area_m2']):
            change = Decimal(last['rent_eur']) - Decimal(first['rent_eur'])
            percent = change / Decimal(first['rent_eur']) * 100
            result.append(f'- Observed quote change: €{change:+.2f}/month ({percent:+.1f}%)')
        else:
            result.append('- Quote basis/area changed: prices are not directly comparable.')
    check = row.get('latest_availability_check')
    result.append(f"- Last observed active: {row['last_active_observed_at'][:10]}")
    if check:
        labels = {'active':'Active offer observed', 'unavailable':'Unavailable/delisted; reason unknown',
                  'provider_marked_rented':'Provider says rented; lease and achieved price unverified'}
        result.append(f"- Availability check: {check['observed_at'][:10]} · {labels.get(check['result'], 'Unknown — check failed: ' + check['result'])}")
    else:
        result.append('- Current availability: not verified since the saved observation.')
    decisive = [x for x in row['availability_history'] if x['result'] in ('active', 'unavailable', 'provider_marked_rented')]
    previous = None
    last_active = row['first_discovered_date']
    for event in decisive:
        if event['result'] == 'active':
            last_active = event['observed_at']
        if event['result'] != previous:
            if event['result'] == 'active':
                result.append(f"- Listing seen active: {event['observed_at'][:10]}" + (' (reappeared under same ID)' if previous else ''))
            else:
                result.append(f"- Disappearance observed between {last_active[:10]} and {event['observed_at'][:10]}; reason / completed lease date unverified.")
            previous = event['result']
    result.append('- Achieved rent / completed lease date: not publicly verified')
    return result
