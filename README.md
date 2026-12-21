# braveActive Club

Next.js frontend, Python/FastAPI backend, and PostgreSQL. Redis is not required.

## Workday movement hub (`/training` & `/movement`)

The public `/training` (and `/movement`) page provides short, zero-equipment workday movement breaks ("Vận động") in Vietnamese, English and Japanese, grouped into neck and shoulders, wrists/arms and legs, and standing whole-body movement, alongside guided 3-movement workday scenario routines and a 1-minute random break launcher. Each group is ordered by gentle, moderate and deeper stretch levels, which indicate relative difficulty within this library rather than clinical classifications. Visitors can open a modal directly from a routine or movement card to use an interactive break countdown timer, step through guided routines, view preparation, step-by-step instructions, safety notes and a pausable animated illustration. No account or backend request is required. The illustrations are simplified, not complete demonstrations; follow the written steps and safety notes. Reduced-motion preferences disable the animation.

- `TrainingLibrary` in `frontend/src/components/training/training-library.tsx` renders the catalogue and exercise instructions using the current language.
- `ExerciseAnimation` in `frontend/src/components/training/exercise-animation.tsx` displays the accessible modal and selects the exercise illustration. Its illustration overlay provides a pause/play control and honors reduced-motion preferences.
- `ExerciseIllustration` in `frontend/src/components/training/exercise-illustration.tsx` selects the illustration and applies its SVG framing. Each exercise has its own React SVG component named after its ID in `frontend/src/components/training/illustrations/`; `shared.tsx` contains reusable head, chair and shoe shapes. Inline SVG preserves the CSS animation and pause controls. Animation rules remain in `frontend/src/app/globals.css`.
- `NeckSideTiltIllustration` shows a faint neutral head as a reference and holds each side tilt for two seconds. `ChinTuckIllustration` moves the head horizontally without tilting and pauses briefly before returning to neutral. `StandingArmStretchIllustration` keeps both feet planted as the arms rise and lower. `ElbowBendsIllustration` and `SeatedToeRaisesIllustration` keep the upper arms or heels in place.
- `MarchIllustration` shows a side view with alternating knee lifts and a planted supporting foot; `SitToStandIllustration` uses articulated joints for the side-view sit-to-stand movement.
- Illustrations use translucent resting poses to clarify movement. Their SVG joint origins and animations are defined in `globals.css`; shared head, chair and shoe geometry also appears in other exercises. Wrist circles show five small circles in each direction.
- `filterExercises` in `frontend/src/lib/training.ts` combines selected posture, body-area, level and duration filters alongside keyword search in `TrainingLibrary`. The short-duration option includes exercises of at most one minute.
- `sortExercisesByLevel` in `frontend/src/lib/training.ts` returns a difficulty-ordered copy without mutating the catalogue.
- The typed `exercises` catalogue in the same file contains exercise metadata, its display group and translations. To add an exercise, add all three language variants, create its illustration file, register it in `ExerciseIllustration`, add any animation rules, and review the instructions and safety guidance.

Run the catalogue tests in Docker with `docker run --rm --entrypoint node -v "$PWD/frontend:/workspace:ro" -w /workspace braveactive-local-frontend --test tests/training.test.mjs`.

The library is general guidance, not medical advice. People with injuries or health conditions should consult a healthcare professional before exercising.

## Activity settings and edits

The authenticated `PATCH /api/activities/{id}` endpoint currently supports editing the title, description, date and day of an approved, non-repeating scheduled activity. Only its creator or an administrator can edit it. Administrator edits are approved immediately; a member edit is hidden from the public and returned to the admin approval queue. Approval of an edit does not create another community post. Existing registrations and comments are retained, and the location is detected again from the edited title and description.

The detail page exposes settings to the creator and administrators, with editing for approved non-repeating scheduled activities and deletion (including whole-series deletion). Editing a repeating activity or a legacy schedule is not supported yet and the settings dialog states this explicitly. The endpoint permits further edits while an edit is awaiting approval but the public detail page is unavailable during moderation. Activities awaiting their initial approval cannot be edited. Migration `0021_activity_edit_pending` adds the persisted moderation marker.

Signed-in members can register up to five accompanying guests without accounts, and change the number after signing up. Guests count towards attendance totals and reminders. Each occurrence of a repeating activity has its own guest count; cancelling a registration removes its guests. Older registrations were recorded by name only, so members must cancel and sign up again before adding guests. Migration `0034_activity_guests` records the account for new registrations and keeps existing registrations intact.

Signed-in members can edit or delete their own activity chat messages. Migration `0032_activity_comment_author_id` records the account ID for new messages; older messages have no verified account ID and remain read-only rather than assigning ownership by display name. Administrators can permanently delete all comments for an activity from the activity management list. Sending is locked while a request is pending.

## Activity Slack notifications

Creators and administrators can create and cancel multiple Slack notification schedules in activity settings. A schedule uses a start date and time in `Asia/Ho_Chi_Minh` and repeats daily, on a chosen weekday, or on a chosen day of the month. When a month has fewer days, its last day is used. Schedules continue until cancelled or the activity is deleted. Scheduled slots are skipped while the activity is awaiting approval. For a repeating activity, the message shows the next upcoming occurrence when available and links to the series detail.

Set `SLACK_WEBHOOK_URL` in the server's environment (or the project-root `.env` for Docker Compose) to the Incoming Webhook for `braveactive-badminton`; activity reminders and the existing post-share choice continue to use this webhook. Set `SLACK_ALL_WEBHOOK_URL` to a separate Incoming Webhook for `braveactive-all`; the Community post share dialog lets the sender choose either group. Keep both URLs secret and do not commit them. An Incoming Webhook is tied to one channel, so this configuration does not support entering a channel ID. Set `FRONTEND_BASE_URL` to the externally accessible site address. Activity schedules can be saved before the webhook is configured; the settings page reports that delivery is not configured. Restart the backend after changing environment settings. Migration `0022_activity_slack_schedules` stores the schedules.

The backend checks for due notifications every 30 seconds; it must remain running. Delivery errors and missing configuration are displayed in settings and retried after five minutes. Database row locks prevent concurrent workers from sending the same due slot simultaneously. Slack webhooks do not provide idempotency: a timeout or crash after Slack accepts a message but before the database commit can cause a duplicate on retry. Missed slots are not replayed individually after downtime; a due schedule sends once and resumes at its next future slot.

Administrators can manage schedules in the Slack notifications tab of the admin console, pause or resume them, and inspect paginated delivery attempts including the message and outcome. Resuming skips missed slots and starts at the next scheduled time. Cancellation and activity deletion archive schedules and preserve their recorded history; they cannot be resumed. Migration `0023_slack_management` adds this history and status. Attempts before this migration cannot be reconstructed; a crash between Slack accepting a message and committing the database can leave a delivery unrecorded.

## Quick start with Docker

Install and start Docker Desktop (or Docker Engine with Compose), then run from the project root:

```sh
docker compose up --build -d
```

Open http://localhost:3003. The backend is available at http://localhost:8008/health. Compose waits for PostgreSQL, applies migrations and starts one backend worker. Frontend API and media requests are proxied to the backend; browser WebSockets connect to port 8008. The stack is bound to localhost and uses development-only credentials; it is **not** a production deployment. Docker Compose loads backend settings (including SSO credentials) from `backend/.env`; optional project-root `.env` values are interpolated where explicitly referenced (for example `OPENAI_API_KEY`).

AI-assisted community posts use OpenAI for RSS-based previews, scheduled posts, morning news digests, post category classification, and replies to comments on approved `braveActive AI` posts. Every Community post is classified into `culture`, `society`, `entertainment`, `lifestyle`, `sports`, or `technology`, falling back to deterministic source/keyword rules when OpenAI is unavailable so posting is not blocked. Migration `0024_post_category` adds `category` and `category_checked_at` to `posts`; unchecked posts are scanned on backend startup (or manually via `cd backend && .venv/bin/python -m app.scripts.backfill_post_categories`). Public `GET /api/posts` supports server-side `category` and `q` parameters with cursor pagination and Vietnamese diacritic-insensitive search. Administrators can preview and edit RSS-based Vietnamese drafts before submitting them for approval. The scheduler runs in Vietnam time: a morning digest at 08:00 and weighted topic slots hourly from 09:00 through 20:00. RSS feeds, prompts, validation, retries, comment processing, and other AI details are documented in [AI_PIPELINES.md](./AI_PIPELINES.md). Set `OPENAI_API_KEY` in the project-root `.env` (see `.env.example`) to enable these features. Without a key, normal community posting works; AI preview requests report that AI is not configured.

Comments on approved braveActive AI posts are stored immediately and analyzed by a persistent backend queue, so the comment request does not wait for OpenAI. Replies are saved as a single-level thread under the original comment (including when the original is already a reply). Out-of-scope comments receive an AI 👁️ reaction instead of a reply. When a question is clearly related to the post but asks for missing facts, the analysis pipeline may search the web; it only publishes an answer after a final grounding check, and cited source URLs are retained in the admin reply history. Migration `0027_comment_threads_ai_queue` adds comment threads, reactions and queue retry state. Members can reply to a root comment and like comments; Enter submits a comment and Shift+Enter inserts a newline.

The unified Arcade Universe (`/games`, with deep links `/games/<slug>` and `/games/dev-vs-ai`) groups all five mini-games—`Dev vs AI`, `AI Word Search`, `Chess`, `Xiangqi`, and `Go`—as illustrated zones inside one modular `ArcadeHub` (`frontend/src/components/games/arcade-hub.tsx`, backed by `frontend/src/lib/games/registry.ts` and bespoke SVG scene artwork in `frontend/src/components/games/illustrations/`). Entertainment points and daily check-in streaks are unified across all five games: completing any mini-game (including `Dev vs AI` campaign stages, boss fights, and endless waves via `/api/games/dev-vs-ai/...`) awards points into one shared Arcade point wallet and records the Vietnam calendar day check-in. Members can inspect their personal rank tier, unlockable conquest badges, per-zone mastery, and all-members leaderboards (`week`, `month`, `all`, filtered across all games or per game) via `GET /api/games/achievements` and `GET /api/games/leaderboard`. The word-search zone uses the configured OpenAI model to create rounds containing a randomly selected 3–5 questions, independent of the chosen difficulty. Difficulty changes vocabulary familiarity and clue complexity: easy uses familiar words and direct clues, medium uses common words that need some interpretation, and hard uses less familiar vocabulary or more challenging clues while keeping them fair and unambiguous. Questions draw from sports, society, culture and daily life; answer lengths follow the natural spelling of each answer (4–16 letters). For Vietnamese and English, the backend derives the grid spelling from the displayed answer so diacritics and grid words cannot drift apart. AI is prompted to provide clear, educational questions with matching answers in the selected language. Board size scales with the total answer length. The backend validates generated answer pairs and places the unaccented grid answers horizontally, vertically and diagonally; display answers preserve normal spelling and diacritics. Players can select the first and last grid cells to preview a straight sequence, or select consecutive cells one at a time; tapping a selected cell again starts a new selection from it. A hint identifies the first letter of the next word, while found letters remain marked on the grid.

Completing an AI Word Search awards 100 points on easy, 250 on medium or 500 on hard; incorrect guesses do not deduct points. Chess, xiangqi and Go are played against the computer; a win awards 100, 200 or 500 points by difficulty, while a draw or loss awards no points. Dev vs AI awards 150–350 points by stage star rating, 500 points for defeating Boss 3-4, and 50 points per wave (up to 500) in Endless On-Call mode. Members receive two free word-search hints per Vietnam calendar day; each later hint costs 100 shared Arcade points and is unavailable if the member's shared point balance is below 100. Completing any game marks the daily check-in, and consecutive Vietnam calendar days form the shared streak. Members' check-ins are stored server-side; guests' check-ins and free hints are stored in the browser. Weekly, monthly and all-time leaderboards sum completed-round scores across all games or by individual game; guests are not ranked. Puzzle generation is rate-limited to five requests per client IP per hour.

Signed-in members can also create password-protected PvP rooms for chess, xiangqi, Go and caro. Two seated players must each confirm readiness; other members can watch and chat. Each room hosts one game at a time and can start another after it ends. The winner earns 100 Arcade points, a draw awards 50 each, and a loss awards zero; both players check in, including on forfeits or disconnects. Repeat matches are not capped. Presence expires after 120 seconds: a disconnected player forfeits, and host ownership passes to another member. The last departure closes the room. A host may force-close it: a playing host forfeits, while a watching host cancels the game without points or check-in.

Each PvP turn has 60 seconds of main time followed by 30 seconds of grace; the server enforces the full 90-second deadline and forfeits an overdue player. Valid moves and passes reset the deadline for the next turn. The room also displays the elapsed match time, frozen when the match ends. Existing turns keep their previous deadline; games without one get 90 seconds when next accessed. Matches started before this update have no reliable start time, so their match clock is unavailable. Bot games have no turn deadline. Authenticated members can see games in progress on `/games`; the list refreshes via the feed WebSocket and a 30-second fallback. Joining still requires the room password.

Room members receive board and chat updates over an authenticated room-specific WebSocket. The server sends a fresh snapshot after connecting or reconnecting; HTTP heartbeats keep presence alive and provide a fallback while the socket reconnects. Both room sockets and the community feed use the single backend worker's in-memory connection manager.

Refreshing the same browser tab restores its room while the member's presence is still valid. The tab stores only the room ID, scoped to the signed-in user and game; the server verifies membership again and no room password is saved. After the presence lease expires or the room closes, the member must rejoin instead.

PvP rooms offer a full-screen board with the player list and chat alongside it. On narrow screens the panels move below the board. Browsers without the Fullscreen API use an in-page full-viewport view instead; Escape or the exit button returns to the normal layout.
Chat scrolls to the newest message automatically, with your messages on the right and other members' messages on the left.

The scheduler's persistent state is created by Alembic migration `0015_ai_post_schedule`; Docker Compose and `scripts/run.sh` apply migrations on startup. See [AI_PIPELINES.md](./AI_PIPELINES.md) for the current feed inventory, freshness rules, slot persistence and failure handling.

Create the initial admin after the backend is healthy:

```sh
docker compose exec backend python bootstrap_admin.py
```

Enter and confirm a password at the prompt. The account is `admin@bravesoft.com.vn` and must change its password on first login. The script does not overwrite existing administrators.

To run backend tests against a separate, temporary PostgreSQL instance:

```sh
docker compose --profile test run --rm backend-tests
```

Tests drop and recreate tables in the dedicated test database, never the application database. The test database exists only inside the test container's temporary filesystem. Stop the stack with `docker compose --profile test down`; application database, uploads and logs remain in named volumes. Do not add `-v` unless you intend to delete that data. Use `docker compose logs -f` to inspect startup.

Docker uses its own Compose project and ports 3003/8008 to avoid disturbing existing stacks. For network access or different ports, update both the port mappings and the frontend URL, WebSocket build argument, and backend origin together, then rebuild. Use the VPS instructions below for production.

## Run locally

Requirements: Node.js 22+, Python 3.12+, PostgreSQL 17, and npm. PostgreSQL must be running before starting the application.

1. Install and start PostgreSQL. On macOS with Homebrew, for example:

   ```sh
   brew install postgresql@17
   brew services start postgresql@17
   /opt/homebrew/opt/postgresql@17/bin/createdb braveactive
   ```

   On Intel macOS the Homebrew prefix is typically `/usr/local` rather than `/opt/homebrew`. If PostgreSQL is already running, use its existing `createdb` command and connection credentials instead.
2. From the project root, copy `.env.example` to `.env`. Set `DATABASE_URL` to the PostgreSQL database and set a random `SECRET_KEY`. The example database URL uses the current operating-system PostgreSQL user. Values containing shell-special characters must be single-quoted: the run script sources this trusted configuration file.
3. Install application dependencies:

   ```sh
   python3 -m venv backend/.venv
   backend/.venv/bin/pip install -r backend/requirements.txt
   npm --prefix frontend ci
   ```

4. Run both services with one command:

   ```sh
   bash scripts/run.sh
   ```

   The script applies database migrations and runs the API on `127.0.0.1:8000` and Next.js on `127.0.0.1:3000`. Open http://localhost:3000; Ctrl+C stops both. PostgreSQL remains running.

5. After migrations, bootstrap the first admin once from another terminal:

   ```sh
   set -a; source .env; set +a
   cd backend && .venv/bin/python bootstrap_admin.py
   ```

   Enter the initial password securely at the prompt. The script creates `admin@bravesoft.com.vn` only when no active admin exists, never overwrites an existing account, and requires a password change on first login. Do not put credentials in the repository or shell history.

### Run backend tests

The test suite **drops and recreates tables** in its database. Create a separate empty test database and never point `TEST_DATABASE_URL` at application or production data:

```sh
createdb braveactive_test
cd backend
TEST_DATABASE_URL='postgresql+asyncpg://localhost:5432/braveactive_test' .venv/bin/pytest
```

Use the appropriate PostgreSQL credentials in `TEST_DATABASE_URL` if your local server requires them. Account requests do not send email.

## VPS / cPanel deployment

This deployment assumes a VPS with SSH, Node.js, Python, PostgreSQL, HTTPS, and a reverse proxy that supports WebSocket upgrades. Shared cPanel hosting without long-running processes or WebSockets is not supported by this script.

1. Provision PostgreSQL and a dedicated database/user. Install dependencies as above. Make the project, `backend/uploads`, and `backend/logs` writable by the service account. Keep `.env` outside public web directories and restrict its permissions (`chmod 600 .env`).
2. Set `RUN_MODE=production`, `ENVIRONMENT=production`, a random `SECRET_KEY` of at least 32 characters, `COOKIE_SECURE=true`, and your public HTTPS origin in `FRONTEND_ORIGINS` and `FRONTEND_BASE_URL`. Set `DATABASE_URL`. Use `BACKEND_URL=http://127.0.0.1:8000` and set `NEXT_PUBLIC_WS_URL=wss://your-domain/ws/feed`. Next.js embeds the WebSocket URL and backend proxy destination at build time; rebuild after changing either.
3. Point the HTTPS reverse proxy's `/ws/` routes to `http://127.0.0.1:8000/ws/` with HTTP/1.1 WebSocket upgrade headers (both `/ws/feed` and `/ws/rooms/...` are required). Proxy all other paths to `http://127.0.0.1:3000`. The Next.js server forwards `/api` and `/media` to the backend. Ensure the proxy forwards the original `Origin` header.
4. Run `bash scripts/run.sh` under a process supervisor such as systemd or Supervisor, configured to restart on failure and stop the process group. The script builds Next.js, applies Alembic migrations and starts one backend worker and one frontend process in the foreground. Configure the supervisor and TLS reverse proxy according to your cPanel server setup.
5. Only set `TRUST_PROXY_HEADERS=true` behind a trusted proxy that overwrites forwarded headers. Back up PostgreSQL and `backend/uploads`; retain `backend/logs` according to your operational policy.

### PM2 deployment example

The following is an alternative to the supervisor setup above for a server with the checkout at `/home/braveactivedev/braveactive_club`, a Python environment at `backend/venv`, and a trusted shell-compatible configuration file at `backend/.env`. Install the application dependencies and PM2 first. Run these commands as the service user; do not run the same services under systemd or another supervisor at the same time. This example does not apply database migrations automatically; apply any required migrations separately before starting the updated backend.

Check `pm2 list` first. The start commands below are for processes that do not already exist:

```bash
(
  set -e
  cd /home/braveactivedev/braveactive_club/backend
  set -a
  source .env
  set +a
  pm2 start ./venv/bin/uvicorn --name braveactive-api --interpreter none -- app.main:app --host 127.0.0.1 --port 8008
)
```

For an existing backend, use `pm2 restart braveactive-api` instead. If `backend/.env` changed, reload it before restarting:

```bash
(
  set -e
  cd /home/braveactivedev/braveactive_club/backend
  set -a
  source .env
  set +a
  pm2 restart braveactive-api --update-env
)
```

Build and start the frontend. If `braveactive-frontend` already exists, run `pm2 delete braveactive-frontend` before the `pm2 start` command below.

```bash
(
  set -e
  cd /home/braveactivedev/braveactive_club/frontend
  BACKEND_URL=http://127.0.0.1:8008 NEXT_PUBLIC_WS_URL=wss://braveactive.dev.bravesoft.vn/ws/feed npm run build
  mkdir -p .next/standalone/public .next/standalone/.next/static
  if [ -d public ]; then cp -R public/. .next/standalone/public/; fi
  cp -R .next/static/. .next/standalone/.next/static/
  HOSTNAME=127.0.0.1 PORT=3003 pm2 start .next/standalone/server.js --name braveactive-frontend
)
```

Replace the domain and paths when deploying elsewhere. Rebuild after changing either build URL. Configure the HTTPS reverse proxy to forward `/ws/` to `127.0.0.1:8008` with WebSocket upgrades and all other routes to `127.0.0.1:3003`, preserving the original `Origin` header. Keep exactly one backend worker.

Check `pm2 status`, `pm2 logs`, `curl -fsS http://127.0.0.1:8008/health`, and `curl -fsSI http://127.0.0.1:3003`. Once both services are healthy, run `pm2 save`. To restore them after reboot, run `pm2 startup` and follow its printed instructions. PM2's saved process configuration may contain environment values, so restrict access to the service user's PM2 files.

### Automatic deployment with GitHub Actions

The workflow in `.github/workflows/deploy.yml` deploys pushes to `main` (including merged pull requests). Direct pushes to `main` also deploy; protect the branch if deployments must only come from reviewed pull requests. A manual run is available from the Actions tab. Deployments use the Git commit that triggered the workflow and are serialized.

One-time VPS setup:

1. As a dedicated deployment/service user, clone this repository on the VPS and check out `main`. Configure SSH authentication for `git fetch origin main` from the VPS without interactive prompts, including GitHub's verified host key. Create the backend virtual environment and configure the VPS `.env` as described above; `RUN_MODE` and `ENVIRONMENT` must both be `production`. The deployment path must be an absolute path using only letters, digits, `/`, `.`, `_` and `-`.
2. Copy `scripts/braveactive.service.example` to `/etc/systemd/system/braveactive.service`, replace `User` and both paths with the actual deployment user and repository path, then run `sudo systemctl daemon-reload` and `sudo systemctl enable --now braveactive.service`. Check `systemctl status braveactive.service` and verify both services respond. The service runs the existing start script, which builds the frontend and applies migrations on startup.
3. Allow the deployment user to run **only** `systemctl restart braveactive.service` without a password using a narrowly scoped sudoers entry installed with `visudo` (verify the `systemctl` path on the VPS):

   ```text
   DEPLOY_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart braveactive.service
   ```

4. Create a GitHub **Environment** named `production`. Configure its secrets `DEPLOY_SSH_PRIVATE_KEY` (dedicated SSH key for the VPS deployment user) and `DEPLOY_SSH_KNOWN_HOSTS` (the VPS host-key line, independently verified against the server's fingerprint). Set environment variables `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_PATH`, and optionally `DEPLOY_PORT` (defaults to `22`). For a non-default port, use the `[host]:port` format in the known-hosts entry. Do not disable SSH host-key checking.

`DATABASE_URL`, `SECRET_KEY` and other runtime settings remain in the protected VPS `.env`, not in workflow output. They are **not** automatically synchronized from GitHub Secrets. `NEXT_PUBLIC_WS_URL` is read from the VPS `.env` during each build. If you change GitHub or VPS settings, rerun the workflow manually to apply them; the bootstrap admin script is never run automatically.

Deployment refuses to overwrite locally modified tracked files and requires a fast-forward from the server's `main` checkout. It installs dependencies, restarts the service, and checks backend `/health` and the frontend. Startup may interrupt service while the build and migrations run. A failed deployment does **not** roll back the source or database; inspect `journalctl -u braveactive.service`, repair the issue and rerun the workflow. Back up the database before applying migrations.

## Authentication and administration

- Only `@bravesoft.vn` and `@bravesoft.com.vn` addresses can log in or request a reset. Public registration is disabled; reset requests create pending requests for an administrator and no email is sent.
- Optional Bravesoft IS OAuth 2.0 Authorization Code + PKCE (S256) SSO is enabled when `ERP_PUBLIC_URL`, `SSO_CLIENT_ID`, `SSO_CLIENT_SECRET`, and `SSO_REDIRECT_URI` are set. `ERP_INTERNAL_URL` defaults to `ERP_PUBLIC_URL`; `APP_PUBLIC_URL` defaults to the origin of `SSO_REDIRECT_URI` (or can be set explicitly with a trailing slash). Register the exact HTTPS callback `https://your-domain/sso/callback` with ERP. Each login calls `/oauth/client-check` using form encoding, binds a one-time state and PKCE verifier to an HttpOnly browser cookie, then exchanges the code and checks the staff profile server-side. The backend rechecks ERP staff status on authenticated requests; ERP unavailability fails closed for SSO sessions. New SSO-created users receive only the regular-member role, and `admin_flg` is never used to grant app privileges. After ERP authentication, if the returned staff identity matches an existing account by trusted email (or a legacy ERP identity needs migration), the user must confirm before the account password is replaced with an unusable random hash, existing sessions are revoked, and password login is disabled. Declining leaves the account unchanged. The short-lived pending migration and ERP tokens are stored server-side and encrypted at rest. `SSO_ALLOW_EMAIL_LINKING` defaults to `true` for this migration; set it to `false` to require manual identity linking. Keep it enabled only while ERP email claims are canonical and trusted. Keep the client secret and encrypted session tokens server-side only. Logout revokes the token for that app session and then sends the browser through ERP SSO logout. Public registration is disabled; administrators provision local accounts.
- Admins **must verify the requester's identity through an internal channel before approval**, manually set a temporary password, and send it separately. The user must change it after signing in. A reset does not affect the account until approval; approval revokes existing sessions and authenticated WebSockets.
- `/admin` supports user management, account-request approval/rejection, post moderation and an activity-approval queue. Member-created activities remain private until approved; activities created by admins are published immediately. Deleting a user permanently removes their posts, comments and likes; activity registrations are name-based and are not linked to user accounts.
- The notification inbox is stored in PostgreSQL for offline delivery; authenticated WebSockets push live updates. Presence uses the in-memory WebSocket hub, so run exactly one backend worker.

## Security and operations

- The frontend proxies API/media requests to the backend so the HttpOnly, SameSite session cookie remains first-party.
- Authenticated writes require a session-bound CSRF token; the backend also checks Origin and limits request rates.
- Link previews restrict protocols, redirects, response size and public IP resolution. Uploaded images are verified and re-encoded.
- Backend diagnostics are written to `backend/logs/backend-YYYY-MM-DD.log`. Do not log passwords, codes, cookies or request bodies.
- There is no migration of old Redis data; export/import separately if needed.
