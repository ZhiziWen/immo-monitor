# Grettstadt daily cloud digest

GitHub Actions runs `cloud_rental_digest.py --send` daily at **09:00 Europe/Berlin**.
GitHub handles daylight-saving changes; scheduled jobs can start late under load.
The Mac and Codex app are not needed for scheduled runs.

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

The initial source mailbox contained the two genuine subscription confirmations;
no actual new-property alert was available at deployment time. Card parsing is
covered by synthetic regression fixtures, not claimed as live-alert validation.
Relevant unparseable emails produce a diagnostic email and a failed Actions run.
Review and update the parser when the first real alert uses a different template.

## Delivery and state

Reuse existing repository secrets: `GMAIL_USER`, `GMAIL_APP_PASSWORD`, and
`NOTIFY_EMAIL` (comma-separated recipients). Gmail app-password access must work
for both IMAP and SMTP. Never put passwords, mailbox bodies or management links
in source code, logs, artifacts or commits.

The English email uses mobile single-column cards, houses before apartments,
and exact Grettstadt matches before surrounding towns. Exact matches are red;
`NEW in Grettstadt` appears only for previously unsent public listing IDs.
The saved state contains only public listing IDs and source-confirmation flags.
Existing listing IDs from the previously emailed report seed the history.

State advances only after SMTP accepts delivery for every configured recipient.
If the state commit/push fails after delivery, a later run may repeat a listing
(at-least-once delivery). The workflow reports that failure. Rejected SMTP or
unparsed source alerts never silently become a successful empty search.

## Verification

- PR runs install dependencies and execute the parser/delivery tests; they do not
  access mailbox secrets or send email.
- A push of digest code to main runs tests and sends one live verification digest.
- Manual runs default to checking sources without sending. Select `send_email`
  to send an additional digest intentionally.
- Check the Actions summary for source-message count, new matching listing count,
  exact Grettstadt matches, parser failures and whether email was submitted.

Official scheduling reference:
https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#onschedule
