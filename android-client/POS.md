# CL Paints staff POS for Android

The `pos` module builds a separate **CL Paints POS** app for Android 8 or newer.
It opens the authenticated staff till at `https://my.clpaints.com/admin/pos`.
Deploy the server changes and restart it before using the app; startup creates
the `pos_sale`, `pos_product` and `pos_refund` tables and upgrades existing till
records. The existing client app remains a separate application.

## Included

- Named cashier and manager sign-ins, with the existing portal administrator kept
  as a management route. Staff enter only their allocated PIN, not a username or password. Cashiers sell library items. Managers can
  manage items, refund payments and close day-end reconciliations. Each new sale
  retains the staff name and flags custom items.
- Search existing waivers by adult name, participant name, email or waiver reference.
  Results show participants, event, expiry and status. Archived waivers are excluded;
  expired or otherwise invalid waivers cannot be linked to a sale. Linking consent
  does not record attendance, award points, or extend consent.
- A shared item library with saved GBP unit prices, search and tap-to-add tiles.
  Open **Manage items & saved prices** to see the saved-item list and
  create categories. Use **Add item** or **Edit** to open the item editor.
  Assign a category, enter variations one per line and choose a tile colour
  for the item and its variations. On the till, tap an item with variations
  and then choose its variation in the pop-up.
  Edit price, category and tile colour directly in the saved-item list.
  Use **Edit** and **Queue changes** for other fields, then select
  **Save all changes** to publish the queued edits together.
  Use **Rearrange tiles** to drag items into place and choose two or three
  columns. **Save tile order** shares the layout across tills. New items
  appear after the saved order.
  Optional stock on hand is shared across an item's variations. The tile shows
  a warning at or below the configured threshold until stock is replenished.
- Repeated taps increase basket quantities. Edit quantities or remove basket
  lines as needed. Unit prices are read-only. Managers enter a custom item's
  price when adding it. If a saved item's details change during a sale, remove
  that line and add the item again from the library before checkout.
- Item tiles use larger touch targets. On desktop, the library has the browsing
  area to itself, beside the basket. Waiver lookup is at the top of the basket;
  typing a name, email or reference opens results above the other till panels.
  Matches show names, linked email, waiver reference, consent status and participant
  selection. Choose a valid waiver to link it. Click outside, Close or Escape to
  dismiss results; Arrow Down moves from the search field to a result.
- The Item library, Basket and Sale history share the same workspace on phones
  and desktop. On narrow screens the panels stack in that order. When the screen
  is wide enough, the library and history sit beside the basket. In-page
  shortcuts on narrow screens jump to each panel, and Waivers opens the search
  field in the basket. The Basket shortcut shows the current item count and total.
- Basket lines have plus/minus quantity controls and item tiles show the quantity
  already added. Event, loyalty and email receipt options expand in the basket;
  the **Till event** bar above the basket links the till to one event for both cash-up
  and loyalty. A sole open event today is linked automatically; with multiple events,
  choose once and the browser session remembers it across sales. A closed event or
  a new day resets the link. Participant checkboxes appear only for a linked waiver and an
  eligible open public event. Choosing a private event or daily till clears loyalty
  recipients while retaining the cash-up selection. Held baskets use the till's current
  event instead of changing it. The server derives loyalty eligibility again on submission.
  The summary shows the current selection. Cash shortcuts set the tender to
  the exact total, GBP5, GBP10 or GBP20 and calculate change without completing
  the sale. Staff and day-end links are in the till header's Tools menu.
- Cash received recording, recent sales, and sale details with an optional waiver link.
- Cash payment opens inside the basket. Enter the tender, check live change and
  complete the sale. The confirmation shows change for 30 seconds or until
  **Next sale**. Managers can export CL Paints cash sales from History as CSV.
  SumUp's public sales API provides read access, so cash sales recorded in the
  CL Paints till are available in the CL Paints history and cash export.
- Optional email receipts: select **Customer wants an email receipt**, confirm the
  email address, and complete payment. Linked waiver emails are prefilled without
  opting the customer in. Cash receipts send when recorded; card receipts send
  only after verified payment. Receipt status and send time are saved on the sale;
  failed sends can be retried from the saved sale or cash confirmation. These use
  the portal's existing email service and outgoing-email history.
- Paid sales can award loyalty directly to the individuals being painted. Link
  their waiver, select today's open public event and tick the relevant members.
  Individual waivers select their sole member automatically. Cash completion or
  verified card payment records the point in the existing loyalty visit ledger;
  QR check-ins and other sales cannot award a second point at that event. Balances
  remain capped at three. Mark the face-paint item **Eligible for free face paint**
  in the library. Link the participant on the waiver and add the item to the basket
  to automatically discount one eligible paint at three points. A fully discounted
  basket is recorded as a loyalty sale.
  Till and event loyalty logs link the award back to the sale. A member without
  a portal account is linked to an account under the waiver's responsible email.
- Searchable, paginated sale history stores items, unit prices, total, tender/change,
  payment status and optional waiver/participant links. Search by sale number,
  transaction reference, waiver reference, email or names. Client profiles and
  waiver details link to the matching till history. Customer names at sale are
  retained even when the linked waiver is subsequently edited or archived.
  The default view includes both cash and verified card sales, with payment labels
  and Cash/Card/Loyalty filters. Card attempts awaiting verification appear in a
  separate recovery list and are not included in completed-sale totals. Opening
  a pending sale starts an automatic payment check. Cash is recorded in CL Paints;
  it is not automatically uploaded as a SumUp cash transaction. Managers can use
  **Export cash sales CSV** for reconciliation, or record cash separately in the
  SumUp Business app using its cash payment option.
- Direct Solo Lite reader payments inside the Android POS, persistent pending sales
  and server verification. The separate SumUp app is not required by this APK.

The app needs an internet connection. Use the **Newly completed** filter to
see POS waivers from the last 24 hours. Results update while the search is open.
The Participants page updates its list and counts in place.

### Cash accounting exports

Managers can open **Sale history → Cash accounting export**, choose a UK date or date range, review transactions and prepare a batch. Only paid cash sales and completed cash refunds are included. Sales use the sale amount, not the cash tender or change. Refunds are separate negative transactions on the refund date, so a refund after an earlier export appears in a later batch without changing the old file. Card sales are excluded to avoid importing card income already recorded by SumUp.

The standard CSV columns are Date, Description, Amount, Currency and Reference. Column headings and date formats are configurable and reused from the latest active batch. Currency and Reference can be omitted; source references remain in Description. SumUp's public guide confirms transaction CSV imports but does not specify the template schema. This default file is not yet certified against the user's SumUp account: obtain the **Transactions → Import transactions** template (not the product/item import template) and match its format before use. No automatic upload or tax categorisation is performed.

Prepared batches reserve each source transaction with a database uniqueness constraint. Re-download a batch to retrieve the same saved file; only mark **Imported** after SumUp confirms success. This is a manager-recorded status, not a confirmation received from SumUp. Do not upload the same batch twice. An unused prepared batch can be cancelled to release its transactions for a replacement; an imported batch cannot be cancelled. Cancelling does not undo any external import. The app creates its export tracking tables at startup.
Till sales remain separate from booking payments and invoices.
Confirmed sales and refunds now feed daily handovers
and cash balances. Choose the trading event at checkout to allocate transactions
to its booking cash-up. Enter only additional non-POS takings in the manual fields;
the linked POS figures are included automatically. Unallocated sales still appear
in the daily handover. Saved handovers and cash-ups retain their financial and item
snapshots; later transactions require a new handover revision or cash-up correction.

Open a saved paid sale to refund all or selected remaining item quantities. Refunds
use the original unit prices and payment method, require a reason, and retain their
time, operator, items and status. For cash, confirm that the money was returned.
For cards, the server verifies the original merchant transaction then requests the
refund through SumUp. The API key must have refund permission. If a response is
lost, use **Check refund with SumUp**; an unresolved refund blocks another request.
Only confirmed refunds reduce takings, on the UK date the refund is recorded.
Failed and unconfirmed transactions remain visible in the daily transaction log.

Daily handovers, event cash-ups and saved printable reports include cash/card
sales, cash/card refunds, net takings and a breakdown by item and original unit
price, showing quantities sold/refunded and monetary totals. Refunds do not
automatically reverse loyalty history; use the existing event loyalty correction
workflow when an award also needs correcting.

There is no receipt printer integration, offline queue or Play Store release yet.

## Staff and day-end setup

Restart the server after deploying these changes to create the staff, held-basket
and reconciliation tables and upgrade existing sale/refund/product columns. No
default staff PINs are created. Sign in as the portal administrator and open
**Staff accounts & permissions** in the admin menu (also under Tools > Staff
in the till). Create a named account, allocate its unique PIN and tick its allowed
portal areas. Existing accounts are expandable for editing. An enabled account
with no selected areas can sign in but cannot open portal tools. Till management
also grants point of sale; other areas are independent. Client profiles include
linked client history, as stated beside that permission. Owner settings, backups,
staff management and cross-portal search remain administrator-only.

Staff use `/admin/staff/login` or the existing `/admin/pos/staff/login`. Their
workspace, sidebar and phone menu show only their assigned areas. Till-only
cashiers still land directly in the till. Server checks protect GET, POST, JSON
requests and private attachments; permission edits and disabled accounts take
effect on the next request. Existing cashier/manager accounts retain only their
previous till permissions until edited. PINs still have no minimum length, are
hashed and unique, and repeated failures are throttled. Staff expire after 30
minutes idle or eight hours signed in. No administrator session is granted by a
staff PIN. The Android app's Admin tab opens their permitted workspace.

### POS passkey sign-in (Android preview 0.3.2 or later)

The POS app uses the existing CL Paints owner and eligible staff passkeys.
Choose **Sign in with a passkey** from the till or admin sign-in screen. Android
opens its secure browser prompt at the already configured passkey portal origin
(default `https://cl-paints-waiver.onrender.com`) and returns automatically to the
POS app on `https://my.clpaints.com`. Existing fingerprints, face recognition or
screen-lock passkeys remain valid at the same relying party. No passkeys are
copied to the till, and the SumUp merchant sign-in remains separate. Staff who
have only till permissions still use their PIN, in accordance with the existing
portal policy; all report/management permissions are checked on the server.

To add or manage a passkey, eligible staff and the owner can select **Biometric
sign-in / passkeys** in the existing Admin menu. The browser may ask for your
usual sign-in again before adding/removing a credential. Approval is required
on the authenticator and password/PIN fallback remains available. Use a personal
device for staff passkeys rather than sharing the same device unlock credentials.

Install the matching 0.3.2+ POS preview only after the server update is deployed.
The old POS and ordinary client app are unaffected; the portal passkey feature
must remain configured on its current public hostname. The POS browser handoff
supports that existing Render origin or `https://my.clpaints.com` only. No
Android signing-certificate changes or new Digital Asset Links delegation are
needed for POS because this flow uses the secure browser, not WebView WebAuthn.

Before using it at an event, verify owner and staff passkeys on the physical
phone/tablet (including cancellation, PIN/password fallback, reports permissions,
and sign-out); separately verify SumUp reader pairing and a supported sandbox
checkout. The code changes alone do not establish actual hardware operation.

Use **Hold / resume baskets** to save a named basket while serving another customer.
Items, waiver selection, receipt preference and selected events are retained in
the database under the current sign-in. Hold or clear the current basket before
resuming another. A resumed basket keeps its sale token, including after a page
refresh, so repeating checkout returns the same saved sale. Previously resumed,
unsold baskets remain recoverable from the list.

Managers can set a category and **Quick item** flag in item management. Library
search, category and **Quick items only** work together to narrow the item tiles.

Open **Day-end** to compare the POS ledger with the physical cash count and the
SumUp net card total entered from the merchant report. Compare the same UK date,
before processing fees. Include non-sales cash added, removed and banked. Cash
and card differences are calculated live; closing requires checked counts and an
explanation for differences. Every save creates a retained revision. Later till
transactions invalidate the earlier reconciliation until a new revision is saved.
Daily handovers with till activity require a current closed reconciliation.

Refunds offer their own optional email receipt, using the original address when
available. Sending is logged and failed receipt emails can be retried without
repeating the refund. Refunds against a POS loyalty award are flagged **Needs
review** in the sale and manager queue. A manager records the review outcome;
actual point corrections remain in the portal administrator's event loyalty
ledger so other visits and free-paint cycles stay consistent.

See [tablet acceptance checks](TABLET-TESTING.md) for the physical device flow.

## Booking extensions at the till

Open **Add booking time** from the till or from today's confirmed booking on
**Event day**. At the agreed finish time, stop painting and check that the staff,
venue and next booking allow you to stay. Select the client and booking day,
agree the duration and price in 15-minute blocks, then take the card payment
with the usual SumUp reader. You can request an email receipt before paying.

Resume when the sale confirms the extension and displays the new finish time.
If payment still needs verification, reopen the saved sale to check it. If the
payment is confirmed but the extension requires review, leave painting paused
and ask a manager to resolve it from that sale, including refunding it if the
extension cannot go ahead. The sale is linked in booking details, Payments and
booking activity. Clients can view their receipt in their booking.

In **Settings → Booking pricing**, set the charge per 15 minutes or leave the
field blank to use a quarter of the standard hourly rate, rounded to the penny.
Extra time is recorded as till income once and displayed separately from the
original booking balance.

## SumUp configuration

Configure these **on the server**, outside Git:

```text
SUMUP_API_KEY=<key with transaction read access for the intended merchant>
SUMUP_MERCHANT_CODE=<CL Paints merchant code>
SUMUP_POS_AFFILIATE_KEY=<affiliate key registered to this Android app ID>
SUMUP_POS_APP_ID=com.clpaints.pos.preview
```

The debug APK uses `com.clpaints.pos.preview`; release uses `com.clpaints.pos`.
Register the matching ID and update the server setting before switching builds.
Only the affiliate key is passed to the device; the API key stays on the server.

Install the updated POS APK over the existing preview. Tap **Card** on the till to
prepare the sale and open the reader. If the SumUp screen stays closed, tap
**Open card reader** on the sale. On first use, sign in to the intended CL Paints
merchant's SumUp account. If there is no saved reader, the app opens SumUp's reader
settings. Turn on Bluetooth, allow the requested permissions, select the Solo Lite
and return from reader settings to continue the same sale. The
app checks the SDK merchant code and GBP currency against the server before
starting checkout. A mismatched account is blocked before charging; use
**More > Sign out of SumUp**, then activate the reader and sign in again.

Payments use the native SumUp reader SDK 7.1.0. SumUp's payment UI appears
within the POS application. Reader connection, battery,
firmware updates and pairing are available under **More > SumUp card reader**
after sign-in. Native merchant login uses the account's default merchant; use a
managed user for the intended merchant if the account has multiple merchants.
The SDK handles login credentials, not the portal. No API secret is in the APK.

Deploy the server update before using the new APK. After the till prepares a sale,
the Android app opens SumUp from the trusted payment page. Earlier POS APKs can
use the **Open card reader** link on that page.

After checkout, the till checks payment with SumUp immediately. The server also
retries pending card payments while the site is running, including after the till
closes. Older pending payments are checked less frequently. A verified success
shows **Payment successful** and the amount paid for five seconds before returning
to the till for the next customer. Opening an older paid sale from history does not
start this countdown. Pending or failed payments never show a successful confirmation
or automatically return to a fresh sale. A manual **Check payment with SumUp** button
remains available if automatic verification cannot complete. Reader payments already
in progress no longer trigger the unstarted-sale timeout.

An SDK result or callback alone
never marks a sale paid: the server checks the merchant-scoped transaction's
reference, successful status, currency and exact amount. A payment launches only
once from the sale; Android also remembers launched references. When interrupted,
declined or cancelled, inspect SumUp before creating another sale. Reopen pending
sales from Recent sales to retry verification, including after an app restart.
If the launch page is lost before opening SumUp, check the merchant dashboard
before creating a replacement; the original remains pending rather than charging again.

## Build and install

From `android-client`, with JDK 21 and Android SDK 36:

```powershell
.\gradlew.bat :pos:testDebugUnitTest :pos:lintDebug :pos:assembleDebug
```

Install `pos/build/outputs/apk/debug/pos-debug.apk` on the Android device.
The Android preview GitHub Actions workflow also produces the separate
`CL-Paints-POS-Android-preview` artifact after these changes are pushed.
This is an unsigned-for-production preview, not a Play Store submission.

Before live use, test on a physical Android device with the Solo Lite: staff
login/expiry, searches, cash totals, consent links, card approval/decline/cancel,
first-use SumUp sign-in, wrong merchant, denied Bluetooth/location permissions,
double taps, loss of connectivity, app termination during payment, return
callbacks and successful verification. Use SumUp's supported sandbox setup
first. No live device payment has been established by adding this code.

Server regression tests: `python -m unittest test_pos -q`.

References:
- https://developer.sumup.com/terminal-payments/readers/solo-lite/
- https://developer.sumup.com/terminal-payments/sdks/android/
- https://developer.sumup.com/api/transactions/get/

## Optional staff home-screen widgets (Android)

Long-press the Android home screen, choose **Widgets → CL Paints POS**, then add
**Staff shortcuts** or **Event countdown**. The shortcuts open the existing
authenticated till, waiver search, event-day workspace or staff home. Staff
permission grants remain unchanged; unavailable areas are still blocked.

The countdown displays only an anonymous start/finish timer, not names,
locations, customer/waiver/health records, payment details or QR codes. A till
selection takes priority. Otherwise it shows the current or next event available
to that staff account; POS-only accounts retain today's till scope. If events are
ambiguous, open the till to choose. Future booking/event timing is only included
when the existing account grants the corresponding bookings, event-day or
public-events access. No new access is granted.

The widget uses the existing sign-in, refreshes when the app opens, on supported
launcher updates, and through **Refresh**. It does not keep the 30-minute idle
session alive. The native chronometer ticks from the last authorised timestamp;
server changes (including paid extensions, cancellation and session state) and
colour/phase transitions are best-effort as Android may defer background updates.
The sync time is always visible. The anonymous cached summary is cleared on
logout/navigation to sign-in, expires with the session, and is never written
with credentials; open POS to sign in and obtain fresh details. No extra
location, notification or exact-alarm permission is requested.

Native widgets require a new POS APK installation; server/web deployment alone
does not add them. Device verification: add each widget, open all four routes
on a phone and tablet as a restricted staff account, tap Refresh, confirm a
selected event/paid extension updates, test session expiry and sign-out,
and verify a launcher shortcut cannot interrupt a prepared payment.

### Event details and directions

The event countdown displays a fixed event category, such as **Private booking**
or **Public event**, never customer or venue names or addresses on the launcher.
The larger 4×3 layout includes the permitted checklist totals and a prominent
**Event & directions** button. Existing 4×2 placements may need resizing or
removing and re-adding on the launcher. Relaunch the POS and refresh the widget.

Tap **Event & directions** for the authenticated event screen. The server
resolves the current event and permissions again. Counts mean whole tracked
checklists, not individual tasks, for the selected event only. Current staff
check runs count only where the staff-check grant is already available;
completed requires an explicit Ready response with all recorded task ticks.
A published booking-party checklist counts only once, and multi-day booking
progress is shown separately. Equipment checklist saves do not prove kit was
packed and are reported separately, not counted as completed. Missing or
unconfirmed evidence does not produce a false completion. Links respect the
staff member's existing access. These counts do not confirm safety readiness.

**Start live navigation** and **Preview route in Google Maps** send only the
destination when tapped, using Maps' current location if available. No location
or address is cached by the widget and no new native permissions are required.

Optional browser-only interactive route preview: an administrator can configure
a distinct restricted Maps Embed API browser key as GOOGLE_MAPS_EMBED_KEY;
do not reuse GOOGLE_MAPS_API_KEY (Places). This requires Maps Embed API to be
enabled and the key restricted to the authorized site/API; nothing is enabled
or billed by the feature automatically. No key means external Maps only. An
explicit Show map · Use current location action requests browser permission,
and builds the interactive route iframe only after it receives valid
coordinates. The location and address go to Google Maps, not CL Paints storage;
Hide map removes the iframe. Continuous navigation runs in Google Maps instead.
Android POS uses external Maps because its WebView has no location permission.
Install POS 0.3.5 or later for the larger native widget/counts.


### Flexible widget arrangement (POS 0.3.6)

Open the gear on either native widget to edit that instance. Countdown controls
allow event category, date/time, checklist totals, directions, refresh and sync
time to be shown/hidden. The timer and sign-in/no-event state remain available.
In a small placement the directions action opens the authorized event screen
when the timer itself is tapped; larger placements show a dedicated button.
Resize the widget on the launcher to show optional content that does not fit.
Shortcuts settings allow selecting and ordering the four existing staff routes
with arrows, with a compact row or grid depending on the available space.
Preferences contain only fixed route choices and display flags, not event data.
They are cleared when that widget is deleted. No new permission is granted.
Existing launcher placements may need resizing after the APK update.


## Private signed staff POS releases (0.3.7 onward)

**More → Check for updates** is available in the native POS. Finish till work,
return to Staff home or Dashboard and be signed in. An hourly-throttled check
on that screen can show an in-app update notice. It does not run in the
background, during payment or sign-in, or extend the portal session. Download
requires a tap, and installation requires Android's explicit system prompt.
Nothing installs silently, and a failed integrity check cannot open the installer.
Only stable com.clpaints.pos builds can receive these updates. Debug previews
(com.clpaints.pos.preview) cannot upgrade to the production package; install the
first signed production app separately and confirm staff sign-in/reader on a
device before retiring the preview. The production signing certificate must
also be authorized in the existing passkey association configuration before
testing passkey login; that certificate change is a separate controlled step.

### Owner-controlled release workflow

1. Keep the production PKCS12 signing keystore with the owner, securely backed up.
   Reuse that key for all production releases. Never commit the key, password or
   base64 keystore, transfer them via chat, or use an ephemeral debug key.
2. Configure the separate **private** repository
   `Pec634/cl-paints-pos-releases`. Its repository Actions secrets are
   POS_RELEASE_KEYSTORE_BASE64, POS_RELEASE_KEYSTORE_PASSWORD,
   POS_RELEASE_KEY_ALIAS and POS_RELEASE_KEY_PASSWORD. Its repository variable
   POS_RELEASE_CERT_SHA256 is the public fingerprint of the owner signing
   certificate. Never put the production secrets or signed release artifacts
   in the public source repository.
3. Explicitly dispatch the private repository's `private-pos-release.yml`
   workflow with the exact reviewed current source main commit. The isolated
   build job tests, lints and builds the unsigned package without signing
   secrets. The separate private signing job aligns, signs, verifies the package
   name/certificate and publishes `pos-release.apk` and `release.json`
   as a private GitHub Release. The version code must strictly increase.
   Download the initial signed APK from that private release and test on a
   staff device before retiring the preview.
4. In the existing portal service environment configure:
   - POS_RELEASE_GITHUB_TOKEN: fine-grained GitHub token, Contents read-only,
     selected repository `cl-paints-pos-releases` only. Keep it server-side,
     not in Git, the APK, logs or chat. Rotate it before expiration.
   - POS_RELEASE_CERT_SHA256: the same public certificate fingerprint.
   The portal retrieves the latest non-draft non-prerelease private release,
   checks repository privacy, fixed filenames, version and digest metadata,
   pinned certificate and manifest, and verifies the entire APK before serving.
   GitHub credentials never go to clients or asset CDN redirects. No persistent
   disk is required; the portal uses temporary storage only for a download.
   Manifest and APK require existing staff POS or owner sign-in. The Android
   updater checks length, hash, package, version and certificate again before
   explicit installation approval.
5. Alternatively, without POS_RELEASE_GITHUB_TOKEN, use verified files in an
   owner-staged private read-only directory with POS_RELEASE_DIRECTORY and the
   certificate pin. Never point into public source/static files.
6. Disable the channel by removing the configured GitHub token and release
   directory, or publish a later corrective release. Do not reuse version codes
   or replace the signing key. An older APK cannot overwrite a newer version.

This isn't a Play Store release or an exemption from Android developer
verification. Consult the Android Developer Console's official requirements
for private distribution, including the limited distribution account where
appropriate. Owner-managed key setup, hosting configuration, certificate
association, first production install and device validation are prerequisites.


### Modular staff widgets (0.3.8)

Add **CL Paints Staff module** from the Android widget picker. Open its gear
and choose Event readiness, Today's rota, Event performance, Upcoming bookings,
Travel assistant, or Staff alerts. Add multiple independent instances in any
launcher arrangement. Existing countdown and shortcut choices are preserved.
The shortcuts widget now offers up to four of six actions, including checklist
and incident-report links. All actions use the existing authentication and
active-payment guard.

Readiness uses only authorised recorded checklist totals: green means no
outstanding *counted* checklists, amber means some remain, and red means a
verified overdue check or reported issue requires attention. This is not a
general safety clearance. Equipment saves are not proof of completed checks;
view existing details for equipment status. Upcoming dates show next three
authorised event times only, with approximate countdowns updated on sync.
No names, addresses, staff identity, individual shifts, or revenue appear on
the launcher. Authenticated details resolve permission grants again; manager
performance also needs the existing reports grant. Staff rota and clocking
require a separately authenticated personal clocking identity; the POS PIN
account is not silently matched to a clocking account. Alerts use the actual
current checklist evidence and existing notifications page with its grants.
Travel opens the existing authorised destination and Google Maps only on tap.
No location tracking or speculative ETA/departure time; current journey
information comes from Maps, not an unconfigured routing API.


On a 5×5 home screen, new countdown widgets request a wide 5×2 default
(Android 12+), staff modules request 3×2, and the shortcuts widget remains
4×2. Smaller module placements may be resized toward 2×2 where supported:
short labels and a tappable status replace the large action button, while the
48dp gear and status targets remain; open the workspace to see the full
next-three dates and all detail. Enlarge a module for the full layout.
Actual cell sizes, padding, font scaling and available resize steps depend on
the launcher, so the app cannot guarantee these precise grid dimensions.
Older launchers use dp defaults. Existing widget instances retain their
placement and settings; resize or remove/re-add if desired.


## Personal device background widgets (0.3.9)

Sign in and open Staff home or Dashboard, then More → Authorise background
widgets. Confirm only on your personal/trusted device. Existing POS plus an
event, booking or event-day grant is required for staff opt-in. Authorised
devices receive anonymous time and permitted checklist totals for up to 30
days; never addresses, names, financial amounts, or a portal sign-in session.
The opaque random credential is encrypted with a non-exportable Android
Keystore AES-GCM key; only a SHA-256 hash and scoped principal/grants are stored
server-side. Credential rotation requires explicit authorisation; revoked,
expired or changed staff permissions/PINs invalidate the token. Device refresh
does not extend the ordinary portal session. JobScheduler requests network
refresh roughly every 15 minutes, subject to Android battery/scheduling;
no foreground service or guaranteed interval. A local timer uses the last
verified clock; stale after 20 minutes and hidden when the 30-minute snapshot
expires. An offline device cannot receive revocation until its next network
request, so cached data has a strict validity window.

Ordinary sign-out leaves authorised anonymous background sync separate;
signing into a different account triggers revocation/clear on the next
authenticated portal navigation. Private details and every action still
require normal sign-in. More → Disable background widgets clears the local
credential and snapshots immediately and requests server revocation; if
offline, revoke from the management page once connected. More → Manage
widget devices lists a staff member's own device authorisations, or all
authorisations for the owner. Revoke a lost device here. Staff grants are
rechecked on every token request; no permission is enlarged. Device settings
are never shared with the client app. Removing the last data widget stops
periodic refresh; adding one restarts it until authorisation expires.
The countdown uses portrait/landscape launcher size bounds and always
provides a visible directions action when details are allowed and that
preference is enabled: a full button where it fits, a compact header action
otherwise. No private address appears on the launcher.
