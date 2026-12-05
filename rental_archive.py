"""Persistent public listing history, independent of email delivery history."""
import json
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
ARCHIVE = ROOT / 'rental_archive.json'
DOCUMENT = ROOT / 'RENTAL_ARCHIVE.md'
FIELDS = ('id', 'category', 'location', 'rooms', 'area_m2', 'cold_rent_eur',
          'cold_rent_per_m2_eur', 'year_built_display', 'energy', 'available',
          'rent_label', 'exact_grettstadt', 'property_type', 'property_type_source',
          'year_built_source')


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
    from rental_market_history import history_lines
    lines = ['# Grettstadt rental archive', '',
             'Search: Grettstadt +20 km · 4+ rooms · 90+ m².', '',
             f'**{len(records)} recorded listings.** Houses appear before apartments.', '',
             'First discovered is the date this monitor first recorded the listing '
             '(Europe/Berlin), not its publication date. Historical entries use the '
             'earliest saved search record. Listings remain here even if removed by '
             'the provider. Different listing IDs may advertise the same home.', '',
             'Price histories contain observed asking prices only. First discovery '
             'is not the publication date; removal is not proof of a lease. Failed '
             'or blocked checks leave current availability unknown. Historical '
             'price changes before our first observation cannot be reconstructed. '
             'A relisted home with a new ID is not automatically linked.', '']
    for category in ('Houses', 'Apartments'):
        subset = [r for r in records if r['category'] == category]
        lines += [f'## {category} ({len(subset)})', '']
        for r in sorted(subset, key=lambda x: (not x.get('exact_grettstadt'),
                                               -int(x['first_discovered_date'].replace('-', '')), x['id'])):
            marker = '🔴 GRETTSTADT · ' if r.get('exact_grettstadt') else ''
            lines += [f"### {marker}{escaped(r.get('location', 'Location not specified'))}", '',
                      f"**First discovered: {r['first_discovered_date']}**", '',
                      f"- Type: {escaped(r.get('property_type', 'Not yet verified'))} · Category: {category}",
                      f"- Rooms: {escaped(r.get('rooms', 'Not specified'))} · Living area: {escaped(r.get('area_m2', 'Not specified'))} m²",
                      f"- Rent: €{escaped(r.get('cold_rent_eur', 'Not specified'))}/month ({escaped(r.get('rent_label', 'cold rent'))}) · €{escaped(r.get('cold_rent_per_m2_eur', 'Not specified'))}/m²",
                      f"- Year built: {escaped(r.get('year_built_display', 'Not specified'))}",
                      f"- Sources: year — {escaped(r.get('year_built_source', 'Not yet verified'))}; type — {escaped(r.get('property_type_source', 'Not yet verified'))}",
                      f"- Detail check: {escaped(r.get('detail_status', 'Not yet checked automatically'))}{' · ' + escaped(r['detail_checked_at'][:10]) if r.get('detail_checked_at') else ''}",
                      f"- Energy: {escaped(r.get('energy', 'Not specified'))} · Availability at discovery: {escaped(r.get('available', 'See listing'))}",
                      *history_lines(r),
                      f"- [Open listing]({r['url']}) · ID: {escaped(r['id'])}", '']
    return '\n'.join(lines) + '\n'


def record_listings(rows, discovered_date, basis='First parsed by cloud monitor'):
    from rental_market_history import initialise, observe_price, observe_check
    data = json.loads(ARCHIVE.read_text()) if ARCHIVE.exists() else {'schema_version': 1, 'listings': []}
    records = {r['id']: r for r in data['listings']}
    for saved in records.values():
        initialise(saved)
    for row in rows:
        cleaned = clean_listing(row)
        # Preserve the first saved details/date across repeats and later changes.
        if cleaned['id'] not in records:
            records[cleaned['id']] = dict(cleaned, first_discovered_date=discovered_date,
                                          discovery_date_basis=basis)
        else:
            saved = records[cleaned['id']]
            # Keep first discovery immutable, but let later alerts fill missing
            # details. A sparse repeat must never erase a verified value.
            for field, source in (('year_built_display', 'year_built_source'),
                                  ('property_type', 'property_type_source')):
                old, new = str(saved.get(field, '')), str(cleaned.get(field, ''))
                if new and not new.startswith(('Not ', 'Unknown')) and (not old or old.startswith(('Not ', 'Unknown'))):
                    saved[field] = cleaned[field]
                    saved[source] = cleaned.get(source, 'Provider alert')
        saved = records[cleaned['id']]
        if not row.get('observation_date_unverified'):
            observed_at = row.get('price_observed_at', discovered_date)
            observe_price(saved, cleaned['cold_rent_eur'], cleaned['area_m2'],
                          cleaned.get('rent_label', 'cold rent'), observed_at, 'Provider alert')
            observe_check(saved, 'active', observed_at, 'Provider alert')
    data['listings'] = sorted(records.values(), key=lambda r: r['id'])
    for path, content in ((ARCHIVE, json.dumps(data, ensure_ascii=False, indent=2) + '\n'),
                          (DOCUMENT, render_document(data['listings']))):
        temporary = path.with_suffix('.tmp')
        temporary.write_text(content)
        temporary.replace(path)
    return len(records)
