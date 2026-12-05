"""Single-column rental email layout; no wide data tables or remote assets."""
from decimal import Decimal
from html import escape


def rental_card(row):
    exact = row['exact_grettstadt']
    border = '#b91c1c' if exact else '#dce3e7'
    background = '#fff1f2' if exact else '#ffffff'
    badge = ''
    if exact:
        label = 'GRETTSTADT - NEW TO MONITOR' if row['new_to_monitor'] else 'GRETTSTADT'
        badge = f'<p style="margin:0 0 10px;color:#991b1b;font-size:13px;font-weight:bold">{label}</p>'
    per_m2 = f'€{Decimal(row["cold_rent_per_m2_eur"]):.2f}/m²'
    if row['per_m2_source'].startswith('Calculated'):
        per_m2 += ' (calculated)'
    note = ''
    if row['notes']:
        note = '<p style="margin:12px 0;padding:10px;background:#fff7dc;font-size:14px;line-height:21px">' + escape(row['notes']) + '</p>'
    return (
        f'<div class="rental-card" style="box-sizing:border-box;margin:0 0 16px;padding:18px;border:1px solid {border};border-left:5px solid {border};border-radius:12px;background:{background};overflow-wrap:anywhere">'
        + badge
        + '<h3 style="font-size:18px;line-height:26px;margin:0 0 12px;color:#142d3a">' + escape(row['location']) + '</h3>'
        + '<p style="margin:6px 0;font-size:16px;line-height:25px">Property type: <strong>' + escape(row.get('property_type', 'Not yet verified')) + '</strong></p>'
        + f'<p style="margin:0 0 12px;font-size:25px;line-height:32px;font-weight:bold;color:#102b3a">€{Decimal(row["cold_rent_eur"]):,.2f}<span style="font-size:14px;font-weight:normal"> / month {escape(row.get("rent_label", "cold rent"))}</span></p>'
        + f'<p style="margin:6px 0;font-size:16px;line-height:25px">Rooms: <strong>{row["rooms"]:g}</strong> &nbsp;·&nbsp; Living area: <strong>{Decimal(row["area_m2"]):g} m²</strong></p>'
        + '<p style="margin:6px 0;font-size:16px;line-height:25px">Year built: <strong>' + escape(row['year_built_display']) + '</strong></p>'
        + '<p style="margin:6px 0;font-size:12px;line-height:18px;color:#526b77">Year source: ' + escape(row.get('year_built_source', 'Earlier verified search record')) + '; type source: ' + escape(row.get('property_type_source', 'Not yet verified')) + '</p>'
        + ('<p style="margin:6px 0;font-size:12px;line-height:18px;color:#526b77">Detail check: ' + escape(row['detail_status']) + '</p>' if row.get('detail_status') else '')
        + '<p style="margin:6px 0;font-size:16px;line-height:25px">' + escape(row.get('per_m2_label', 'Cold rent per m²')) + ': <strong>' + escape(per_m2) + '</strong></p>'
        + '<p style="margin:6px 0;font-size:16px;line-height:25px">Energy rating: <strong>' + escape(row['energy']) + '</strong></p>'
        + '<p style="margin:6px 0 14px;font-size:16px;line-height:25px">Available: <strong>' + escape(row['available']) + '</strong></p>'
        + note
        + '<a href="' + escape(row['url'], quote=True) + '" style="display:block;padding:13px 10px;border-radius:8px;background:#155e75;color:#ffffff;text-decoration:none;text-align:center;font-size:16px;font-weight:bold;line-height:24px">View listing →</a>'
        + '</div>'
    )


def render_mobile_email(rows, intro, now):
    houses = sum(r['category'] == 'Houses' for r in rows)
    apartments = sum(r['category'] == 'Apartments' for r in rows)
    exact_count = sum(r['exact_grettstadt'] for r in rows)
    new_exact = sum(r['exact_grettstadt'] and r['new_to_monitor'] for r in rows)
    if exact_count:
        banner = f'GRETTSTADT: {exact_count} exact-location match(es), {new_exact} new to monitor.'
        banner_style = 'background:#fff1f2;color:#991b1b;border:1px solid #e8a4ab'
    else:
        banner = 'No exact Grettstadt matches in this digest.'
        banner_style = 'background:#eaf3f7;color:#244a5c;border:1px solid #cfdee6'
    sections = []
    for category in ('Houses', 'Apartments'):
        group = sorted((r for r in rows if r['category'] == category), key=lambda r: (not r['exact_grettstadt'], Decimal(r['cold_rent_eur'])))
        sections.append(f'<h2 style="font-size:23px;line-height:30px;margin:28px 0 14px;color:#102b3a">{category} <span style="font-size:16px;color:#526b77">({len(group)})</span></h2>' + ''.join(rental_card(r) for r in group))
    footer = ''.join('<p style="margin:10px 0">' + escape(p) + '</p>' for p in intro[4:])
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="light"></head>'
        '<body style="margin:0;padding:0;background:#f3f6f8;font-family:Arial,Helvetica,sans-serif;color:#243b47;-webkit-text-size-adjust:100%">'
        '<div style="box-sizing:border-box;max-width:680px;margin:0 auto;padding:18px 12px">'
        '<h1 style="font-size:27px;line-height:35px;margin:8px 0 10px;color:#102b3a">Rental homes near Grettstadt</h1>'
        f'<p style="font-size:14px;line-height:21px;margin:0 0 12px;color:#526b77">Report prepared {now:%d %b %Y, %H:%M %Z}</p>'
        '<p style="font-size:16px;line-height:25px;margin:0 0 8px"><strong>4+ rooms · 90+ m² · within 20 km</strong></p>'
        f'<p style="font-size:16px;line-height:25px;margin:0 0 16px">{len(rows)} listings · {houses} houses · {apartments} apartments</p>'
        f'<p style="font-size:15px;line-height:23px;border-radius:9px;padding:13px;{banner_style}">{banner}</p>'
        '<p style="font-size:13px;line-height:20px;margin:12px 0;color:#526b77">New provider alerts received by the monitoring mailbox. This digest is not a full search of all currently available properties.</p>'
        + ''.join(sections)
        + '<div style="font-size:13px;line-height:20px;color:#526b77;border-top:1px solid #d5dfe5;margin-top:24px;padding-top:16px;overflow-wrap:anywhere"><h2 style="font-size:18px">About this report</h2><p>' + escape(intro[1]) + '</p>' + footer + '</div></div></body></html>'
    )
