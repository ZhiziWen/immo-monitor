# Grettstadt daily cloud digest

GitHub Actions runs `cloud_rental_digest.py --send` daily at **09:00 Europe/Berlin**.
GitHub handles daylight-saving changes; scheduled jobs can start late under load.
The Mac and Codex app are not needed for scheduled runs.

## Catch-up and daily delivery guard

The 2026-12-05 09:00 schedule produced no GitHub run. Push-based delivery had been
verified, but the first scheduled invocation was not observed. GitHub does not
expose a cause for a schedule that never creates a run; its documented schedule
delivery is best effort, including possible drops at high load.

The primary 09:00 Berlin trigger is retained. Additional triggers at :17 and :47
from 09:00 through 22:00 Berlin time retry missing daily delivery. Completion of
the established Grettstadt Rental or Dawonia workflow provides another catch-up
trigger. These are all GitHub-hosted and do not depend on the Mac.

The Python guard checks Europe/Berlin time and the persisted successful-delivery
date before accessing mail: nothing is sent before 09:00 and successful delivery
suppresses later attempts for that local date. SMTP or parsing failures do not
complete the day's delivery. A manual `force_resend` is available for intentional
extra sends. Serialized runs check out the latest main branch so queued retries
see state written by preceding runs. This improves recovery from missing triggers
but is not a guarantee of exact-to-the-minute email delivery.

## Source and coverage

Two native Immowelt searches deliver alerts to the Gmail account configured by
`GMAIL_USER`: houses and apartments around Grettstadt, +20 km, at least 4 rooms
and at least 90 m². Marketing was declined when subscribing. The script reads
only recent Immowelt messages in INBOX using IMAP with `BODY.PEEK[]` and never
changes read/unread flags or moves/deletes messages.

This is a digest of **new provider alert listings received by that mailbox**,
not a daily recrawl of every available property. A zero-alert digest says that
no new matching alerts were received; it does not claim that no rentals exist.
Keep the provider messages in INBOX for at least 14 days. The two subscription
confirmation messages initialize the source flags; those flags are then saved
alongside the public listing IDs so the confirmations may later age out.

Incoming alert cards must include a usable provider listing link, rent, living
area and room count. Provider tracking redirects are followed only on Immowelt
hosts and converted to canonical public `/expose/ID` links. Unknown fields are
labelled. A price without an explicit cold-rent label is called advertised rent,
not cold rent. Construction years are shown only if provided in the alert.

On 2026-12-05 the parser was verified against three actual provider alerts:
one matching 4-room, 100 m² house and two alternative apartments below 90 m².
Readable alternatives below the minimum room/area limits are excluded without
being misreported as parser failures. Native house descriptions such as
"Häuschen" also classify correctly when the search-type heading is absent.
Private source emails are not committed. Synthetic regression cases cover these
formats. Relevant unparseable emails produce a diagnostic email and a failed run.

## Cumulative rental archive

Open [RENTAL_ARCHIVE.md](RENTAL_ARCHIVE.md) for all recorded matching listings,
including those previously emailed. Each listing has a first-discovered date
in Europe/Berlin, rooms, area, rent, price per m², construction year when known,
and a canonical public link. Houses precede apartments; exact Grettstadt matches
are marked. The archive is English and uses individual entries for mobile reading.

The initial 35 listings use 2026-12-04, the earliest saved browser search snapshot;
this is not the property's publication date. The new house uses 2026-12-05.
`rental_archive.json` stores public details only. Every cloud attempt runs
`python cloud_rental_digest.py --archive-only` before the daily delivery guard,
so new history is collected even after today's email was sent. First dates and
details are preserved on repeats; expired listings remain as history. Collecting
a listing does not mark it emailed or prevent it appearing in the next digest.
The archive is linked from the repository and is not attached to daily emails.

## Email delivery and state

Reuse existing repository secrets: `GMAIL_USER`, `GMAIL_APP_PASSWORD`, and
`NOTIFY_EMAIL` (comma-separated recipients). Gmail app-password access must work
for both IMAP and SMTP. Never put passwords, mailbox bodies or management links
in source code, logs, artifacts or commits.

The English email uses mobile single-column cards, houses before apartments,
and exact Grettstadt matches before surrounding towns. Exact matches are red;
`NEW in Grettstadt` appears only for previously unsent public listing IDs.
The saved state contains public listing IDs, source-confirmation flags and the
last successful daily delivery date/time in Europe/Berlin.
Existing listing IDs from the previously emailed report seed the history.

State advances only after SMTP accepts delivery for every configured recipient.
If the state commit/push fails after delivery, a later run may repeat a listing
(at-least-once delivery). The workflow reports that failure. Rejected SMTP or
unparsed source alerts never silently become a successful empty search.

## Verification

- PR runs install dependencies and execute the parser/delivery tests; they do not
  access mailbox secrets or send email.
- A push of digest code to main runs tests and attempts the daily digest if due.
- Manual runs default to checking sources without sending. Select `send_email`
  to send if due; select `force_resend` too for an intentional additional send.
- Check the Actions summary for source-message count, new matching listing count,
  exact Grettstadt matches, parser failures and whether email was submitted.

Official scheduling reference:
https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#onschedule
