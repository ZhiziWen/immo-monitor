import json
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

import cloud_rental_digest as digest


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
                digest.run(send=True, messages=[confirmation(), confirmation('Wohnung'), alert()])
        self.assertEqual(json.loads(self.path.read_text()), self.initial)

    def test_only_sent_ids_persist_no_mail_contents(self):
        with patch.object(digest, 'send_mail'):
            digest.run(send=True, messages=[confirmation(), confirmation('Wohnung'), alert()])
        state = json.loads(self.path.read_text())
        self.assertEqual(state['listing_ids'], ['test-123'])
        self.assertNotIn('tracking', self.path.read_text())
        self.assertNotIn('@', self.path.read_text())
        with patch.object(digest, 'send_mail'):
            subject, text, _ = digest.run(send=True, messages=[confirmation(), confirmation('Wohnung'), alert()])
        self.assertIn('0 new matching', subject)
        self.assertIn('zero-alert digest does not mean no properties', text)

    def test_missing_subscription_confirmation_fails(self):
        with self.assertRaises(RuntimeError):
            digest.run(messages=[confirmation()])

    def test_parsing_failure_sends_diagnostic_and_fails_run(self):
        with patch.object(digest, 'send_mail') as send:
            with self.assertRaises(RuntimeError):
                digest.run(send=True, messages=[confirmation(), confirmation('Wohnung'), message('<p>Grettstadt: changed layout</p>')])
        self.assertIn('CHECK REQUIRED', send.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
