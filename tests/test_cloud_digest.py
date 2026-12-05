import json
import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

import cloud_rental_digest as digest
import rental_archive as archive
import listing_details as details


def message(html, sender='suche@info.immowelt.de'):
    m = EmailMessage()
    m['From'] = sender
    m['Subject'] = 'Grettstadt: neue passende Angebote'
    m.set_content('Grettstadt')
    m.add_alternative(html, subtype='html')
    return m.as_bytes()


def confirmation(category='Haus'):
    return message(f'<p>Du hast deine Suche erfolgreich gespeichert. {category} zur Miete in Grettstadt ab 4 Zi. ab 90 m²</p>')


def alert():
    return message('''<p>Haus zur Miete in Grettstadt</p><table><tr><td>
      <a href="https://www.immowelt.de/expose/test-123?tracking=removed">4 Zimmer · 120 m² · 1.200 € Kaltmiete · 97508 Grettstadt</a>
      <p>Baujahr 2009</p></td></tr></table>''')


class ParsingTests(unittest.TestCase):
    def test_confirmations_not_listings(self):
        rows, category, failed = digest.parse_alert(confirmation())
        self.assertEqual((rows, category, failed), ([], 'Houses', False))

    def test_realistic_card_and_no_tracking_in_result(self):
        rows, _, failed = digest.parse_alert(alert())
        self.assertFalse(failed)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r['rooms'], 4)
        self.assertEqual(r['year_built_display'], '2009')
        self.assertEqual(r['cold_rent_per_m2_eur'], '10.00')
        self.assertTrue(r['exact_grettstadt'])
        self.assertEqual(r['url'], 'https://www.immowelt.de/expose/test-123')

    def test_unknown_price_basis_not_claimed_cold(self):
        r = digest.parse_card('4 Zimmer 100 m² 900 € 97508 Grettstadt', 'https://www.immowelt.de/expose/test', 'Houses')
        self.assertEqual(r['rent_label'], 'advertised rent')
        self.assertIn('does not specify', r['notes'])

    def test_low_rooms_and_small_area_rejected(self):
        for text in ['3,5 Zimmer 120 m² 900 €', '4 Zimmer 89 m² 900 €']:
            self.assertIsNone(digest.parse_card(text, 'https://www.immowelt.de/expose/test', 'Houses'))

    def test_native_alternative_below_limits_is_filtered_without_failure(self):
        for size in ('88,51', '83'):
            raw = message(f'''<p>Alternatives Angebot für dich in Grettstadt</p>
                <table><tr><td><a href="https://www.immowelt.de/expose/alternative">
                750 € Kaltmiete Wohnung 4 Zimmer · {size} m² Schweinfurt (97422)
                </a></td></tr></table>''')
            self.assertEqual(digest.parse_alert(raw), ([], None, False))

    def test_native_house_card_without_search_type_heading(self):
        raw = message('''<p>Neues Angebot für dich in Grettstadt</p>
            <table><tr><td><a href="https://www.immowelt.de/expose/native-house">
            1.050 € Kaltmiete Freistehendes Häuschen– modern, gepflegt
            4 Zimmer · 100 m² Gerolzhofen (97447)</a></td></tr></table>''')
        rows, _, failed = digest.parse_alert(raw)
        self.assertFalse(failed)
        self.assertEqual(rows[0]['category'], 'Houses')
        self.assertEqual(rows[0]['cold_rent_per_m2_eur'], '10.50')
        self.assertFalse(rows[0]['exact_grettstadt'])

    def test_unparseable_relevant_alert_is_visible_failure(self):
        self.assertTrue(digest.parse_alert(message('<p>Grettstadt - neue Angebote; format changed</p>'))[2])

    def test_unrelated_and_forged_sender_ignored(self):
        self.assertEqual(digest.parse_alert(message('<p>Grettstadt 4 Zimmer 120 m² 900 €</p>', 'x@immowelt.de.evil.test')), ([], None, False))

    def test_redirect_resolver_blocks_external_hosts(self):
        with patch.object(digest.requests, 'get') as request:
            self.assertIsNone(digest.resolve_listing('https://evil.test/expose/foo'))
            self.assertIsNone(digest.resolve_listing('http://www.immowelt.de/expose/foo'))
            request.assert_not_called()

    def test_location_matching_not_search_radius_or_street(self):
        self.assertTrue(digest.exact_grettstadt('Grettstadt (97508)'))
        self.assertFalse(digest.exact_grettstadt('Grettstadt +20 km'))
        self.assertFalse(digest.exact_grettstadt('Grettstadter Straße, Schweinfurt'))


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'state.json'
        self.initial = {'listing_ids': [], 'sources_confirmed': []}
        self.path.write_text(json.dumps(self.initial))
        self.patch = patch.object(digest, 'STATE', self.path)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.directory.cleanup()

    def test_dry_run_never_sends_or_advances_history(self):
        with patch.object(digest, 'send_mail') as send:
            subject, _, html = digest.run(messages=[confirmation(), confirmation('Wohnung'), alert()])
            self.assertIn('NEW in Grettstadt: 1', subject)
            self.assertIn('GRETTSTADT - NEW TO MONITOR', html)
            self.assertNotIn('<th', html)
            send.assert_not_called()
        self.assertEqual(json.loads(self.path.read_text()), self.initial)

    def test_smtp_failure_does_not_advance(self):
        with patch.object(digest, 'send_mail', side_effect=RuntimeError('test failure')):
            with self.assertRaises(RuntimeError):
                digest.run(send=True, force=True, messages=[confirmation(), confirmation('Wohnung'), alert()])
        self.assertEqual(json.loads(self.path.read_text()), self.initial)

    def test_only_sent_ids_persist_no_mail_contents(self):
        with patch.object(digest, 'send_mail'):
            digest.run(send=True, force=True, messages=[confirmation(), confirmation('Wohnung'), alert()])
        state = json.loads(self.path.read_text())
        self.assertEqual(state['listing_ids'], ['test-123'])
        self.assertNotIn('tracking', self.path.read_text())
        self.assertNotIn('@', self.path.read_text())
        with patch.object(digest, 'send_mail'):
            subject, text, _ = digest.run(send=True, force=True, messages=[confirmation(), confirmation('Wohnung'), alert()])
        self.assertIn('no new alerts', subject)
        self.assertIn('zero-alert digest does not mean no properties', text)

    def test_missing_subscription_confirmation_fails(self):
        with self.assertRaises(RuntimeError):
            digest.run(messages=[confirmation()])

    def test_parsing_failure_sends_diagnostic_and_fails_run(self):
        with patch.object(digest, 'send_mail') as send:
            with self.assertRaises(RuntimeError):
                digest.run(send=True, force=True, messages=[confirmation(), confirmation('Wohnung'), message('<p>Grettstadt: changed layout</p>')])
        self.assertIn('CHECK REQUIRED', send.call_args.args[0])
        self.assertNotIn('last_successful_digest_date', json.loads(self.path.read_text()))

    def test_scheduled_retries_send_only_once_per_berlin_day(self):
        now = datetime(2026, 12, 5, 9, 17, tzinfo=ZoneInfo('Europe/Berlin'))
        source = [confirmation(), confirmation('Wohnung'), alert()]
        with patch.object(digest, 'send_mail') as send:
            digest.run(send=True, now=now, messages=source)
            digest.run(send=True, now=now.replace(hour=10), messages=source)
            self.assertEqual(send.call_count, 1)
        self.assertEqual(json.loads(self.path.read_text())['last_successful_digest_date'], '2026-12-05')

    def test_before_nine_does_not_read_mail_or_send(self):
        now = datetime(2026, 12, 5, 8, 59, tzinfo=ZoneInfo('Europe/Berlin'))
        with patch.object(digest, 'fetch_mail') as fetch, patch.object(digest, 'send_mail') as send:
            self.assertIsNone(digest.run(send=True, now=now))
        fetch.assert_not_called()
        send.assert_not_called()

    def test_next_day_runs_after_previous_success(self):
        self.path.write_text(json.dumps({**self.initial, 'last_successful_digest_date': '2026-12-04'}))
        now = datetime(2026, 12, 5, 15, 20, tzinfo=ZoneInfo('Europe/Berlin'))
        with patch.object(digest, 'send_mail') as send:
            digest.run(send=True, now=now, messages=[confirmation(), confirmation('Wohnung')])
        send.assert_called_once()

    def test_failure_leaves_retry_eligible(self):
        now = datetime(2026, 12, 5, 9, 17, tzinfo=ZoneInfo('Europe/Berlin'))
        source = [confirmation(), confirmation('Wohnung')]
        with patch.object(digest, 'send_mail', side_effect=RuntimeError('SMTP')):
            with self.assertRaises(RuntimeError):
                digest.run(send=True, now=now, messages=source)
        self.assertTrue(digest.delivery_due(json.loads(self.path.read_text()), now.replace(minute=47)))

    def test_dst_uses_berlin_local_time(self):
        utc = ZoneInfo('UTC')
        self.assertTrue(digest.delivery_due(self.initial, datetime(2026, 7, 5, 7, 0, tzinfo=utc)))
        self.assertFalse(digest.delivery_due(self.initial, datetime(2026, 12, 5, 7, 0, tzinfo=utc)))
        self.assertTrue(digest.delivery_due(self.initial, datetime(2026, 12, 5, 8, 0, tzinfo=utc)))


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name)
        self.patches = [patch.object(archive, 'ARCHIVE', self.path / 'archive.json'),
                        patch.object(archive, 'DOCUMENT', self.path / 'archive.md')]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.directory.cleanup()

    def test_repeat_preserves_first_date_and_does_not_duplicate(self):
        rows = digest.parse_alert(alert())[0]
        archive.record_listings(rows, '2026-12-04')
        archive.record_listings(rows, '2026-12-05')
        records = json.loads(archive.ARCHIVE.read_text())['listings']
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['first_discovered_date'], '2026-12-04')
        self.assertIn('First discovered: 2026-12-04', archive.DOCUMENT.read_text())
        self.assertNotIn('tracking', archive.ARCHIVE.read_text())

    def test_archive_has_no_dependency_on_smtp_or_notification_history(self):
        now = datetime(2026, 12, 5, 15, 20, tzinfo=ZoneInfo('Europe/Berlin'))
        with patch.object(digest, 'send_mail') as send, patch.object(digest.STATE.__class__, 'read_text', side_effect=AssertionError('Must not read delivery history')):
            total = digest.update_archive(messages=[alert()], now=now)
        self.assertEqual(total, 1)
        send.assert_not_called()
        records = json.loads(archive.ARCHIVE.read_text())['listings']
        self.assertEqual(records[0]['first_discovered_date'], '2026-12-05')

    def test_valid_history_is_saved_even_when_another_alert_fails(self):
        with self.assertRaises(RuntimeError):
            digest.update_archive(messages=[alert(), message('<p>Grettstadt: changed format</p>')])
        self.assertEqual(len(json.loads(archive.ARCHIVE.read_text())['listings']), 1)

    def test_invalid_external_link_cannot_enter_public_archive(self):
        with self.assertRaises(ValueError):
            archive.record_listings([{'id': 'test', 'url': 'https://evil.test/expose/test?secret=value'}], '2026-12-05')

    def test_details_can_be_filled_later_without_changing_discovery_date(self):
        row = digest.parse_alert(alert())[0][0]
        row['year_built_display'] = 'Not verified'
        archive.record_listings([row], '2026-12-04')
        row.update(year_built_display='2014', year_built_source='Provider alert',
                   property_type='Semi-detached house')
        archive.record_listings([row], '2026-12-05')
        saved = json.loads(archive.ARCHIVE.read_text())['listings'][0]
        self.assertEqual(saved['first_discovered_date'], '2026-12-04')
        self.assertEqual(saved['year_built_display'], '2014')
        self.assertEqual(saved['property_type'], 'Semi-detached house')

    def test_blocked_details_preserve_verified_year_and_retry_after_six_hours(self):
        row = digest.parse_alert(alert())[0][0]
        row.update(year_built_display='2014', year_built_source='User-verified listing detail')
        archive.record_listings([row], '2026-12-04')
        now = datetime(2026, 12, 5, 15, 20, tzinfo=ZoneInfo('Europe/Berlin'))
        with patch.object(details, 'fetch_detail', return_value={'detail_status': 'blocked'}) as fetch:
            details.enrich_archive(now=now)
            details.enrich_archive(now=now.replace(hour=16))
            self.assertEqual(fetch.call_count, 1)
            details.enrich_archive(now=now.replace(hour=22))
            self.assertEqual(fetch.call_count, 2)
        saved = json.loads(archive.ARCHIVE.read_text())['listings'][0]
        self.assertEqual(saved['year_built_display'], '2014')

    def test_email_uses_corrected_archive_fields(self):
        row = digest.parse_alert(alert())[0][0]
        row.update(year_built_display='2014', property_type='Semi-detached house')
        archive.record_listings([row], '2026-12-04')
        with patch.object(digest, 'send_mail'):
            enriched = digest.apply_archived_details(digest.parse_alert(alert())[0])[0]
        self.assertEqual(enriched['year_built_display'], '2014')
        self.assertEqual(enriched['property_type'], 'Semi-detached house')


class DetailTests(unittest.TestCase):
    def test_type_distinguishes_detachment_and_single_family(self):
        for text, expected in (
            ('Einfamilienhaus', 'Single-family house (detachment not specified)'),
            ('freistehendes Einfamilienhaus', 'Detached single-family house'),
            ('Freistehendes Häuschen– modern', 'Detached house'),
            ('Doppelhaushälfte', 'Semi-detached house'),
            ('Reihenendhaus', 'End-terrace house'),
            ('Reihenmittelhaus', 'Mid-terrace house')):
            self.assertEqual(details.property_type(text), expected)

    def test_year_uses_building_year_not_renovation_or_first_occupancy(self):
        result = details.parse_detail('<main><h1>Doppelhaushälfte</h1>Baujahr: 2014 · Modernisierung: 2022 · Erstbezug: 2027</main>')
        self.assertEqual(result['year_built_display'], '2014')
        self.assertEqual(result['property_type'], 'Semi-detached house')
        self.assertNotIn('year_built_display', details.parse_detail('<main><h1>Haus</h1>Erstbezug 2027 · Modernisierung 2022 · Baujahr der Heizung 2020</main>'))

    def test_conflicting_years_and_captcha_do_not_invent_values(self):
        result = details.parse_detail('<main>Baujahr 2014 · Baujahr laut Energieausweis 2012</main>')
        self.assertEqual(result['detail_status'], 'conflicting_years')
        self.assertNotIn('year_built_display', result)
        self.assertEqual(details.parse_detail('<body>Verification required: CAPTCHA</body>')['detail_status'], 'blocked')

    def test_blocked_http_is_visible_and_not_followed(self):
        with patch.object(details.requests, 'get') as request:
            request.return_value.status_code = 403
            self.assertEqual(details.fetch_detail('https://www.immowelt.de/expose/test')['detail_status'], 'blocked')
            self.assertFalse(request.call_args.kwargs['allow_redirects'])

    def test_structured_data_excludes_other_listing_and_publication_year(self):
        html = '''<script type="application/ld+json">{"@type":"House", "url":"https://www.immowelt.de/expose/other", "yearBuilt":1990,"datePublished":"2026"}</script>'''
        self.assertNotIn('year_built_display', details.parse_detail(html, expected_url='https://www.immowelt.de/expose/test'))


if __name__ == '__main__':
    unittest.main()
