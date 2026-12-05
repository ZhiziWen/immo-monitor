"""Best-effort public detail enrichment, with explicit failure status and retry."""
import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup


def property_type(text):
    rules = [
        (r'Doppelhaushälfte|semi.detached', 'Semi-detached house'),
        (r'Reihenendhaus|end.terrace', 'End-terrace house'),
        (r'Reihenmittelhaus|mid.terrace', 'Mid-terrace house'),
        (r'Reihenhaus|terraced house', 'Terraced house'),
        (r'Mehrfamilienhaus|multi.family house', 'Multi-family house'),
        (r'Zweifamilienhaus', 'Two-family house'),
        (r'freistehend\w*\s+Einfamilienhaus|detached single.family house', 'Detached single-family house'),
        (r'freistehend\w*\s+(?:Haus|Häuschen)|detached house', 'Detached house'),
        (r'Einfamilienhaus', 'Single-family house (detachment not specified)'),
        (r'Bungalow', 'Bungalow'),
        (r'Maisonette', 'Maisonette apartment'),
        (r'Penthouse', 'Penthouse apartment'),
        (r'Erdgeschosswohnung', 'Ground-floor apartment'),
        (r'Dachgeschosswohnung', 'Attic apartment'),
    ]
    for pattern, label in rules:
        if re.search(pattern, text, re.I):
            return label
    return None


def parse_detail(html, expected_url=None):
    soup = BeautifulSoup(html, 'html.parser')
    for element in soup.select('nav, footer, aside, script:not([type="application/ld+json"]), style'):
        element.decompose()
    main = soup.find('main') or soup.body or soup
    text = main.get_text(' ', strip=True)
    text = re.split(r'Ähnliche (?:Immobilien|Angebote)|Weitere passende Angebote', text, flags=re.I)[0]
    if re.search(r'captcha|verification required|you have been blocked|access denied', text, re.I):
        return {'detail_status': 'blocked'}
    year_values = set(re.findall(r'\b(?:Baujahr|Baujahr laut Energieausweis|Baujahr Gebäude|Baujahr des Gebäudes)\s*[:\-]?\s*(?:ca\.?\s*)?((?:17|18|19|20)\d{2})\b', text, re.I))
    # Structured data is accepted only from a real-estate entity, never arbitrary
    # dates such as datePublished, dateModified or a renovation year.
    def entities(value):
        if isinstance(value, dict):
            yield value
            for key in ('@graph', 'mainEntity'):
                yield from entities(value.get(key))
        elif isinstance(value, list):
            for item in value:
                yield from entities(item)
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or script.get_text())
        except (ValueError, TypeError):
            continue
        for obj in entities(data):
            if not set([obj.get('@type')] if isinstance(obj.get('@type'), str) else obj.get('@type', [])) & {'House', 'Apartment', 'SingleFamilyResidence', 'Residence'}:
                continue
            if expected_url and str(obj.get('url', '')).split('?')[0] != expected_url:
                continue
            value = str(obj.get('yearBuilt', ''))
            if re.fullmatch(r'(?:17|18|19|20)\d{2}', value):
                year_values.add(value)
    heading = soup.find('h1')
    kind = property_type(heading.get_text(' ', strip=True)) if heading else None
    if not kind:
        label = re.search(r'(?:Haustyp|Immobilientyp|Objektart)\s*:?\s*(.{0,100})', text, re.I)
        kind = property_type(label.group(1)) if label else None
    result = {'detail_status': 'checked' if year_values or kind else 'no_supported_fields'}
    if len(year_values) == 1:
        result.update(year_built_display=next(iter(year_values)), year_built_source='Listing detail page')
    elif len(year_values) > 1:
        result['detail_status'] = 'conflicting_years'
    if kind:
        result.update(property_type=kind, property_type_source='Listing detail page')
    return result


def fetch_detail(url):
    from cloud_rental_digest import public_listing_url
    if public_listing_url(url) != url:
        return {'detail_status': 'invalid_url'}
    try:
        # Never follow a redirect to another site or a different listing.
        response = requests.get(url, timeout=10, allow_redirects=False,
                                headers={'User-Agent': 'Mozilla/5.0'})
        if response.status_code in (403, 429):
            return {'detail_status': 'blocked'}
        if response.status_code in (404, 410):
            return {'detail_status': 'unavailable'}
        if response.status_code != 200:
            return {'detail_status': 'http_error'}
        from rental_market_history import parse_market_snapshot
        result = parse_detail(response.text, expected_url=url)
        result.update(parse_market_snapshot(response.text, expected_url=url))
        return result
    except requests.RequestException:
        return {'detail_status': 'fetch_failed'}


def enrich_archive(now=None, fetcher=None, limit=6):
    import rental_archive as archive
    from rental_market_history import initialise, observe_price, observe_check
    now = now or datetime.now(ZoneInfo('Europe/Berlin'))
    fetcher = fetcher or fetch_detail
    data = json.loads(archive.ARCHIVE.read_text())
    candidates = []
    for row in data['listings']:
        initialise(row)
        if not row.get('property_type') or row['property_type'].startswith('Not '):
            kind = property_type(row.get('location', ''))
            if kind:
                row.update(property_type=kind, property_type_source='Earlier verified search record')
        last = row.get('detail_checked_at')
        delay = timedelta(days=1) if row.get('detail_status') in ('checked', 'unavailable') else timedelta(hours=6)
        if not last or now - datetime.fromisoformat(last) >= delay:
            candidates.append(row)
    # Untested listings first, then oldest attempt. Bounded work per cloud run.
    candidates.sort(key=lambda r: (r.get('detail_checked_at', ''), -int(r['first_discovered_date'].replace('-', '')), r['id']))
    attempted = candidates[:limit]
    for row in attempted:
        result = fetcher(row['url'])
        state = result.get('market_status', result['detail_status'])
        observe_check(row, state, now.isoformat(), 'Public listing detail')
        if state == 'active' and result.get('observed_rent_eur'):
            observe_price(row, result['observed_rent_eur'], result.get('observed_area_m2', row['area_m2']),
                          result['observed_rent_basis'], now.isoformat(), 'Public listing detail')
        for field in ('year_built_display', 'year_built_source', 'property_type', 'property_type_source'):
            # Preserve stronger manually verified detail records.
            source = 'year_built_source' if field.startswith('year_') else 'property_type_source'
            if field in result and row.get(source) != 'User-verified listing detail':
                row[field] = result[field]
        row.update(detail_status=result['detail_status'], detail_checked_at=now.isoformat())
        if not str(row.get('year_built_display', '')).isdigit():
            row['year_built_display'] = ('Not found in readable detail content' if result['detail_status'] in ('checked', 'no_supported_fields')
                                         else 'Not verified - detail page unavailable')
    temporary = archive.ARCHIVE.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    temporary.replace(archive.ARCHIVE)
    archive.DOCUMENT.write_text(archive.render_document(data['listings']))
    print(f'Detail enrichment: {len(attempted)} attempted; {sum(r.get("detail_status") == "blocked" for r in attempted)} blocked; {sum(str(r.get("year_built_display", "")).isdigit() for r in data["listings"])} years known.')
    return data['listings']
