# Sponsy Bot

Sponsy Bot is an internal sponsorship outreach and relationship tracking system built for student engineering clubs. It automates company research, draft personalization, paced email delivery, and incoming reply classification while enforcing a strict human-in-the-loop approval gate: no email can leave the server without a recorded human sign-off and a matching cryptographic content hash.

## Core Guarantees

1. **Human-in-the-Loop Approval**: Only `POST /api/messages/{id}/approve` can mark an outbound message as `approved`. Approval records the user ID, UTC timestamp, and canonical SHA-256 hash of `(recipient, subject, normalized_body)`. Any subsequent edit voids the approval and resets the message to `draft`.
2. **9-Invariant Pre-Send Guard**: Before any email is transmitted, [`guard.py`](backend/app/guard.py) verifies global pause state, weekday/daytime send window (`Asia/Kolkata`), `approved`/`sending` status, constant-time `hmac.compare_digest` hash match, non-closed target status, follow-up limit, email/domain suppression list, daily send cap, and per-domain hourly cap.
3. **Atomic Dispatch & Idempotency**: `process_send_queue()` claims approved messages using `SELECT ... FOR UPDATE SKIP LOCKED` and transitions them to a `'sending'` lease before SMTP transmission, preventing duplicate sends across concurrent workers or post-SMTP database failures.
4. **Free-Tier Budget Discipline**: All Tavily, Gemini, and Hunter.io calls pass through counted budget wrappers in [`budget.py`](backend/app/budget.py) with 30-day research caching, bounded exponential backoff, and hard daily/monthly caps.
5. **Verified Facts Only**: Research claims extracted by Gemini are checked verbatim against retrieved Tavily source snippets. Unverified claims are flagged and excluded from outreach reasoning.

## System Lifecycle

```text
[Campaign Setup] -> [Target Intake (CSV / Manual)] -> [Research (Tavily + Gemini, 30d cache)]
                                                               |
                                                               v
[Paced SMTP Dispatch] <- [9-Invariant Guard] <- [Human Approval Queue (SHA-256)] <- [LangGraph Graph A]
         |
         v
[IMAP Reply Poller] -> [PII Strip + Gemini Classifier] -> [LangGraph Graph B]
                                                               |
                       +-------------------+-------------------+
                       v                   v                   v
                 [Interested]         [Declined]          [No Reply]
              (Queue meeting)     (Auto-suppress)     (Follow-up draft)
```

## Security Architecture

- **Authentication & Sessions**: Argon2id password hashing (minimum 12 characters), server-side SHA-256 session tokens in `HttpOnly`, `SameSite=Lax` cookies (`Secure` in production), 8-hour idle timeout, 7-day absolute timeout, and DB-persisted login throttling (5 failures in 15 minutes).
- **Two-Factor Authentication**: Mandatory TOTP (`pyotp`) with 10 hashed single-use recovery codes when `APP_ENV=prod`.
- **CSRF & Request Validation**: Per-session `X-CSRF-Token` required on all mutations, strict `Host` and `Origin`/`Referer` validation against `PUBLIC_URL`, and Content Security Policy (`default-src 'self'`).
- **Multi-Instance Rate Limiting**: Sliding-window per-IP rate limits backed by PostgreSQL (`rate_limit_buckets`). Auth endpoints fail closed on storage errors; general API routes use an in-memory fallback.
- **Proxy Trust**: `X-Forwarded-For` and `X-Forwarded-Host` are only honored from explicit IPs, CIDRs, or resolved hostnames configured in `TRUSTED_PROXIES`.
- **Input & Output Hardening**: Formula-injection quoting on CSV exports, `%PDF` magic-byte and 5 MB checks on brochure uploads, `Content-Disposition` filename sanitization, and `https://`/`http://` scheme validation on campaign calendar links.

## Tech Stack

- **Backend**: Python 3.12, FastAPI, SQLAlchemy 2.0, Psycopg 3, Alembic, LangGraph, Pydantic v2
- **Frontend**: React 19, TypeScript (strict mode), Vite, TanStack Query, CSS Modules
- **Database & Proxy**: PostgreSQL 17, Caddy 2 (automatic TLS and security headers)
- **External APIs**: Google Gemini, Tavily Search, Hunter.io, Gmail SMTP/IMAP

## Project Structure

```text
sponsy-bot/
├── backend/
│   ├── app/
│   │   ├── routes/          # FastAPI routers (auth, admin, campaigns, targets, messages, inbox, dashboard, export)
│   │   ├── models.py        # SQLAlchemy ORM models, check constraints, and partial unique indexes
│   │   ├── schemas.py       # Pydantic request/response schemas
│   │   ├── config.py        # Environment-driven settings (pydantic-settings)
│   │   ├── db.py            # Bounded SQLAlchemy connection pool
│   │   ├── security.py      # CSP, Host/Origin checks, proxy trust, PostgreSQL rate limiting
│   │   ├── auth.py          # Argon2id, sessions, CSRF, login throttling
│   │   ├── guard.py         # 9-invariant pre-send safety guard
│   │   ├── mailer.py        # TLS SMTP sender with sending lease and IMAP poller
│   │   ├── send_job.py      # Paced queue worker (SKIP LOCKED + jitter)
│   │   ├── graph.py         # LangGraph Graph A (outreach) and Graph B (events)
│   │   ├── research.py      # Fact extraction, verbatim quote verification, priority scoring
│   │   ├── drafting.py      # Draft validation and canonical SHA-256 approval hashing
│   │   ├── budget.py        # Free-tier rate limiter and daily/monthly credit caps
│   │   └── main.py          # FastAPI app entrypoint and static SPA mount
│   ├── alembic/             # Database schema migrations
│   ├── tests/               # Pytest suite (137 tests against PostgreSQL)
│   ├── Dockerfile           # Multi-stage Node + Python production container
│   └── requirements.txt     # Pinned Python dependencies
├── frontend/
│   ├── src/
│   │   ├── api/             # TanStack Query hooks and in-memory CSRF client
│   │   ├── components/      # Shared layout and navigation
│   │   ├── pages/           # Today, Targets, TargetDetail, Queue, Inbox, Dashboard, Memory, Usage, Admin
│   │   ├── styles/          # Design tokens and base CSS
│   │   └── test/            # Vitest + Testing Library suite (33 tests)
│   └── package.json
├── deploy/                  # Production backup, restore, update scripts, and runbook
├── scripts/                 # Admin bootstrap, DB cleanup, and container entrypoint
├── docs/                    # PRD, architecture, threat model, and route specs
├── compose.yaml             # Local development stack
├── compose.prod.yaml        # Hardened production stack
└── .env.example             # Environment variable template
```

## Local Development Setup

### Prerequisites

- Docker and Docker Compose (or Colima on macOS)
- Python 3.12+
- Node.js 22+ and npm

### 1. Start PostgreSQL and Caddy

```bash
docker compose up -d postgres caddy
```

### 2. Configure Backend & Database

```bash
cp .env.example .env
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
alembic upgrade head
python ../scripts/create_admin.py --email admin@club.org --name "Admin" --password "YourStrongPassword123!"
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### 3. Start Frontend

```bash
cd frontend
npm ci
npm run dev
```

Open `http://localhost:3000` in your browser.

## Environment Variables

Copy `.env.example` to `.env` and configure:

- **Core**: `APP_ENV` (`dev` or `prod`), `DATABASE_URL`, `PUBLIC_URL`, `TIMEZONE` (`Asia/Kolkata`), `TRUSTED_PROXIES` (`127.0.0.1,::1`)
- **AI & Search**: `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_RPM`, `GEMINI_DAILY_CALL_CAP`, `TAVILY_API_KEY`, `TAVILY_MONTHLY_CREDIT_CAP`, `HUNTER_API_KEY`, `HUNTER_MONTHLY_CREDIT_CAP`
- **Mail**: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `IMAP_HOST`, `IMAP_PORT`, `IMAP_USER`, `IMAP_PASSWORD`
- **Pacing**: `DAILY_SEND_CAP` (default `30`, max `40`), `SEND_WINDOW_START_HOUR`, `SEND_WINDOW_END_HOUR`, `MAX_FOLLOWUPS`, `FOLLOWUP_DAYS`
- **Backups**: `BACKUP_AGE_RECIPIENT` (public `age` key for encrypted dumps)

## Verification & Testing

```bash
# Backend lint, formatting, security scan, and tests (from repo root)
backend/.venv/bin/ruff check backend
backend/.venv/bin/ruff format --check backend
backend/.venv/bin/bandit -r backend/app
backend/.venv/bin/pytest backend/tests

# Frontend typecheck, lint, and tests (from frontend/)
npm run typecheck
npm run lint
npm test

# UI / copy tell scanner (from repo root)
backend/.venv/bin/python scripts/ai_tells_scan.py
```

## Production & Operations

Production deployment uses `compose.prod.yaml` and `Caddyfile.prod` (see `deploy/README.md` for full server setup). Setting `APP_ENV=prod` enforces TOTP 2FA, `Secure` cookies, HSTS, strict `Host`/`Origin` validation, and disables `/docs` and `/openapi.json`.

### Encrypted Backups & Restore

```bash
# Create an age-encrypted nightly dump (retains last 7)
./deploy/backup.sh

# Restore from an encrypted dump
./deploy/restore.sh backups/sponsy_backup_YYYYMMDD_HHMMSSZ.sql.gz.age /path/to/key.txt
```
