# CL Paints Waiver Module — VS Code Starter

This is the first safe development stage for the new Waiver module.

## What it includes

Staff **Point of sale & waiver search** is available at `/admin/pos`. The separate
Android POS preview supports baskets, cash sales, linked waivers and SumUp Solo
Lite payment handoff with server verification. See [Android POS setup](android-client/POS.md)
for configuration, installation and current limits.

The Android client app is in [android-client](android-client/README.md). It connects
to the existing portal with native navigation, file uploads and downloads.
The Android preview APK GitHub workflow tests and builds an installable preview;
see the app guide for installation and the remaining Play Store release steps.

For the current form builder, booking features and setup instructions, see [Form builder guide](FORM_BUILDER_GUIDE.md).

Both portals have mobile quick links and menus that close with Escape or an
outside click. Admin **Needs attention** combines booking reviews, waivers
expiring within 30 days, unread booking conversations, pending change/cancellation
requests and recorded deposit/balance payments due today or earlier. The client
dashboard starts with **Your next steps** for unread conversations, missing contact
details and recorded payments due on accepted bookings.

Open **Messages** on an admin booking or **Booking messages** on the client's
booking detail to use the private conversation. Messages are stored in the portal;
email notifications are not sent for these conversations. Opening the thread
marks the displayed incoming messages as read; older messages remain available
through pagination. General Contact us enquiries and explicit booking change
requests continue to use their existing workflows. Apply database upgrades before
starting an updated application to add tables and preserve existing records.

For the remaining portal features and how to use them, see
[Portal guide](PORTAL_GUIDE.md).

- `/waiver` customer journey
- `/admin/waivers` admin prototype
- Liability Statement screen
- view-only Mood Board screen
- 1–4 people wording
- Responsible Adult screen
- Consent / T&Cs acknowledgements
- optional marketing permission
- signature placeholder
- admin Open / Closing Soon / Closed control

## Data handling
The app uses `DATABASE_URL` when configured and otherwise uses a local SQLite database. Booking and waiver submissions store personal information, signatures, and event details. Protect database access and backups accordingly. SumUp collects card details through its hosted checkout or embedded payment widget. The app verifies successful payments before recording them.

## Run it in VS Code
1. Open this folder in VS Code.
2. Open **Terminal → New Terminal**.
3. Create a virtual environment using Python 3.11 with `py -3.11 -m venv .venv`.
4. PowerShell: `.venv\Scripts\Activate.ps1`
5. Run: `pip install -r requirements.txt`
6. Run `python -m flask --app app db-upgrade` for the local database.
7. Run `python app.py` and open `http://127.0.0.1:5000`.

### Database updates and scheduled work

Run `python -m flask --app app db-upgrade` against the deployment database before
starting workers for a new release. Chain the upgrade and release check in the
pre-deploy step so a failure prevents the web service from starting the new build.

```sh
python -m flask --app app db-upgrade && python -m flask --app app release-check
```

Use the same database configuration as the web service. The release check verifies
the migration revisions and loads Dashboard and Cash movements using an in-process
test session. For a schema-only check, use `python -m flask --app app db-check`.

Download and verify local SQLite snapshots from **Backup & recovery**. Rehearse
restoring a copy with `python -m unittest test_database_migrations -q`. For
PostgreSQL, verify a provider restore in a separate database with `db-upgrade`
and `db-check` before pointing a web service at the restored copy.

Schedule `python -m flask --app app process-email-deliveries` every few minutes
against the same database and email credentials as the web service. Booking
emails, till receipts and CL Creates payment confirmations retain their delivery
attempts across restarts. **Communications → Email history & delivery** shows
recoverable attempts, cases that require checking in Resend, and the last worker
run. Use `python -m flask --app app reconcile-payments` for scheduled SumUp
verification and review results in **Finance Checks**.

## Reports

- Open **Sales & finance → Income records** to review receipts and refunds by UK tax year, compare them with statements, and export the filtered transactions. Use **Record income or refund** for transactions recorded outside the app. The **Needs a date** view lets you match older order receipts to dated evidence, including instalments.
- Open Reports in the admin navigation for booking trends and outcomes, event types, waiver and participant trends, participant age bands, referral milestones, booked hours and estimated accepted booking value.
- Filters support this month, the last three calendar months, this year or custom dates. Requests are grouped by submission date; waivers by signing date; workload by accepted event date. Referral cohorts use the original attended event date, with milestones counted through the selected end date.
- CSV exports contain aggregate totals without client names, emails or street addresses. Participant counts describe records on waivers, including repeat attendance, rather than unique people.
- Client locations group addresses by UK outward postcode district, using each email's latest address in the period for client counts. Switch to Event venues to compare where events take place. Missing postcodes are flagged.
- Select “Map new postcode districts” to fetch and cache district coordinates from [Postcodes.io](https://postcodes.io/docs/api/find-outcode/). Only outward postcode districts are sent. The map uses [Leaflet](https://leafletjs.com/examples/quick-start/) and OpenStreetMap tiles; no Google Maps key is needed. Each refresh handles up to 10 districts, and area totals remain available if the map or lookup provider is unavailable.

## Booking configuration
- Staff take payment for [same-day booking extensions through the till](android-client/POS.md#booking-extensions-at-the-till). The confirmed sale updates the displayed finish time and links the receipt to the booking.
- Set `GOOGLE_MAPS_API_KEY` in the app environment to enable Google Maps Places address suggestions. Enable the Maps JavaScript and Places APIs, and restrict the key to the app's allowed website referrers.
- Phone numbers are validated with the `phonenumbers` package using the UK region unless an international prefix is entered.
- Rewards uses the standalone referral scheme: unique five-character codes, 12-month validity from the original attended private booking, attendance validation to earn 30 minutes free face painting, and one-time redemption. Earned rewards do not expire. Import the original active, earned and redeemed text files through Rewards → Import existing data; duplicate codes are skipped. Booking codes are case-sensitive and verified against active referrals, with attendance confirmed separately by an admin. Waiver references remain consent identifiers rather than referral codes. No automatic price adjustment is made when a referral is submitted.
- Booking submissions only record a full-payment or 50% deposit preference. They do not process card payments. During review, admins enter one-way road miles for each event date; the first 10 miles per date are free, additional miles are £1 each, and the combined travel charge is capped at £50 per booking. Internal notes are admin-only.
- Client booking copies use the existing Resend integration. Configure `RESEND_API_KEY` and verify the `info@clpaints.com` sender before expecting confirmation emails; bookings are saved even if email delivery is unavailable.
- Admin password recovery sends a one-time reset link to `ADMIN_EMAIL`. Configure `ADMIN_EMAIL` and `RESEND_API_KEY`, verify the `info@clpaints.com` sender, and restart the app. Reset links expire after 30 minutes and can be used once.

## Settings

- Business details appear on the public booking form. Configure the hourly rate, minimum event duration and maximum dates per request (up to 10), plus free travel miles, the additional mileage rate and booking travel cap.
- New requests store their pricing and travel rules. Later changes do not recalculate existing booking estimates or replace their saved travel rules. Older requests without a settings snapshot retain the original travel defaults.
- Admin account changes require the current password. New passwords must be 12–128 characters. The saved recovery email overrides `ADMIN_EMAIL`; Resend configuration is still required for recovery messages. Account changes invalidate outstanding password reset links.

## Transfer referral records to the live app

Run `python export_rewards_transfer.py` locally to create `instance/rewards-transfer.json`. The file is excluded from Git and contains names, codes, dates, reward status and single-use history. After deploying the code, sign into the live app and open Rewards → Import existing data → Transfer from the development app. Upload that JSON file. Existing live codes are preserved and repeated imports do not create duplicates. Database files, admin credentials, waivers and booking personal details are not exported.

## Client portal

- `/client/signup` creates client accounts after email verification; `/client/login` signs returning clients in using email codes. Configure `RESEND_API_KEY`, a verified `info@clpaints.com` sender and a stable `SECRET_KEY` on the server. Codes expire after 10 minutes, permit five attempts and are single-use. Requests have email/IP rate limits and a 60-second resend cooldown. Plaintext codes are never stored or logged. Client sessions expire after eight hours.
- Clients can view their dashboard, bookings, rewards, contact details and account. Existing bookings are matched to verified email addresses. Client booking submissions always use that verified email, even if a submitted form tries to supply another one. Internal notes, company signatures and other clients' records are excluded.
- Admin → Clients lists verified accounts and the latest 50 enquiries. Link existing referral codes to their verified owners there; names alone are not sufficient to establish ownership. Referral status and redemption remain controlled in Rewards.
- Contact enquiries are saved for admin review and emailed through Resend to the contact email in Settings. Notifications include the client's contact details, message and a link to the admin record. Email delivery failure does not discard the saved enquiry. The client portal does not process payments. Email changes and reassignment of existing reward owners require admin assistance.
- Communications → Configuration includes automatic enquiry replies, enabled by default for new website and client portal enquiries. Edit or disable pricing, availability and general replies, with comma-separated matching phrases. Pricing takes priority, then availability, then the general acknowledgement (aiming to respond within 48 hours). Pricing placeholders use current booking settings. A disabled matching rule sends nothing. Automatic replies leave enquiries new for staff review, are recorded before sending to prevent repeat attempts, and record email outcomes in Communications history. Failed or interrupted attempts are not automatically retried. Existing enquiries and external email inboxes are not processed.
- **Communications → Email configuration & automatic emails → Automated emails** groups the on/off controls for existing optional messages. Create paused custom service-email rules for new website enquiries, client portal enquiries or booking requests. Test with the sample preview, then enable for future requests only. Pausing cancels unsent work and removing a rule retains its history. Account security, payment confirmations and marketing campaigns are separate.
- Open **Communications → Automated emails → Open the workflow editor** to build visual workflows with multiple events, UK calendar delays and individual conditions. Saving a new workflow never turns it on; enabling starts with new events only. Test runs use samples and never call the email provider. Live delivery rechecks the source, conditions and receipt separation, and suppresses matching messages for the same record and recipient. Moving a diagram box never changes rule logic. The live history shows provider acceptance, not inbox delivery.
- Custom rules share the transactional email delivery queue, with an active web worker checking every 30 seconds. The existing `process-email-deliveries` command also processes delayed rule emails. When the application is stopped, due work waits until a worker or scheduler resumes. Run `db-upgrade` before deploying.
- Public Contact Us supports Google reCAPTCHA v2 ("I'm not a robot" checkbox). Register the website domain at https://www.google.com/recaptcha/admin/create and set `RECAPTCHA_SITE_KEY` and `RECAPTCHA_SECRET_KEY` in the hosting environment, then restart/redeploy. Keep the secret server-side. Optionally set `RECAPTCHA_ALLOWED_HOSTNAMES` to comma-separated domains (no scheme or path); otherwise the hostname from the configured public portal URL is required. Both keys absent leaves the existing spam trap and rate limits in place without CAPTCHA; partial configuration blocks submissions. When configured, missing/expired/rejected tokens, unexpected hostnames and verification outages block saving and email sending while preserving entered fields. This applies to the public website contact form. Google verifies tokens server-side; no additional package is required. Local tests: `.venv/Scripts/python.exe -m unittest test_contact_captcha test_website_enquiries`.

## Public-event loyalty and member transfers

## Day-to-day business tools

- **Bookings → Payments & deposit** records payments/refunds, deposit and balance due dates, and calculates outstanding balance or overpayment credit. Entries are retained rather than deleted. Each submission has an idempotency token. Internal payment notes are hidden from clients. Client booking pages show payments and receive the standard highlighted booking-update notice.
- **Bookings → Availability calendar** displays a UK-time month view and flags possible overlaps, including unavailable blocks. Settings configures a buffer on each side of bookings for setup/travel (default 60 minutes). Pending requests are shown separately from accepted reservations. Warnings are advisory; review them before accepting a booking.
- Admin pages offer a back link for same-tab navigation. Links from booking rows retain the booking anchor and URL filters so returning reopens that booking's details. Nested links return one page at a time; directly opened pages fall back to Bookings. Return paths are held in browser history and temporary session storage for the current tab, rather than adding return URLs to shared links. External links and links opening new tabs use normal browser navigation.
- Calendar entries show the client's full name, event type/theme and time, with amber for Under Review, green for Accepted and grey for unavailable blocks. Click an entry for an admin-only details pop-up with venue, contact details, notes and overlap warnings, plus a link to the full booking. Multi-date bookings use each date's saved event details. The expandable schedule below also provides those details. Declined, cancelled and completed bookings are excluded from this availability view.
- **Clients → Recent enquiries** supports new/replied/resolved status and saved replies. A changed reply is emailed once and visible on the client's Contact page. Unchanged replies do not resend.
- **Events → Loyalty QR & visits** allows a reasoned reversal of an accidental point/free-paint award. Reverse later visits first. The original visit and reason are retained, and the corrected event cannot be rescanned for another point. Free-visit reversals restore three points.
- **Settings → Email configuration** has previews of saved booking/reward templates plus the latest 100 sending attempts. Accepted for sending is not confirmation of inbox delivery; use Resend's dashboard for delivered/bounced outcomes.
- **Settings → Availability & reminders** configures reminder lead time and the HTTPS public app URL. Run `.venv/Scripts/python.exe -m flask --app app send-booking-reminders` locally for a dry run. On the deployed host, schedule `flask --app app send-booking-reminders --send` daily against the **same production database** and Resend credentials. Reminders are only for accepted events in the next configured number of days, include time/address/balance/setup guidance, and are sent once per booking/event date. Failed sends can retry; a ten-minute claim prevents concurrent workers from duplicating attempts. An external scheduler is required; no reminder scheduler is enabled automatically. A separate Render cron service needs a shared PostgreSQL database; it cannot use another service's local SQLite file.
- **Settings → Backup & recovery** downloads an integrity-checked SQLite snapshot containing all database records. PostgreSQL uses provider backups/recovery instead. Backups contain private data and must be stored privately. Cloudinary images, environment secrets, and external files are not included in a database snapshot.
- To validate a SQLite backup: `python restore_database.py --backup "path/to/backup.db"`. To restore, first stop every app process, then run `python restore_database.py --backup "path/to/backup.db" --database "path/to/current.db" --restore`. The utility saves an intact copy of the previous database, then restores and verifies the backup. Test on a temporary database first. The tool does not restore PostgreSQL or overwrite a running service through the web UI.
- Automated tests exercise signup/verification, booking privacy and updates, waivers, QR eligibility, per-member rewards, transfers, payment/refund balances, enquiry replies, reminders and synthetic backup recovery. Live email receipt and phone-camera QR scanning still require a deployed end-to-end test.

### Loyalty details

- Booking detail pages show the progress tracker and unreviewed customer-facing changes, including travel charges and revised estimates. Admin saves send one email when visible values change; internal notes alone do not send emails. Clients can acknowledge the specific displayed updates. Delivery failures leave the booking and change history saved.
- Settings → Client notification emails controls subjects, message bodies, heading/footer, accent colour and card/letter layout for booking updates and referral/loyalty notifications. Supported placeholders are `{name}`, `{reference}`, `{details}`; HTML is escaped and destination links are supplied by the app. Verification-code and initial booking-receipt emails keep their existing templates.
- Referral linking, referral usage, earning/redemption and loyalty points/free-paint claims generate customer notifications and an email attempt. Repeat scans and unchanged referral statuses do not send duplicates. Recent notifications are visible on the client dashboard; each member's loyalty ID and points are visible on My account.

- Admin → Events → Loyalty QR & visits generates a local SVG QR code. Codes only work for open/closing-soon public events on their UK event date; private booking days are rejected. A scan redirects through email login and returns the customer to that event.
- Customers select members under their current responsibility with valid waivers. Only selected members get points; each persistent member ID can claim once per event. Awards occur immediately after scan submission. Three points unlock that member's fourth scanned visit: choose a design from the event moodboard, claim one free paint and reset to zero. The free visit itself does not award a point. Staff can inspect the event's claim history and chosen designs.
- Rewards shows per-member balances. My waivers displays signed records matched to the verified account email, including participants, signature, declarations and the original terms. Historical signed records are preserved; archived, expired and superseded waivers cannot qualify a current member for loyalty.
- The current responsible person initiates a member transfer to an existing verified client account. The recipient receives a hashed, single-use, ten-minute approval code (five attempts), signs in and accepts using their own valid waiver reference and responsibility declaration. The member's original ID, waiver and loyalty history are retained. Current responsibility is stored separately and completed transfer records form an audit trail. No member deletion occurs.
- Loyalty uses additive tables created by `db-upgrade`. Existing participants on different signed waivers have separate IDs. Verify live email delivery and event QR scans after deployment.
# SumUp invoices

From a booking's Payments page, choose **Attach SumUp invoice**. Create and send
the invoice in SumUp first; include the booking reference in its description.
Attach its invoice number, purpose (deposit, balance or full payment), amount,
due date and secure customer link. The client can open it from their booking.
Invoice numbers are unique across bookings to prevent accidental duplicate links.

Attaching an invoice does not charge a card, email the client or mark it paid.
Invoice links work without API credentials. With `SUMUP_API_KEY` and
`SUMUP_MERCHANT_CODE` configured, **Check SumUp invoice payments** checks the
last 90 days and records verified full invoice payments against this booking.
Matching requires the exact `Invoice # <invoice number>` transaction description,
GBP currency, the correct merchant and a successful online payment. The original
UK payment date and SumUp transaction reference are retained. Repeated syncs do
not duplicate transactions or change booking status. Partial payments, refunds,
multiple transactions, payments exceeding the booking balance and existing manual
or checkout ledger entries are left for manual review. Refunds are not posted
automatically; inspect sync review messages and record verified corrections.

Preview all attached invoice matches with `flask --app app sync-sumup-invoices`.
Add `--apply` to record matches, or `--days 365` to check an older period.
For automatic checks, schedule `flask --app app sync-sumup-invoices --apply`
every 15 minutes on your hosting service, using its existing app environment
and database. Scheduling is not enabled by saving local credentials. Retain
command output and alert on failures: review cases produce a nonzero exit code.
Transactions without an attached invoice are counted as unmatched; attach their
invoice and rerun. Sync does not create invoices, send emails or change SumUp.

## Company Google Calendar

Open **Availability calendar → Google Calendar sync** to preview or export
Under Review, Awaiting Payment and Confirmed bookings. Multi-day bookings have
one calendar entry per day. Date/status changes update existing entries;
declined, cancelled and deleted bookings remove their exported entries.
Requests are tentative/free, while confirmed bookings reserve time. This is a
one-way export; Google events do not affect the app's availability. See
[Google Calendar setup](GOOGLE_CALENDAR_SETUP.md) for company calendar sharing,
server credentials and scheduling the sync every five minutes.

## Public-event waiver kiosk

Open Dashboard ? Business Tools ? Event waiver kiosk, select an open public event
and enter the staff PIN. The first launch sets a 4?8 digit PIN stored as a hash.
Customers complete the normal waiver without creating an account or verifying
their email. Confirmation emails use the existing waiver workflow. If they later
create an account and verify the same email, their waiver and members appear
in their portal. Customers are signed out immediately
after saving; the completion screen resets after 30 seconds, including when
reloaded. Only exiting needs the staff PIN. Five incorrect PIN attempts lock
exit controls for five minutes. Use the Full screen button on the kiosk screen.

To prevent browser navigation, device buttons or exiting full screen, configure
the device's OS kiosk mode or Guided Access. A website cannot enforce those
restrictions. Test email delivery and the complete flow on the actual event
connection/device before use. Kiosk setup requires an authenticated admin.


## Marketing campaigns

Open Dashboard > Business Tools > Marketing emails, or Settings > Email
configuration > Marketing campaigns. Save a subject and plain-text message,
review the preview and send a test before confirming the recipient list.
Draft campaigns support editable subjects, headings, inbox preview text, accent
colours, card or simple layouts, footer text and an optional HTTPS action button.
Upload up to four JPG/PNG/WebP images (2 MB each) using the existing Cloudinary
configuration. Images appear above or below the message, in upload order, with
an editable description for each upload. Images are embedded as hosted images,
not downloadable file attachments. The preview uses the actual email template;
send a test to check rendering in the recipient's mail app. Campaign content and
images are locked once its recipient list is confirmed.
Recipients are deduplicated by email and must have opted in on their latest
waiver. An unsubscribe always excludes the address from future marketing,
even if an older or subsequent waiver is opted in. Essential emails are separate.

Send remaining emails sends one recipient per request, with a pause between
requests. Keep the page open; pause or reopen the campaign to continue pending
recipients. Consent is checked immediately before sending. Accepted means the
existing Resend API accepted the request; inspect Resend for delivery/bounces.
Failed or interrupted (sending) attempts are retained and are not automatically
retried, to avoid duplicate emails. Test links are previews and change no consent.
No campaign sends automatically on creation, deployment or startup.

## Connecteam staff rota

Set CONNECTEAM_API_KEY in the server environment (local .env or Render's
environment settings), then open Dashboard > Business Tools > Staff rota.
Choose an active Connecteam schedule. The page reads up to 100 shifts for the
next 30 days and shows UK times. Accepted bookings have a Staff rota shortcut.
Each accepted booking date can be explicitly exported as one unpublished,
unassigned draft shift, with the booking reference, event times, venue and theme.
Assign staff and publish in Connecteam. No live shift is created by opening a
page, accepting a booking or running tests.

Export records prevent duplicate submissions. An uncertain/failed response is
marked check_required and blocked from automatic retry; inspect Connecteam
before resolving it. Booking changes are flagged against the saved export,
but changes and cancellations must be applied manually in Connecteam. This
initial integration does not automatically update/delete shifts or sync staff
names. API write access is only verified when an administrator exports a real
booking. Keep API keys out of Git.

## Event-day dashboard

Open Dashboard > Business Tools > Event day. It defaults to today's UK date,
with a date picker for other days. Event cards bring together kiosk launch,
waiver links, member lookup, moodboards and existing loyalty QR codes. Only
public events show waiver and loyalty tools; closed events cannot launch a
kiosk. Accepted booking dates include details, payments and staff-rota links.
Cancelled/nonaccepted linked events are excluded. Loyalty totals exclude
reversed visits; waivers are matched by their saved event name and date and
are explicitly not an attendance count. Loading the selected Connecteam rota
is optional and read-only, showing up to 100 shifts and assignment counts for
the selected UK day. This page never creates shifts or awards loyalty points.


## Forms, giveaway and scheduled offers

### Native forms (replaces the client Cognito links)

Open Forms & seasonal offers > Create and manage native forms. Create giveaway,
photo/video consent or seasonal booking drafts. Set actual rules/permissions,
optional UK opening and closing times and up to ten extra questions. Use
**Pause & edit** and **Save & reopen** to update a published form, or **Close form**
to stop new responses and keep existing ones.
Published/open forms appear in client and admin Rewards and seasonal Bookings.
No giveaway rules or photography permissions are guessed or auto-published.

Giveaway/media submissions require verified client sign-in. Giveaway entries are
limited to one per account per form, not guaranteed one per person. Media forms
require authority declarations and consent to the saved wording, accept one to
three JPG/PNG/WebP/MP4 files under 10 MB each, and store uploads in the database.
Photo submissions have a 32 MB request limit; the overall upload limit is 100 MB
to accommodate seasonal design uploads. Media downloads require the submitting
client or an authenticated, unexpired admin session; uploads are not public or
automatically published. Database backups include these private files.
Customers can view their submissions from Rewards; admins view entries from
the form editor. Every submission preserves its accepted wording and answers.
Consent withdrawal enquiries use Contact us with the submission reference.

Seasonal forms reuse the full booking form and save their additional questions,
title and wording in the booking's event_schedule. Requests appear in Bookings
and the native form's submissions view. Existing booking prices, promotions,
payment workflows and status notifications continue to apply. Native submissions
do not automatically import historic Cognito entries. Incident and collision
reports are now native admin-only forms. Screenshot-based draft templates are available for Quarterly
VIP Give-away, Photography consent and Halloween promotion. Review dates and
travel wording before publishing: the supplied giveaway refers to Doncaster,
while the portal business address is London. The editor supports text, textarea,
number, date, checkbox and select questions. Photo templates collect repeatable
participant permissions, event details, acknowledgements and a typed signature.
The giveaway template captures age and eligibility declarations and a separate
Yes/No marketing preference; the latest recorded preference is used for marketing
recipients, and an unsubscribe continues to override opt-ins. Seasonal bookings
accept up to six private JPG/PNG/WebP design images, at most 15 MB each, with
admin-only downloads from their native submissions view.

### Legacy external forms and promotions

### Local client portal preview

To preview without sending an email verification code, set `FLASK_DEBUG=1` and
`CLIENT_LOCAL_PREVIEW=true` in your local `.env`, restart the app, and visit
`http://127.0.0.1:5000/client/login`. Choose **Preview portal locally**. This
creates a separate `portal-preview@example.invalid` test account in your local
database; it does not sign in as an existing customer. The option requires debug
mode, a loopback connection and a localhost host, and is disabled whenever the
`RENDER` environment variable is present. Do not enable these flags on the server.
Preview form submissions still write to the local database. Remove the preview
flag and restart when finished.

Client and admin Rewards now display published native giveaway and photo/video
consent forms. Native staff incident and road-traffic reports are available from
Dashboard > Business Tools > Forms & seasonal offers. Reports have server-side
required-field validation, CSRF protection, immutable submitted details, typed
signature fields and private evidence downloads. Up to six JPG/PNG/WebP images
are stored per report, at most 15 MB each. Reports and media require admin access;
database backups include the evidence. The road collision fields are a new
template rather than a transcription of the original form. Historical submissions
stay in Cognito Forms and are not imported automatically. Older external form
definitions are retained, but client seasonal links now use native forms.

Participant profile photos stay private when saved. The responsible adult can
sign a release for each image and choose social media, the CL Paints website,
and promotional publications independently. Staff can copy a permission link
from the photo gallery. Website placement requires website permission and admin
approval. Clients can withdraw a release from **Upload photos** in the portal.

Scheduled hourly discounts apply to new internal booking requests submitted
within the configured UK-time start-inclusive, end-exclusive interval. The
largest active saving wins; discounts do not stack and rates never fall below
zero. The saved quote stores the promotion and effective hourly rate. Existing
bookings keep their prices, travel and pitch-fee rules remain, and external
Cognito forms require separate pricing configuration. An estimate opened
before an offer starts or ends is recalculated on submission.


The studio Community gallery is available to signed-in clients at
`/client/community-gallery`. Sharing is optional: submissions begin as pending
and show a chosen display name or "Anonymous painter", never the account email.
Admins review submissions and reports at `/admin/studio-gallery` (also linked
from the dashboard). Creators can withdraw their own designs; favourites and
reports are account-scoped. PNG photographs are validated, bounded, and stored
in the application database alongside account ownership and moderation status.
Database backups therefore include gallery images. Apply `db-upgrade` to add the
gallery tables before deploying the application.
No historical browser-saved designs are uploaded automatically. Studio sharing
uses supplied templates and the illustrated character; there is no photo-upload
control. Admins should inspect the image, title and display name before approval.
The separate local design gallery still saves only on the current browser.

Wedding fair kiosk form: in Admin → Kiosk, use **Create wedding fair form**,
select it, enter the staff PIN and start the kiosk. Event waivers are optional. Visitors enter first
name, last name and email; wedding date/year, venue and guest estimate are
optional. Contact permission is recorded with the submitted terms. Entries
are available under Forms → Your forms → View submissions.

The wedding template queues one pricing and booking information email per
entry, due four hours after submission. No immediate receipt is sent. Email
uses the saved business hourly rate, minimum hours and public app URL. Queue
records are stored in the `wedding_followup` table created by `db-upgrade`.
Active app workers check every 30 seconds and claim
jobs atomically before sending. Existing marketing unsubscribes are honoured;
these enquiries do not subscribe visitors to general marketing campaigns.
Recent delivery states are shown under Admin → Kiosk. Failed deliveries retry
up to three attempts, 15 minutes apart. An uncertain provider exception needs
review rather than automatic resending.

Edit the wedding email at **Communications → Wedding follow-up**. The subject
and message support the listed name, pricing, contact and booking placeholders.
Preview changes without sending, then save to update queued and future emails.
The contact explanation and unsubscribe link are always appended automatically.
The default subject names Aston Hall Hotel Wedding Fair. A custom saved subject
is retained. On kiosk forms, two minutes of inactivity shows a 20-second warning;
visitors can continue or clear the form. Expiry clears visible answers, invalidates
the previous submission token and reopens a fresh form. Repeating the same email
on the same wedding form updates the enquiry and keeps the original follow-up
due time, including when the email has already been sent. Existing duplicate
queued emails for that form/address are suppressed when processed.

Keep the web service running for timely email delivery. Sleeping or stopped
hosting cannot deliver at the due time; overdue jobs send when it resumes.
An external scheduler can also run `flask --app app send-wedding-followups`
every minute against the same database and email configuration. Run tests with
`python -m unittest test_kiosk test_wedding_followups test_native_forms`.

For account setup, sandbox testing and server configuration, see [SumUp setup](SUMUP_SETUP.md).

### Event cash-up and revenue sharing

Open **Cash-up & revenue sharing** from a booking's details, activity or Payments
page, or use its cash-up link in Event day. Records are admin-only and separate
for each event date. The booking must be confirmed to enter counts; events marked
completed can still be cashed up.

Save the opening till float and safe count with both checks and the checker's
name. At closing, enter cash/card takings, refunds, internal till/safe movements,
other cash movements and organiser transfers by method. The agreed organiser
percentage defaults from that event day's revenue-sharing arrangement. Expected
sharing uses cash and card takings minus refunds, excluding opening floats.
Record who received transfers and any reference or receipt details.

The live preview shows expected till/safe balances, over/short differences and
sharing still unpaid or overpaid. Drafts can be saved during an event; closing
requires the event day to have finished and both counts to be checked. Explain
cash discrepancies and other movements in the notes. Corrections to a closed
cash-up require a reason and retain all previous revisions in admin history.
These figures do not automatically post client payments, alter invoices, move
money or change the booking's confirmation/completion status.

### Daily handovers

Open **Daily handovers** in admin navigation, or open the sheet for the selected
date from **Event-day tools**. Each date has one current sheet with a manager
name, business planned for the day, AM/PM notes, incidents/actions, next-shift
follow-up and staffing rows (names, roles, shifts, attendance, breaks and cover).
Confirmed bookings for that day link to their details and cash-up.

Save a draft during AM and return later for PM. To complete the sheet, fill in
both handover sections and explicitly record incidents or select no incidents.
Every save retains a revision. Completed-sheet corrections require a reason,
and stale forms cannot overwrite another manager's save. Handovers and their
staffing/incident history are admin-only. Use the date picker to revisit older
records; future sheets can be prepared as drafts.

The Dashboard's **Today & daily actions** panel brings together today's confirmed
bookings, handover status and staffing, bookings awaiting payment, finished event
days needing cash-up, and unresolved cash-count or organiser-sharing differences.
Dates use Europe/London time. A cash-count review records the reviewer and their
explanation in a new revision without altering money. Unpaid/overpaid sharing
remains flagged; correcting cash-up figures clears the previous review.

Handovers also record separate AM/PM managers and planned versus actual staff
shift times. A receiving manager can acknowledge a saved completed handover;
subsequent content corrections require fresh acknowledgement. Existing sheets
and staffing entries continue to work without the additional fields.

Use **Print / save PDF** on a saved handover or cash-up to open an admin-only
report of its saved revision, then use the browser's print dialog. Reports retain
manager/checker names, times and correction notes; unsaved edits are not included.
Handover and cash-up editors open as large scrollable pop-up sheets with section
shortcuts. Handover staffing uses labelled cards for each person, with paired
planned/actual shift fields. Cash-up groups sales, refunds, cash movements,
organiser transfers and physical closing counts. Both layouts adapt to phones.
Closing a sheet retains unsaved entries while you stay on the page; reopen it
with the Open sheet button. Save before navigating away. Without dialog support,
the forms remain available directly on the page.

Cash-up can count individual GBP notes (&pound;50, &pound;20, &pound;10, &pound;5)
and coins (&pound;2, &pound;1, 50p, 20p, 10p, 5p, 2p, 1p) for the opening float,
opening safe, closing till and closing safe. Enter quantities, not monetary
amounts. Enabled counters calculate the corresponding cash total, which is also
recalculated by the server when saved. Manual totals remain available for older
records. Saved breakdowns appear in printable cash-up reports.

When the opening float and closing till have denomination counts, **Put the float
back** shows the quantity available to return for each denomination, shortages
needing change/top-ups, and remaining counted till cash. The target is the
original opening mix. This is an allocation guide and does not automatically
record a transfer or include cash already moved to the safe.

The daily handover includes an **Event-day cash-up** section for all confirmed
booking dates. Each event opens its existing cash-up inside the handover, with
opening/closing checks, denomination counters and float-return advice. Cash-up
saves do not navigate away from unsaved handover notes. A status refresh enables
handover completion once every event's cash-up is closed; the server checks this
again on completion and acknowledgement. Drafts remain available while cash-ups
are in progress. Public and private events both require reconciliation. Dates
without confirmed events do not require cash-up. Marking a booking completed
also requires a closed cash sheet for every event day.
Saved handovers retain references to the cash-up revisions used at completion.

The existing cash sheet now includes **Invoice payment reconciliation**. Select
full payment, partial payment, unpaid or no client invoice expected. Select
already-recorded booking payments (including verified SumUp receipts) instead
of entering them again. The saved reconciliation keeps the receipt IDs, methods,
amounts, dates, checker and balance at the time of reconciliation.

For new receipts, enter amounts split across cash, card/SumUp and bank transfer,
with the receipt date and invoice/reference. These are manually verified receipts:
confirm you checked the bank/provider/cash evidence. They are posted to the client
ledger once, in the same database transaction as the saved sheet revision. New
receipts cannot exceed the outstanding booking balance. Creating a reconciliation
does not change the booking status or send an email.

If no physical cash was handled, reconciliation closes the event sheet after
the event finishes without inventing zero till/safe counts or changing the shared
safe balance. For cash handled, save opening counts first, reconcile invoice cash,
then complete the existing closing counts. Cash allocated to the till/safe after
opening is included automatically in its expected closing balance, separately
from sales and organiser revenue sharing. Do not repeat it in sales or other cash
in. Existing cash payments may be marked already accounted for, or allocated once
to a till/safe after opening. Reusing the same cash receipt on another sheet is
blocked. Keep using the shared-safe opening/closing continuity checks for physical
cash sheets; this change does not replace them with independent event safes.

Invoice reconciliations are audit snapshots and cannot be resubmitted as another
receipt. Use Payments for later ledger corrections; physical closing corrections
retain invoice allocations. Card/bank payments do not change expected cash.

### Cash movement journal

Use **Finance & reports → Cash movements & history** to review event cash sheets
and record physical transfers when no event is running. For a till top-up, choose
Safe → Till (or Bank → Till for a cash withdrawal), enter the amount, reason and
checker. Recording a transfer changes expected cash balances, not sales income or
client payments. With no prior physical close, record initial till/safe counts once.
The journal uses the latest physical cash close and subsequent transfers, with
date filters and paginated history. Each event entry links to its full revisions.

An open/draft event cash sheet blocks off-event transfers; enter movements on that
sheet instead. The next opening must reflect non-event transfers, including safe
withdrawals and till top-ups. Reload if another record changed the balances.
New journal records use their actual recording time and cannot be edited/deleted;
correct a transfer with an explained reverse transfer followed by the correct one.
Closing counts used by later journal transfers are protected from edits; record
an explained adjustment transfer rather than rewriting that baseline. Expected balances are not independent counts:
count the physical money before moving it. Bank/other sources are cash movement
counterparties, not a bank-account balance or expense ledger.

The journal also includes **Till float & denomination count**. Set the default
quantity of each GBP note/coin, then save a separate physical till count. Totals,
shortages and surpluses are calculated per denomination: surplus notes do not
replace missing coins. Targets and counts retain their checker, timestamp and
quantities in history. Counts do not overwrite expected balances or create money
movements; a discrepancy requires an explanation. Subsequent cash movements or
event activity mark old counts as needing a recount. Closing denomination counts
from event sheets are used when newer than a standalone count. Record actual
top-ups and change movements separately in the cash journal.

In **Bookings > Manage request**, eligible unconfirmed requests have a **Delete
non-confirmed booking** option with explicit checkbox confirmation. Confirmed or
previously confirmed bookings and requests linked to payments, SumUp checkouts or
invoices, cash-ups, events, completion records or staff shifts are protected.
Deletion removes request-only messages, documents and form responses, preserves
the client account and other bookings, and detaches retained import receipts.

New cash-ups show the most recent saved closing safe check across bookings,
including its amount, checker, time and recorded denominations. The new opening
safe must match that closing amount exactly; there is no discrepancy override.
The server rechecks the baseline on save and retains its revision reference in
the opening record/report. The first opening without any prior close establishes
the starting count. Correcting an earlier closing safe to a different amount is
blocked if that would break a later saved opening check. Existing historical
openings are not rewritten.

### Correcting imported historical finances

For imported bookings (including upcoming events), bookings whose dates have all
finished, or zero-price bookings with recorded payments, open **Payments & deposit >
Correct imported / historical booking figures**. Enter the corrected event price
and travel charge, then optionally add an **additional missing payment already
received** with its original date, method (SumUp, Cash or Bank transfer) and receipt
reference. Do not enter a cumulative total already partly recorded in the ledger.
Price-only corrections can leave the additional payment at zero.

A reason is required and retained with before/after figures in admin history.
Existing ledger entries, signatures, dates and booking status are preserved; a
correction neither charges a card nor sends a client email. Client-visible totals
and balance update, with a booking change record. Stale forms and repeated saves
cannot duplicate the historical receipt. Unresolved online checkouts must be
reconciled first. Corrections do not amend external SumUp invoices. Historical
financial correction records also protect a booking from deletion.

### Client portal notifications

Booking edits under review and admin booking messages send automatic email notifications even if optional booking emails are disabled. Message notifications use a No-reply subject and direct clients to sign in to their booking conversation. Failed sends preserve the booking/message and report the failure to the admin.

### Passkey sign-in

Passkeys use `https://cl-paints-waiver.onrender.com` by default. Set `PASSKEY_ORIGIN` to override it for a different public HTTPS origin (scheme and hostname, plus a port if needed); an explicitly empty value disables passkeys. Install the Python dependencies in `requirements.txt` and restart the app. Passkeys are bound to that origin. Keep the production hostname stable so enrolled credentials remain usable.

Clients can enrol in Account settings. Named staff and the owner can enrol under Manage passkeys after signing in. Enrolment and removal require a recent sign-in. Face recognition, fingerprints and device PINs are handled by the device. The portal stores public-key credentials. Existing email code, staff PIN and owner sign-in methods remain available.

Choose **Sign in with a passkey** and approve your device’s prompt. Staff with admin access and the owner use the same passkey button at `/admin/login`. The owner password and recovery are at `/admin/owner-login`. On the general CL Paints Android app (0.3.0+), a passkey tap opens a secure browser sheet and starts the prompt automatically. A retry is available if the browser needs a tap or you cancel. In version 0.3.1+, Chrome Auth Tab returns to the app using a verified HTTPS callback. **Return to CL Paints** is available if the browser stays open after sign-in. Setup resumes after a required fresh login. The separate till/POS app and till-only accounts use their assigned PIN.

Run `python -m unittest test_portal_passkeys -q` for real signed WebAuthn verification tests. With Edge and the test-only `websocket-client` package installed, run `python -m unittest test_portal_passkeys_browser.PasskeyBrowserTest -q` to create and authenticate browser credentials using a virtual authenticator. Physical fingerprint/face prompts must still be checked on the intended device; tests never collect biometric data.

Clients can change their sign-in email in Account settings by verifying both inboxes. The account ID and signed waiver details are retained, and older client sessions are invalidated. Clients who have lost access to their old inbox should contact CL Paints for identity verification and recovery.

### Staff rota, event checks and countdowns

From **Dashboard → Business tools → Staff rota & event checks**, open the
existing **Staff clocking & timesheets** area to assign staff per event date
and, optionally, add planned start and finish times. Staff can see their
confirmed assignments under **My rota**. The portal checks for overlapping
planned shifts. This rota is independent of the optional Connecteam draft
export: imports and exports do not assign portal staff or send reminders.

The staff check rules screen stores a separate manager-entered address per
staff record. Select multiple staff records or opt into all assigned staff.
Each eligible recipient receives a separate email. Rules can link multiple
saved Equipment checklists and the published party checklist for the booking,
plus optional custom tasks. Each linked checklist has its own staff-only email
link. A missing or unpublished list prevents sending; party links show only
task text, not booking pack documents or notes. Schedule a reminder in minutes,
hours, days, weeks or
calendar months before the event starts. Add a separate rule for each reminder.
Use **Test with sample event** to see the timing and wording without sending.
All rules are paused on creation, edit or restoration. Enable each rule
explicitly. No customer email settings are changed.

Only active staff with a current assignment to a confirmed booking or a dated,
unarchived standalone event with a start time and a saved staff email can receive
a reminder. An event moved to a different date or venue needs its
assignment reconfirmed. An identical reminder for the same assignment, event
start and due time is suppressed. Past due dates are not backfilled on enable.
The existing email worker and `flask --app app process-email-deliveries`
can process staff reminders. The e-mail button opens a staff-only checklist;
staff sign in with their own clocking link if needed. Clicking a button alone
does not record a response. The owner can review checklist replies and provider
acceptance in the staff check rules screen.

Upcoming bookings show a countdown to their exact UK start. The selected till
event counts down to the start, then switches to time left before the finish.
It uses green above 15 minutes, amber for the final 15 minutes, and red from zero
onward. The same thresholds apply after confirmed extra time changes the finish. Seconds are shown for the
final five minutes. After zero, it says the event time ended. Verified extra
time is taken from the existing confirmed booking schedule and shown with the
new finish. Pending payment or a paid extension awaiting review does not
move the timer. The till refreshes timings every 20 seconds while visible
and when the app comes back into view.

A linked till event uses its booking-day times. For a standalone event set
the start and finish under **Events**. For a confirmed booking without a
separate trading event, use **Track a confirmed booking (timer only)** under
the daily till. That selection never links a sale or loyalty to the booking.
With no selected event or tracking selection the daily till shows no countdown.
These controls also apply inside the Android till app; they do not open or
close events, or change checkout or sales.
