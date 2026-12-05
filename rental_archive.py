"""Persistent public listing history, independent of email delivery history."""
import json
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
ARCHIVE = ROOT / 'rental_archive.json'
DOCUMENT = ROOT / 'RENTAL_ARCHIVE.md'
FIELDS = ('id', 'category', 'location', 'rooms', 'area_m2', 'cold_rent_eur',
          'cold_rent_per_m2_eur', 'year_built_display', 'energy', 'available',
          'rent_label', 'exact_grettstadt')


def clean_listing(row):
    # Store only public fields and canonical links; no source mail or tokens.
    from cloud_rental_digest import public_listing_url
    url = public_listing_url(row.get('url', ''))
    if not url or urlsplit(url).path.rsplit('/', 1)[-1] != row.get('id'):
        raise ValueError('Archive requires a canonical provider listing ID')
    result = {k: row[k] for k in FIELDS if k in row}
    result['url'] = url
    return result


def escaped(value):
    text = ' '.join(str(value).split())
    for char in ('\\', '`', '*', '_', '[', ']', '<', '>'):
        text = text.replace(char, '\\' + char)
    return text


def render_document(records):
    lines = ['# Grettstadt rental archive', '',
             'Search: Grettstadt +20 km · 4+ rooms · 90+ m².', '',
             f'**{len(records)} recorded listings.** Houses appear before apartments.', '',
             'First discovered is the date this monitor first recorded the listing '
             '(Europe/Berlin), not its publication date. Historical entries use the '
             'earliest saved search record. Listings remain here even if removed by '
             'the provider; current availability has not been rechecked. Different '
             'listing IDs may advertise the same home.', '']
    for category in ('Houses', 'Apartments'):
        subset = [r for r in records if r['category'] == category]
        lines += [f'## {category} ({len(subset)})', '']
        for r in sorted(subset, key=lambda x: (not x.get('exact_grettstadt'),
                                               -int(x['first_discovered_date'].replace('-', '')), x['id'])):
            marker = '🔴 GRETTSTADT · ' if r.get('exact_grettstadt') else ''
            lines += [f"### {marker}{escaped(r.get('location', 'Location not specified'))}", '',
                      f"**First discovered: {r['first_discovered_date']}**", '',
                      f"- Type: {category}",
                      f"- Rooms: {escaped(r.get('rooms', 'Not specified'))} · Living area: {escaped(r.get('area_m2', 'Not specified'))} m²",
                      f"- Rent: €{escaped(r.get('cold_rent_eur', 'Not specified'))}/month ({escaped(r.get('rent_label', 'cold rent'))}) · €{escaped(r.get('cold_rent_per_m2_eur', 'Not specified'))}/m²",
                      f"- Year built: {escaped(r.get('year_built_display', 'Not specified'))}",
                      f"- Energy: {escaped(r.get('energy', 'Not specified'))} · Availability at discovery: {escaped(r.get('available', 'See listing'))}",
                      f"- [Open listing]({r['url']}) · ID: {escaped(r['id'])}", '']
    return '\n'.join(lines) + '\n'


def record_listings(rows, discovered_date, basis='First parsed by cloud monitor'):
    data = json.loads(ARCHIVE.read_text()) if ARCHIVE.exists() else {'schema_version': 1, 'listings': []}
    records = {r['id']: r for r in data['listings']}
    for row in rows:
        cleaned = clean_listing(row)
        # Preserve the first saved details/date across repeats and later changes.
        if cleaned['id'] not in records:
            records[cleaned['id']] = dict(cleaned, first_discovered_date=discovered_date,
                                          discovery_date_basis=basis)
    data['listings'] = sorted(records.values(), key=lambda r: r['id'])
    for path, content in ((ARCHIVE, json.dumps(data, ensure_ascii=False, indent=2) + '\n'),
                          (DOCUMENT, render_document(data['listings']))):
        temporary = path.with_suffix('.tmp')
        temporary.write_text(content)
        temporary.replace(path)
    return len(records)
