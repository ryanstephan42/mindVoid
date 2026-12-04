# mindVoid for Android

Native Kotlin / Jetpack Compose client, Android 8+ (API 26). The **floating Void
is the home screen**, not an inbox or task dashboard: white thought bubbles drift
gently in a dark starfield at their persisted map coordinates.
There is no WebView. Offline capture, movement, editing, search, action glow,
conflict resolution, export, encrypted login and WorkManager sync remain available.

## Being in the Void

Drag empty space to pan, pinch with two fingers to zoom, and drag an unlocked
thought to move it. Tap a thought to read/edit it; **Keep** returns to the Void.
Use the bottom **What's on your mind?** bar and **Drop** to capture directly into
the current view, without requiring a title, folder or menu. Captures and completed
drags commit locally before any network request.

The small home icon brings thoughts into view; search finds a thought and jumps
back to its location. Connection, sync details and export live behind the small
three-dot control. Titles, needs-action glow and removal are under **More** when
editing a thought. Sync problems have a visible attention link without turning
normal capture into a status dashboard. Existing links and saved drawings are
shown read-only; drawing/link creation and editing remain in the web app.
Locked thoughts stay in place but can still have their text edited.

**Voice thought widget:** choose **Add voice widget** in the small menu, then
confirm in your launcher, or add mindVoid's **Voice thought** from Widgets. It
requests a 1x1 cell; your launcher controls the actual size. Tap its microphone to
open a compact bottom sheet over your home screen or previous app, not the full
Void. On-device recognition is preferred when Android exposes it. Otherwise a
supported installed recognition service keeps capture in the same sheet with
offline preference and a possible-network disclosure. Both request user microphone
consent if needed. Only when no service is available, installed external speech
UI is used; that provider may open its own screen and use network. Compact capture
cannot be guaranteed for that external-provider fallback. No audio is saved or
sent to the MindVoid server or a new transcription
API. The recognizer's final nonempty result saves one ordinary thought immediately,
using the saved Void view and existing capture/reference-time contract, then
queues durable sync/processing under the current approval policy. Offline means
saved/queued, not processed or delivered. Cancel, denied permission, unavailable
speech, empty results and the 45-second timeout do not create thoughts. Cancel,
Back and outside dismissal promptly stop recording and ignore late callbacks.
Leaving service capture cancels recording; a configuration change interrupts it rather
than covertly restarting. Delegate speech results survive ordinary recreation.
Persistent session receipts prevent duplicate/late results from creating another
thought, even after removal. Partial text is visible but never saved. A successful
final save shows saved/queued feedback then closes the sheet without launching
the full app. Errors remain visible with Retry/Cancel; a sync-queue error keeps
the local saved thought and does not claim processing. Insets keep controls above
system bars. This is a dialog-themed Activity, not an overlay permission or an
assistant/accessibility service. Pinning and microphone consent remain user actions.

**In-app dictation:** the small microphone beside **Drop** starts that same compact
sheet without needing a widget. Your unsent typed draft stays separate and unchanged;
voice creates a new thought, not appended draft text. Cancel/error leaves the draft
intact. After a final save the existing Void observes the new thought automatically,
without resetting the saved viewport or launching another full app screen. Widget
and in-app taps share the same Activity/session safeguards, permissions and provider
limitations. Automatic actions still follow your existing policy.

**Android Share (0.5.0):** choose mindVoid when sharing one plain-text message or
link. A lightweight preview requires **Save thought** or **Cancel**; opening it
does not save or process anything. Files, images, empty/overlong text and oversized
titles are rejected. Saving creates one ordinary offline thought through the same
sync/current-policy pipeline without opening the full app, changing your typed
draft or resetting your Void view. A persisted receipt prevents duplicate saves
across double taps, recreation and repeated identical payloads within five minutes.
An identical saved share in that window reports already saved; a canceled preview
can be opened again explicitly. Later independent shares can create new thoughts.
Links are stored as text, never fetched by the preview.

Each thought has a small action indicator: a sparkle for a recommendation, a clock
for processing/delivery, or an attention mark for missing details or a failure.
Tap the indicator to review that thought's exact action, configured assignee and **Approve action** or
**Deny**. Tapping the text still edits it. Suggestions never open a generic popup.
Long-press the text for **Force action**, then confirm reinterpretation. Successful
submission opens that thought's progress/review dialog; approval and denial stay
outside the scrolling details so long descriptions cannot hide them. This does
not approve anything, replay a delivered/uncertain action or enable automatic
approval. Missing critical details ask a focused question; edit the thought to
answer. Imperative intent suggests todos, appointment dates suggest calendars,
and actual spending with dollar amounts suggests expenses, without blind keyword
routing. Relative dates use the fixed capture reference in America/New_York.

Version 0.5.0 shows independent actions and receipts on that same thought review.
Each has its own approval, denial, delivery/uncertain state and provider reference;
GitHub issues also have a safe created-issue link. Earlier versions' receipts
remain available after edits. Task creation is not household task completion,
and reminder scheduling is not delivery. A duplicate candidate or unavailable
provider check holds only its action, even under automatic approval. Review the
candidate/coverage and choose **Create anyway**, **Keep existing; do not create**,
or **Deny held action**; failed checks must be refreshed before create-anyway.
Unrelated siblings can proceed. Checks are limited and never justify replaying
an uncertain delivery. Reflections/half-thoughts can simply have no actions.

A small trash can appears only after successful creation/delivery. A scheduled
reminder is not completed until its notice is delivered. The top-left trash can
removes the confirmed selection of all currently completed thoughts. Both removal
controls confirm their scope and persist one guarded offline batch. The server
validates every selected thought's source and full sync revision atomically before
removing any; a racing edit restores the whole selection. External actions and
their audit receipts are never undone. Drawings remain unchanged; incident links
are removed with their thoughts. This requires the 0.4.3 backend's additive
interpretation table and thought-action/cleanup endpoints.

**More > Action preferences** contains the server-enforced automatic-approval
toggle and explicit kind checklist, default **OFF** on a new server. Select from
configured tasks/named task lists, grocery items, calendar events, USD expenses,
GitHub issues and Matrix notices, then review and apply to future captures.
Existing enabled policies retain their existing scope; changing a selection
requires explicit confirmation and a new policy epoch. New configuration does
not silently extend an already saved selection. Duplicate holds always win.
The warning names the configured destinations. Only new captures stamped with the
current policy epoch are eligible; existing pending/offline captures, edits,
reconsiderations and older clients remain manual. Agent kickoff is always manual.
Turning the policy off stops new grants, not delivery of already approved/scheduled
actions. Changed destination configuration invalidates automatic grants before
delivery. Deploy the action-capable backend before using these features.

## Launcher icon

The launcher mark is a sparse cluster of floating thought marks and stars over
the dark Void, with a subtle depth arc. Native vectors support adaptive masks
on Android 8+, a monochrome themed icon on Android 13+, and a layered legacy
fallback. The artwork stays inside the central 66-dp adaptive safe circle.
The 0.4.2 icon-only update does not change sync or require a server migration.

## Build and install

Use Android Studio with JDK 17, Android SDK platform 35 and build tools 35.0.0,
or install those SDK packages with `sdkmanager`. Set `ANDROID_HOME` to your SDK
directory (or let Android Studio create `local.properties`).

```bash
cd android
./gradlew testDebugUnitTest lintDebug assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Alternatively transfer `app-debug.apk` to your phone, open it, and allow installation
from that trusted source. The debug APK is development-signed, not a Play Store
release. CI uploads it as `mindvoid-debug-apk` after a successful Android job.
Uninstalling or clearing app data destroys unsynced captures: export first.
Keep the same signing key for upgrades; debug keys from different build machines
can require uninstalling. A distributable release needs your own signing key:
build/sign the `release` variant in Android Studio. Release prohibits cleartext HTTP.

## Deploy the server update first

1. Back up the SQLite database while the backend is stopped.
2. Deploy this backend version to the existing server, preserving its SQLite volume
   and setting `MINDVOID_PASSWORD` and a stable `MINDVOID_SECRET`.
   For Compose: `docker compose -f docker-compose.prod.yml up -d --build`.
3. Put the API behind HTTPS with a certificate trusted by Android; use your existing
   reverse proxy or VPN plus HTTPS. Do not expose the unlocked backend to the internet.
   No certificate-validation bypass is provided.
4. From the phone, open the reachable API's `/auth/status` and check routing.
   Open **More > Connection** and enter the API **base URL**:
   `https://void.example.com/api` if your proxy strips `/api`, or
   `https://void.example.com:8000` only if that port really serves HTTPS.
   The app appends `/auth/status`, `/auth/login` and `/sync/...`.
   `localhost` on a phone means the phone, not your server.
5. Enter the shared server password and tap **Connect / sign in**.
   The app checks the sync protocol before saving the connection.

The current Compose/nginx setup supplies HTTP, **not TLS**. HTTPS termination is
a required deployment change for password-protected phone access. Ensure the
reverse proxy routes `/api/sync/snapshot` and `/api/sync/operations` to the backend
and allows capture bodies up to at least 10,000 characters. Android does not use CORS.
Debug builds can use HTTP **only with an unlocked development server**, e.g.
`http://10.0.2.2:8000` in an emulator or a LAN IP on a phone. The app never sends
a password over HTTP, even in debug builds.

The password is never saved; only the bearer token is encrypted using an
Android Keystore AES-GCM key in app-private storage. Android backup is disabled
so a copied token/database cannot be silently restored onto another installation.
Token expiry or a server password/signing-key change appears in sync status;
sign in again with the same URL. **Remove saved login** removes the token, not
offline captures. On an unlocked server, removing a token does not disable public
sync; enable the server lock for meaningful authentication.

## Offline and reconciliation behavior

Tap **Drop** or **Keep** to durably commit a thought before any network request.
The app schedules sync on capture, launch and **Sync now**, with a 15-minute periodic
fallback. Android schedules background work opportunistically; reconnecting
does not guarantee immediate execution. Opening the app/tapping Sync now requests
another run. Force-stopping the app prevents background work until it is reopened.
Conflicted thoughts retain their local copy and an amber outline. Pending removals
and the full connection/auth/protocol status are accessible in **Sync details**;
actual sync errors also show an attention link on the Void. An error never clears
the outbox. Pan/zoom is saved locally, while completed thought moves join the same
durable retry/reconciliation path as text edits.

Each outbound operation is saved with an immutable UUID and payload before sending.
Edits made during a pending request remain local and become a subsequent operation
only after acknowledgement. Accepted operations and their receipts commit in one
SQLite server transaction. If a response is lost, replay returns the same receipt
without creating another thought or repeating an update/delete. Receipts are
replayed **before** importing a server snapshot, so an unacknowledged create is
not imported as a second local row.

Update/delete compares a fingerprint of the complete server thought and its links.
Changes from the web app (including map/lock/group metadata and new links) produce
a conflict instead of a blind overwrite. **Keep phone** retries the local change
against the displayed remote revision; **Use server** explicitly discards the local
edit or pending deletion. A deleted remote thought can be recreated by keeping the
phone copy. If legacy SQLite reuses a deleted thought's numeric ID, its different
creation timestamp identifies it as a replacement: keeping the phone copy creates
a separate thought rather than overwriting the replacement.
Another concurrent change can conflict again. Resolving a delete in
favor of the phone also removes that thought's links, just like the web app.

Android sends title, content and needs-action fields, plus a pair of coordinates
only when creating a spatial capture or deliberately moving a thought. Text-only
edits do not reset a position. Grouping, lock, size and creation/last-seen metadata
remain untouched. If a server locks a thought while it is being moved offline,
conflict resolution explicitly lets you keep the text while restoring the locked
server position. Full thought bases, links and drawings are cached/exported, but
the drawing/link cache is never written back.
Full snapshots reconcile remote deletions; dirty local copies are not discarded.
This deliberately small protocol favors correctness over incremental-sync scale.

The void is bound to one normalized URL and server database identity. It cannot
silently switch servers or upload local items into a replacement database.
To move servers or recover a reset database, use **Export**, preserve the old
database/receipts, and reconcile manually before clearing app data. The JSON export
contains local copies, server bases, conflicts, map data and pending operation UUIDs,
but no password/token. Treat the exported thought data as private. Import is not
implemented in this first version.

### Server persistence and compatibility

Existing React routes remain unchanged. Startup adds only `sync_identity` and
`sync_receipts` and `processing_jobs` tables, alongside the existing `last_seen_at` migration.
Version0.4.0 adds scheduled notices, explicit issue watches, agent-plan audit and
worker heartbeat tables without replacing existing thought/sync data.
`GET /sync/snapshot` returns protocol 1, a persistent server identity, complete
thoughts with revisions, links and drawings. `POST /sync/operations` accepts
create/update/delete thought operations and requires the same bearer authentication
as the web routes. A stale revision returns HTTP 409 with the remote copy (or null
if deleted). Reusing a UUID with a different payload is rejected.
The snapshot advertises the additive `thought_positions` capability; deploy this
backend update to sync movement. Against an older capture-only server, spatial
operations remain queued with an explicit update-required error instead of losing
their coordinates. Old client operations/receipts still replay after the upgrade,
and existing Android installations upgrade without clearing their local database.

Native sync currently requires SQLite. **Retain receipts indefinitely**, together
with the database identity: do not prune them, or retry safety is lost. Restoring
an older backup that omits newer receipts is not safe for automatic retries.
After such a restore, stop sync, rotate the database's sync identity with a deliberate
administrative migration, and reconcile exports before allowing clients to reconnect.
Normal server restarts retain identity/receipts and need no reconciliation.

## Thought actions

With server processing enabled, new captures are considered by the owner's
authenticated server Copilot CLI. Tap a thought's action indicator to review the
source and exact proposal. Approve or deny there; no approval dialog interrupts
capture. Reflections need not produce a task. Approval requires
an unchanged, fully synced local thought and the exact server proposal revision.
Offline decisions are not queued; refresh after reconnecting. Sync errors do not
discard captured thoughts or the previous proposal cache.

Version0.4.0 adds exact calendar/expense/issue/reminder review, safe failed-job
retry, read-only uncertain-delivery verification, worker/backup attention and
**More > Issue plans** with a separate read-only plan approval. Nothing interrupts
capture. Calendar and reminder times display the configured timezone. A task date
is not a notification promise; only an approved scheduled reminder sends a notice.
See the root README for private connector setup and recovery.

An uncertain delivery may already exist: verify its exact destination record;
the worker will not blindly replay a POST. Upgrading keeps the Void and existing
local data. For release signing, use `deploy/sign_android.py` with the actual
Gradle-selected installed signing key and verified lineage. Do not uninstall or
clear app data to bypass a signature mismatch. Install only with fresh device
authorization and `adb install -r`.

## Validation

```bash
cd backend && pytest
cd ../android && ./gradlew testDebugUnitTest lintDebug assembleDebug
```

Backend tests cover receipt replay, conflicts, deletion, map preservation,
authentication, and additive migration. Native Robolectric/MockWebServer tests
exercise the actual SQLite outbox across reopen, edits/deletes during unacknowledged
creates, conflict resolution, server identity changes, and reconnect after an
accepted create's response is lost. These do not substitute for a real phone test.

`ForceConfirmationTest` renders the real `MainActivity` and native confirmation
dialog against a loopback fake API. It covers edit/drag/indicator routing, a held
long press, release-only rejection over the confirmation button, cancellation,
and exactly one revision-bound request after a fresh confirmation press. It also
checks that indicator taps and confirmed force open the selected review with
visible approval/denial controls, including long descriptions:

```bash
./gradlew :app:testDebugUnitTest --tests com.mindvoid.app.ForceConfirmationTest
```

This does not emulate Samsung's global input dispatcher or establish the cause
of a particular live incident. Device gesture checks require isolated or
separately approved test records; never inject coordinates from a stale or
invalid accessibility target into production thoughts.

`VoiceCaptureTest` uses isolated final speech results and on-device recognizer
shadows (SDK33, the installed shadow's supported minimum) to check cancellation,
denied permission, foreground-only recording, duplicate callbacks/recreation,
durable receipt/insertion and unchanged automatic-policy enrollment. Its
RemoteViews and sheet previews are actual native renderings, not phone/launcher
screenshots; the sheet example uses a labeled synthetic backdrop. Sheet checks
cover transparent bottom wrap-content window, system insets, partial-only results,
final-save feedback/close and Back/outside cancellation.
Real audio recognition and the launcher's offered 1x1 size require separately
approved user participation after installation.

**Calendar interpretation:** explicit AM/PM and duration/end time are preserved.
When absent, context can infer AM/PM (a doctor appointment at 4 normally means
4 PM, unlike a night-shift event) and a reasonable duration, using one hour when
unknown. Review labels each inference and its reason; **Correct inferred details**
lets you replace guesses in a pending proposal with explicit text. Complete
inferred events can be created by the current future-capture automatic policy.
An unqualified date like "on the 2nd" still needs its month/year, not a guessed
calendar date. Its attention indicator opens the focused clarification question.
**Add missing details** keeps that question alongside the original text; update
the complete thought and choose **Save and review**. Review remains open while
the edited thought syncs and is reconsidered. The new proposal requires manual
approval even when future-capture automatic approval is enabled. An unchanged
answer cannot trigger repeated reconsideration. Nothing is created merely by
opening the question or saving the edit. Ordinary thought editing still uses Keep.

For a device smoke test: capture/edit/move several thoughts in airplane mode, force
close and reopen, verify persistence, reconnect, tap Sync, and verify exactly one
server row per capture and identical final coordinates. Pan/zoom and use home/search
to verify spatial navigation without turning the Void into a list.
Edit or move a synced thought on the web while the phone is offline,
then edit it on the phone and reconnect: resolve the conflict and inspect both
copies. Also delete offline and confirm server links are removed but drawings remain.
Use the APK/build outcome reported with this change to distinguish completed
validation from tooling/device/deployment checks that were unavailable.
