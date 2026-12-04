# mindVoid

### Proposal review and automatic approval

Brief imperative work requests such as “fix budget app in task board” are family
task proposals; they do not require a due date, repository or financial details.
Reflections still remain nonactionable. Native 0.4.3 shows recommended actions on
their thoughts, not in a generic popup/menu. Tap the indicator for exact review,
Approve or Deny; tap the text to edit. Long-press for explicit **Force action**:
reinterpretation archives the prior review and creates a new unapproved job
without changing text or position. It never replays an approved/delivered/uncertain
action or enrolls a forced thought in automatic approval. Old decision URLs cannot
approve the replacement. Missing calendar times or expense details produce a
clarification, not fabricated fields or a forced generic task. Relative dates use
the immutable capture timestamp in America/New_York, including on retries.

Version 0.5.0 interprets a capture as zero to eight independent actions. Reflections,
vague wishes and half-thoughts stay ordinary thoughts, not clarification chores.
Each action has a stable ID, exact source/destination approval, status, audit and
receipt. A missing detail, denial, duplicate hold or failed delivery affects only
its action; successful siblings are never replayed by another action's retry.
Editing the whole thought requires new manual review and retains earlier outcomes.
Receipts remain on the thought's indicator/review, including historical versions;
created tasks are not marked household-complete, and scheduled reminders are not
reported as delivered. Cleanup requires confirmed delivery/creation of every
current action and no uncertain historical delivery for the capture.

Duplicate checks are conservative candidates, not a comprehensive semantic search.
They compare local pending/delivered/uncertain action history and approved provider
reads: exact task title/date/type (including completed tasks), active grocery names,
expense date/amount/category/description, latest 100 repository issues, and
matching-title overlapping calendar events. Reminders use local history only.
Checks are bounded; invalid/failed provider reads visibly hold the affected action.
Possible duplicates override automatic approval. Review the bound candidate
evidence and explicitly **Create anyway**, **Keep existing; do not create**, or
**Deny held action**. Create-anyway is unavailable on a failed check; refresh it
first. Changed evidence invalidates an override. No decision merges/deletes
external records, and absence from a search never permits replaying an uncertain
write. SQLite serializes the final duplicate/revision checks with dispatch.

Confirmed creation/delivery adds a per-thought trash icon; the top-left trash
selects all currently completed thoughts for confirmation. Scheduling a reminder
does not complete it: actual notice delivery is required. Cleanup is one durable
offline operation with an atomic server selection check against processing and
full sync revisions. Racing edits prevent all deletion, and reused integer IDs
cannot remove a new thought. External records, audit and receipts remain intact;
only thoughts and their incident links are removed. The backend adds
`processing_interpretations` without changing existing tables or resetting data.

Automatic approval is an authenticated server policy, default OFF. Its explicit
opt-in selects configured action kinds, never agent-plan kickoff. Existing policies
retain their previously configured scope until explicitly changed; a saved
selection never silently gains a newly configured kind. The setting names the
destinations and requires epoch/configuration review for each change. A capture
must carry the active policy revision at creation to enroll; existing pending,
offline, edited or reconsidered thoughts are not swept into the policy. Legacy
clients without that stamp remain manual. Policy revisions reject stale setting
writes, and public destination/configuration fingerprints bind automatic grants
without storing connector secrets in the policy. Turning OFF prevents new grants;
already approved/scheduled actions can still deliver. Destination changes block
automatic delivery and require review. Approval/denial/revocation audit and prior
considerations are SQLite tables included in consistent database backups. This
upgrade adds tables without resetting existing thought, receipt or action data.
Version 0.5.0 adds `processing_actions`, `processing_sources`, `duplicate_reviews`,
`duplicate_decision_audit` and `auto_approval_selections`; existing single-action
jobs, grants, receipts and audit remain readable without rewriting legacy tables.

**mindVoid** is a digital "thought dump" tool designed for capturing, connecting, and exploring ideas in an unstructured space. It provides a visual "void" where thoughts, notes, and reminders can float, allowing users to organize them naturally over time.

## 🌀 Concept

Traditional note-taking apps often force a hierarchical or linear structure. **mindVoid** rejects this by default. Thoughts are dumped into a floating 2D space (the "Void"), where they can be:
- **Created** via text or voice input.
- **Moved** freely to express relationships through spatial proximity.
- **Linked** together to form a network of ideas.
- **Organized** with drawing tools (rectangles, circles, lines, etc.).
- **Tagged** for action with a "Needs Action" glow.

## 🚀 Features

- **The Void Map:** An interactive, zoomable workspace powered by `reactflow` for spatial thinking.
- **Organization Tools:** 
  - **Standard Shapes:** Rectangle, Circle, Triangle, Line, Arrow.
  - **Freehand Tool:** Sketch naturally on the background.
  - **Text Labels:** Add titles and notes anywhere.
  - **Eraser:** Quickly remove drawings or thoughts.
- **Thought Modes:** 
  - **🧠 Thought Mode (Default):** Capturing and linking ideas. Background drawings are non-interactable.
  - **✎ Draw Mode:** Active tools for organizing the void.
- **Dynamic Editing:** Resize, relocate, and copy-paste (Ctrl+C / Ctrl+V) thoughts and drawings.
- **Voice-to-Thought:** Integrated Web Speech API for hands-free thought capturing.
- **Search & Quick Jump:** `Ctrl+K` to fuzzy-search every thought and fly the viewport straight to it.
- **Timeline:** Scrub a date window to fade the void down to what you were thinking about at the time.
- **Resurface:** Resurfaces thoughts you have not revisited, so the void composts instead of piling up.
- **Linking & Proximity:** Connect related thoughts by dragging them together or through manual edges.
- **Dual Perspective:** Switch between the visual **Void Map** and a structured **Table View**.
- **Action Mode:** Mark thoughts as needing action, visually highlighting them with a red glow.
- **Single-User Lock:** Optional password gate so a public deployment is not wide open.
- **Persistence:** All data is saved to a persistent SQLite database.

## 🛠️ Technology Stack

### Native Android (the floating Void)

The Kotlin / Jetpack Compose Android app opens into the floating spatial Void:
thoughts at their saved coordinates, touch pan/zoom, drag-to-move, and a quiet
"What's on your mind?" capture bar. Thoughts are saved offline first and synced
in the background. Search jumps back into the Void rather than replacing it with
a list. Existing links and drawings are shown read-only; full drawing-tool editing
remains in the web app. Positions, group/lock metadata and content are preserved.
See [Android build, install, server connection and sync instructions](android/README.md).
Deploy the additive backend update before connecting the app.

Optional server processing considers every newly captured thought through the
owner's installed, authenticated Copilot CLI, without tools. Concrete family
tasks/reminders become proposals; reflections do not become forced tasks.
**Nothing is written to the family task board without explicit approval of the
exact current proposal or the user's explicit opt-in policy.** Android exposes
review on each thought's indicator, preserving the floating Void. Optional calendar events, USD expenses,
GitHub issues and scheduled Matrix notices use the same exact-approval gate.
Copilot usage consumes the owner's allowance; coverage and
future quota availability are not guaranteed.

### Approval-gated family tasks

Install the backend dependencies on the server, configure the same SQLite URL
for API and worker, and run `python processing_worker.py` alongside Uvicorn.
The worker must run as the account with the authenticated Copilot CLI on its
PATH. Do not install a new paid-model integration. `--once` performs at most one
eligible job and is useful for controlled diagnostics.

Set `MINDVOID_PROCESSING_ENABLED=1` on both processes, with `MINDVOID_PASSWORD`
and a stable `MINDVOID_SECRET`. Set `TASKBOARD_BASE_URL` and either a private
`TASKBOARD_TOKEN_FILE`, or an approved account's `TASKBOARD_USERNAME` and
`TASKBOARD_PASSWORD` on the worker. Credentials require HTTPS, except literal
server loopback. Store credentials in owner-only files; never commit them.
The existing task-board contract is `/api/users/login` and `/api/tasks`.
This repository preserves the existing web frontend alongside the native app.

New captures queue atomically with their sync receipt; receipt replay cannot
queue duplicates. Existing thoughts are not bulk processed. Semantic edits to
participating thoughts invalidate old proposals and reconsider the new revision;
movement does not. Deletion blocks pending actions. Review shows the exact task
payload and source. Approval binds both source revision and proposal hash.
Tasks have no invented assignee or recurrence and default FAMILY/MEDIUM.
A due date does **not** promise a scheduled notification.

Classifier failures and pre-send authentication/configuration failures retry
with capped backoff, stopping after five attempts with a visible failed state.
Operators should fix the cause before using **Retry processing**. The authenticated
retry endpoint accepts only a failed, current source/proposal and never retries
an uncertain external write. Do not change approval hashes or source revisions
to bypass a stale proposal.

The deployed task API has no idempotency-key support. Dispatch therefore records
`sending` before its single POST. A lost/invalid response or interrupted delivery
becomes `uncertain` and is **never automatically replayed**. Verify the board
manually before any recovery; a task might already exist. This intentionally
prefers no duplicate tasks over guaranteed automatic delivery. A SQLite write
lock spans the final revision check and POST (up to 20 seconds), so concurrent
sync can temporarily retry rather than race a thought edit against dispatch.
Keep the processing audit table, sync identity and receipts with database backups.

### Additional approved integrations (0.4.0)

Set `MINDVOID_ACTION_CONFIG_FILE` on API and worker to an owner-only JSON file.
Start from `deploy/actions.example.json`, replacing placeholders privately.
The public destination (including calendar recipients, ledger URL, repository or
Matrix room) is part of the proposal hash. Changing it invalidates an old approval.
Only explicitly configured kinds are available; missing intent, time, duration,
amount or category does not become an invented action.
New action kinds require a review client that explicitly acknowledges their
kind. Older family-task-only clients cannot approve an expense, event, issue or
notification without displaying the corresponding review.

Nextcloud receives an identical CalDAV event in each approved family calendar,
using a deterministic UID and conditional PUT. Partial calendar delivery is
uncertain, not automatically replayed. BudgetApp receives only date, description,
positive whole-cent USD amount and an explicit existing category; no debt,
group, balance or account adjustments. Its fingerprint conflict is an uncertain
delivery that must be verified, not a reason to issue another POST. GitHub issue
creation is limited to the configured repository allowlist.

**More > Issue plans** watches only issues the user explicitly selects (or issues
created by an approved proposal). Watching is not kickoff permission. Each
tool-free, read-only Copilot plan needs approval of the exact current issue hash;
closed or edited issues cannot reuse it. There is one running plan, durable run
IDs, no repository writes, no PRs and no merges. Interrupted plans remain uncertain.
Issue text and classifier text are untrusted data, never shell authority.

An explicitly timed reminder creates a durable scheduled Matrix `m.notice` for the
approved room. The transaction ID and privately persisted client session must
remain unchanged across retries. Session replacement or exhausted ambiguous
delivery becomes uncertain. Use a separate persistent Matrix device/token; do
not log out the existing family bot. Notifications catch up after restarts and
may be delayed while the server or Matrix is unavailable. A family-task due date
alone is still not a notification.

For production, set `MINDVOID_SEPARATE_NOTICES=1` on API and worker and run
`python reminder_worker.py` with the same private configuration. Its dedicated
service polls due notices independently of long Copilot plans; a runtime lock
prevents duplicate notice workers. Its heartbeat/failures are visible in Android.

**Verify delivered record** reads the destination and checks the approved payload
before marking an uncertain action complete. It never resends it. Calendar
recovery requires the exact action UID in every approved calendar; other kinds
require the exact destination record ID (`owner/repo#number` for an issue).

An explicitly unwanted orphaned uncertain entry can be hidden from recovery with
authenticated `POST /processing/proposals/{job_id}/archive`, supplying its exact
`source_revision` and `proposal_hash`. This is visibility only: the processing
record, approval, uncertainty and receipts remain unchanged, and no delivery is
retried. Current-thought actions cannot be hidden this way. The additive
`processing_recovery_archives` table retains the archive decision in database
backups; rolling back to an older server may display the entry again.

### Calendar clarification

Appointments may infer contextual AM/PM and a reasonable duration (one hour when
unknown), preserving explicit values. Optional calendar `details.inferences`
records the guessed meridiem and/or duration with bounded reasons; validation
requires the guesses to match the exact event start/end and limits inferred
durations to 1-720 minutes. The metadata is covered by the proposal hash and
automatic/manual approval audit, displayed in Android review and correctable
before manual approval. Complete inferred future-capture events may execute under
the user's enabled automatic policy; this does not reapprove existing thoughts.
Missing dates/hour still return clarification rather than a substitute task.
Android shows the question at the top of thought review
and carries it into **Add missing details**, then returns **Save and review** to
the selected thought. An unqualified ordinal day is not a confirmed calendar
month/year. Edited thoughts are reconsidered without
new-capture policy enrollment and require manual approval of their new exact
source/destination hash.

### Default family-task assignee

Set `family_task.default_assignee` in the existing private action configuration to
`{"id": "<canonical-member-uuid>", "name": "<member-name>"}`, using the authenticated
task board's `/api/users` response, not a model-generated name or ID. New proposals
bind this member into their destination/hash and display the assignment in Android.
Dispatch revalidates the member ID/name before posting `assigneeId`; recovery
verification checks the same actual task-board field. Legacy unassigned records
are not rewritten. Changing this configuration invalidates old destination hashes
and the effective automatic-policy fingerprint; the still-enabled policy must be
explicitly reviewed/reconfirmed for the new destination. It never autoapproves
existing backlog. Existing tasks/approved proposal payloads remain unchanged.

### Named task-board lists

Explicit "add X to grocery/shopping list" requests create a shared `grocery_item`,
not an assigned todo. Its strict details contain `name`, nullable `quantity` and
nullable `details`; quantities/extra details must come from the thought. The
adapter sends exactly one item to `/api/grocery`; the board derives its category.
Configure `grocery_item` with the existing household board URL/credentials.

The existing Gift Ideas, Travel, Home Maintenance and Chore Board views use
Task types `GIFT`, `TRAVEL`, `MAINTENANCE` and `CHORE`, respectively.
Enable only approved shared views with `family_task.list_types`. Named additions
use `family_task.details.list_type`, retain the default validated assignee, and
post that exact type rather than `FAMILY`. Ordinary todos keep their previous
shape and destination. Reflections, negations and software tasks mentioning lists
are not list additions. Unknown/unconfigured or ambiguous lists ask clarification,
never silently substitute a todo or create a container.

Review displays the actual list/item and assignment. List type, account, item
fields and destination are covered by the proposal hash and dispatch checks.
Typed-task manual approvals must explicitly echo `kind` and `list_type`; old
clients cannot approve them as generic family tasks.
Adding these scopes changes the automatic-policy fingerprint: explicitly
reconfirm the new configured destinations before automatic future captures
resume. No backlog, old capture or existing task is converted/replayed.
Neither board POST supports idempotency keys; uncertain delivery is never resent.
Recovery reads the exact record ID in the approved list (active/completed task
filters or grocery collection) and checks approved fields without another write.

### Daily backups and release signing

`backend/database_backup.py` uses SQLite's backup API, including committed WAL
data, and verifies a restore in a private temporary database before publishing
the snapshot. The daily timer runs at 03:00 America/New_York, catches missed runs,
and retains 30 named daily snapshots without pruning manual/pre-upgrade backups.
Keep the backup directory owner-only. Set `MINDVOID_BACKUP_STATUS_FILE` to its
`status.json`; backup/worker failures appear as a quiet attention link in Android.

```bash
python backend/database_backup.py --database /private/mindvoid.db --directory /private/backups
python backend/database_backup.py --database /private/backups/mindvoid-YYYY-MM-DD.sqlite3 \
  --directory /private/backups --verify
```

Stop writers before a production restore. Never restore old identity/receipts
over newer live operations or blindly retry external actions from a backup.
Preserve newer audit data and reconcile destination records first; a destructive
recovery requires an explicit migration/reconciliation decision.

`deploy/sign_android.py` prepares a private production key and signing lineage,
then verifies a release APK for the old API26 signer and the rotated API37 signer.
First run Gradle `signingReport`: the SDK can use
`~/.config/.android/debug.keystore`, not `~/.android/debug.keystore`.
Preparation must verify the old key against the actual installed APK. Keys,
passwords and lineage stay outside the repository and downloadable artifacts.
Keep secure backups of both signing keys; do not regenerate an identity to solve
an upgrade failure. Preparing a release does not authorize installing it.

```bash
python deploy/sign_android.py prepare --directory /private/signing --old-key /actual/debug.keystore \
  --installed-apk /private/current-installed.apk --apksigner /sdk/build-tools/apksigner
cd android && ./gradlew assembleRelease && cd ..
python deploy/sign_android.py sign --directory /private/signing --old-key /actual/debug.keystore \
  --apk android/app/build/outputs/apk/release/app-release-unsigned.apk \
  --output /private/mindvoid-release.apk --apksigner /sdk/build-tools/apksigner
```

Deploy a separate release only after backing up the database, private configuration
and service units. Preserve the stable API password, token-signing secret, database
identity, receipts and Tailscale URL. Rollback must keep the current database and
disable processing before an older worker can see unfamiliar action kinds; never
restore an old snapshot automatically. Server activation and phone upgrades
require separate approval from source/build preparation.

Deploy into a separate release directory; back up legacy SQLite while its writers
are stopped and operate on a preserved copy. Add the new tables on that copy.
Expose only the authenticated API through the approved HTTPS ingress. Rollback
must preserve any new data/receipts: do not replace an active database with an
older backup and let clients blindly retry.

### Frontend
- **React 19:** Modern UI components and state management.
- **React Flow:** High-performance graph-based visualization for the "Void".
- **Tailwind CSS:** Responsive and clean design with dark-mode aesthetics.
- **Axios:** For robust API communication.
- **Vite:** Blazing fast development server and build tool.
- **Web Speech API:** Native browser speech recognition.

### Backend
- **FastAPI:** High-performance Python web framework for the REST API.
- **SQLAlchemy:** ORM for flexible and efficient database interactions.
- **SQLite:** A lightweight, serverless database for easy portability.
- **Uvicorn:** ASGI server for production-ready performance.

### Infrastructure
- **Docker & Docker Compose:** Containerized environment for easy setup and deployment.

## 📦 Getting Started

### Prerequisites
- Docker and Docker Compose

### Setup

1. **Clone the repository:**
   ```bash
   git clone <repository-url>
   cd mindvoid
   ```

2. **Launch the development stack with Docker Compose:**
   ```bash
   docker compose up --build
   ```
   This uses the development Docker targets, starts the Vite dev server, and stores SQLite data in a named Docker volume.

3. **Access the application:**
   - **Frontend:** [http://localhost:3003](http://localhost:3003)
   - **API Docs (Swagger):** [http://localhost:8000/docs](http://localhost:8000/docs)

4. **Run the production-style stack:**
   ```bash
   docker compose -f docker-compose.prod.yml up --build
   ```
   The production compose file builds the backend without reload and serves the built frontend through nginx, with `/api` proxied to the backend service.

## 🧑‍💻 Development without Docker

### Backend
```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload
```

### Frontend
```bash
cd frontend
npm install
npm run dev
```

The Vite dev server runs on port `3003`. Requests to `/api` are proxied to the backend target configured by `VITE_PROXY_TARGET`.

## ⚙️ Configuration

Copy `.env.example` when you want a local starting point for configuration.

- `DATABASE_URL`: SQLAlchemy database URL. Docker defaults to `sqlite:////app/data/mindvoid.db` so the database persists in a named volume; the app fallback is `sqlite:///./mindvoid.db`.
- `CORS_ORIGINS`: Comma-separated list of allowed frontend origins for the FastAPI backend.
- `VITE_API_URL`: Frontend API base URL. Defaults to `/api` for Docker so nginx or Vite can proxy requests.
- `VITE_ALLOWED_HOSTS`: Comma-separated host allowlist for the Vite dev server.
- `VITE_PROXY_TARGET`: Backend target used by the Vite dev proxy for `/api`; defaults to `http://backend:8000` in Docker.
- `MINDVOID_PASSWORD`: Password required to open the void. **Leave unset and authentication is disabled entirely** — fine for localhost, unsafe for anything reachable from the internet.
- `MINDVOID_SECRET`: Key used to sign session tokens. If unset, a random one is generated at startup, so every restart signs everyone out. Set it explicitly in production.
- `MINDVOID_TOKEN_TTL_HOURS`: How long a login lasts, in hours. Defaults to `720` (30 days).

### 🔒 Enabling the lock

```bash
export MINDVOID_PASSWORD='something-long-and-private'
export MINDVOID_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
```

With these set, every `/thoughts`, `/links`, and `/drawings` endpoint requires a bearer token, and the frontend shows a login screen until you sign in. `GET /auth/status` stays public so the frontend knows whether to prompt.

This is a **single-user** lock: one shared password, no accounts. It exists to keep strangers out of your thoughts, not to support multiple people.

## 🧪 Testing

### Backend
```bash
cd backend
pytest
```

### Frontend
```bash
cd frontend
npm run lint
npm run build
```

GitHub Actions runs the backend tests and frontend lint/build checks on push and pull requests.

## 📖 Usage Tips

- **Connecting Thoughts:** Drag a thought close to another and hold it for a moment in **Thought Mode** to trigger an automatic link.
- **Removing Links:** Drag an already-linked pair together again to be prompted to remove the link.
- **Organizing:** Use the right-hand toolbar to switch between thought mode and drawing tools.
- **Editing Drawings:** While any drawing tool is active, you can select and resize existing shapes. Double-click text elements to edit them.
- **Shortcut:** Use `Ctrl+C` and `Ctrl+V` to duplicate thoughts or drawings.
- **Action Glow:** Right-click any thought node to toggle the "Needs Action" state.
- **Reset View:** Use the home icon in the top right to center all thoughts in the viewport.
- **Finding Things:** Press `Ctrl+K` (or `Cmd+K`) to search every thought. Arrow keys move the selection, `Enter` flies the viewport to it, `Escape` closes.
- **Time Travel:** Open the timeline to narrow the void to a date range. Thoughts outside the window fade rather than disappear, so the layout stays recognisable.
- **Resurfacing:** Open the resurface panel to review thoughts you have not looked at in a long while, and mark them still relevant, jump to them, or skip.
