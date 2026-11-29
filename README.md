# LifeDesk

**Local-Only Personal AI Chief of Staff**
Built for **Homingo Hackathon · Edition 01 · Agents Track (Problem A3)**

LifeDesk is a local-first AI assistant that helps manage emails, calendar events, and personal bills using a bounded ReAct agent powered by **local Ollama (`qwen3:8b`)**, **FastAPI**, **SQLite**, and **React + Vite**. Every mutating or external-facing action (`send_email`, `create_event`, `pay_bill`) is strictly gated behind an explicit human approval workflow with immutable snapshots, conflict checks, and simulated execution.

---

## Table of Contents

1. [Problem Statement & Motivation](#1-problem-statement--motivation)
2. [Key Features Implemented](#2-key-features-implemented)
3. [Privacy & Security Guarantees](#3-privacy--security-guarantees)
4. [Architecture Diagram](#4-architecture-diagram)
5. [Directory Structure](#5-directory-structure)
6. [Prerequisites](#6-prerequisites)
7. [Local Setup & Installation (Windows)](#7-local-setup--installation-windows)
8. [Ollama Setup & Model Download](#8-ollama-setup--model-download)
9. [Running Backend & Frontend Independently](#9-running-backend--frontend-independently)
10. [Seeding Synthetic Demo Data](#10-seeding-synthetic-demo-data)
11. [How to Use the Application](#11-how-to-use-the-application)
12. [Approval Engine & Safety Design](#12-approval-engine--safety-design)
13. [Simulated Financial & Email Behaviour](#13-simulated-financial--email-behaviour)
14. [Privacy & PII Redaction Design](#14-privacy--pii-redaction-design)
15. [Database Design & Concurrency](#15-database-design--concurrency)
16. [Testing & Verification](#16-testing--verification)
17. [Troubleshooting](#17-troubleshooting)
18. [Known Limitations & Non-Goals](#18-known-limitations--non-goals)
19. [Hackathon Track Attribution & Disclaimer](#19-hackathon-track-attribution--disclaimer)

---

## 1. Problem Statement & Motivation

Personal productivity workflows—triaging emails, scheduling around calendar conflicts, and paying recurring bills—involve sensitive personal context and irreversible side effects. Cloud AI assistants require sending private correspondence and financial records to third-party servers, and naive agent loops risk executing unverified tool calls.

**LifeDesk** keeps inference, storage, and UI strictly on `127.0.0.1` while enforcing human-in-the-loop control before any email send, calendar write, or bill payment occurs.

---

## 2. Key Features Implemented

- **Bounded ReAct Agent Loop (`MAX_STEPS = 8`):** Uses Ollama structured JSON output (`format=AGENT_OUTPUT_SCHEMA`) with strict parsing, fenced-JSON fallback, and a cap of 2 consecutive parse failures before clean recovery.
- **Strict 8-Tool Allowlist:**
  - *Read-only tools (no approval needed):* `read_emails`, `list_events`, `list_bills`, `get_daily_briefing`.
  - *Reversible local draft (no approval needed):* `draft_email`.
  - *Approval-gated tools (`requires_approval = True`):* `send_email`, `create_event`, `pay_bill`.
- **Real-Time SSE Chat & Persistence:** `POST /api/chat` streams `tool_call`, `tool_result`, `pending_action`, `token`, `error`, and `done` events over Server-Sent Events while persisting multi-turn history in SQLite.
- **Human-in-the-Loop Approval Centre & Inline Chat Cards:** Approve (with two-step confirmation), **Edit** (superseding the original action and queuing a fresh pending approval), or **Reject** pending actions.
- **Immutable Approval Snapshots & Integrity Hashing:** `send_email` stores `snapshot_json` (`to_addr`, `subject`, `body`) plus a SHA-256 `snapshot_hash`; approval fails with `409 Conflict` if the draft changed since queuing.
- **Two-Phase Calendar Conflict Detection:** Overlaps against scheduled events are checked both when `create_event` is queued and again inside the approval `BEGIN IMMEDIATE` transaction.
- **PII-Redacted Activity History:** All tool calls, approval grants, edits, and rejections are logged to `activity_log` with email addresses and phone numbers masked.

---

## 3. Privacy & Security Guarantees

- **Local-only inference:** Calls local Ollama at `http://127.0.0.1:11434` (`qwen3:8b`); zero cloud LLM SDKs or API keys.
- **Local-only network binding:** FastAPI binds to `127.0.0.1:8000`; Vite binds to `127.0.0.1:5173`. CORS allows only `http://localhost:5173` and `http://127.0.0.1:5173` with `allow_credentials=False`.
- **Strict schema validation:** All 8 tool schemas and REST inputs inherit `ConfigDict(extra="forbid")`, reject booleans masquerading as integers, and validate ranges before dispatch.
- **Parameterized SQLite queries:** No string interpolation of user inputs into SQL values; `LIKE` wildcards (`%`, `_`, `\`) are escaped explicitly.
- **Safe seeding by default:** Normal startup and `python -m app.seed` preserve existing data; the optional HTTP dev seed route (`POST /api/seed`) is disabled unless `LIFEDESK_ENABLE_DEV_SEED=true` and requires explicit `reset=true&force=true`.

---

## 4. Architecture Diagram

```mermaid
flowchart LR
    UI["React + Vite UI (127.0.0.1:5173)"] -->|"POST /api/chat (SSE)"| API["FastAPI Backend (127.0.0.1:8000)"]
    UI -->|"GET/POST /api/approvals, /api/drafts, /api/activity"| API
    API -->|"Structured JSON (format schema)"| LLM["Local Ollama (127.0.0.1:11434 · qwen3:8b)"]
    API -->|"Strict Allowlist + Pydantic Validation"| TOOLS["Tool Registry (8 Tools)"]
    TOOLS -->|"Read / Draft"| DB["SQLite WAL + BEGIN IMMEDIATE"]
    TOOLS -->|"Gated Write"| APP["ApprovalService (Snapshots & Conflict Checks)"]
    APP -->|"Approved Transaction + PII-Redacted Log"| DB
```

---

## 5. Directory Structure

```text
Homingo-LifeDesk/
├── .gitignore
├── README.md
├── backend/
│   ├── pytest.ini
│   ├── requirements.txt
│   ├── app/
│   │   ├── __init__.py
│   │   ├── config.py                  # Local bindings, CORS, timeouts, env overrides
│   │   ├── database.py                # Schema DDL, WAL/busy_timeout pragmas, BEGIN IMMEDIATE
│   │   ├── main.py                    # FastAPI factory, CORS, lifespan schema init
│   │   ├── seed.py                    # Non-destructive synthetic demo data CLI
│   │   ├── agent/
│   │   │   ├── engine.py              # ReAct loop (run / run_stream), OllamaChatClient
│   │   │   ├── parser.py              # AgentOutput schema, strict + fenced JSON parser
│   │   │   └── prompts.py             # System prompt & reprompt builder
│   │   ├── routes/
│   │   │   ├── activity.py            # GET /api/activity
│   │   │   ├── approvals.py           # GET/POST /api/approvals
│   │   │   ├── chat.py                # POST /api/chat (SSE), GET /api/chat/history
│   │   │   ├── data.py                # GET /api/emails, /api/calendar/events, /api/bills, drafts CRUD
│   │   │   ├── health.py              # GET /api/health (SQLite + Ollama + qwen3:8b)
│   │   │   └── seed.py                # Disabled by default; gated dev reset endpoint
│   │   ├── services/
│   │   │   ├── activity_logger.py     # Audit log writer & paginated query
│   │   │   ├── approval_service.py    # Pending queue, SHA-256 snapshots, Edit/Approve/Reject
│   │   │   └── redaction.py           # Email/phone regex PII redactor
│   │   └── tools/
│   │       ├── bill_tools.py          # list_bills, execute_pay_bill (simulated)
│   │       ├── briefing_tools.py      # get_daily_briefing
│   │       ├── calendar_tools.py      # list_events, find_calendar_conflicts, execute_create_event
│   │       ├── email_tools.py         # read_emails, draft_email, update_draft, execute_send_email
│   │       ├── registry.py            # Strict 8-tool allowlist & approval metadata
│   │       └── schemas.py             # Pydantic v2 strict argument schemas
│   └── tests/
│       ├── test_activity_and_drafts.py
│       ├── test_agent_engine.py
│       ├── test_approval_workflow.py
│       ├── test_calendar_conflicts.py
│       ├── test_chat_api.py
│       ├── test_day1_health_and_db.py
│       ├── test_llm_parser.py
│       ├── test_read_tools_and_seed.py
│       ├── test_seed_safety.py
│       ├── test_simulated_payments.py
│       └── test_tool_schemas.py
├── docs/
│   ├── DEMO_SCRIPT.md
│   ├── PRESENTATION_OUTLINE.md
│   └── SCREENSHOT_CHECKLIST.md
└── frontend/
    ├── index.html
    ├── package.json
    ├── package-lock.json
    ├── vite.config.js
    └── src/
        ├── App.jsx                    # Tabs (Chat, Approval Centre, Activity History) & health strip
        ├── index.css
        ├── main.jsx
        ├── api/
        │   └── client.js              # REST helpers (health, chat history, approvals, drafts, activity)
        ├── components/
        │   ├── ActivityHistory.jsx
        │   ├── ApprovalCard.jsx       # Approve (confirm bar), Edit/Supersede form, Reject
        │   ├── ApprovalCentre.jsx
        │   ├── Chat.jsx               # Streaming chat UI + inline ApprovalCards
        │   ├── MessageBubble.jsx
        │   ├── SimulationBanner.jsx
        │   └── ToolCallIndicator.jsx
        └── hooks/
            └── useSSE.js              # Fetch-based SSE parser with AbortController cancellation
```

---

## 6. Prerequisites

- **OS:** Windows 10/11 (PowerShell)
- **Python:** 3.11+ (verified with Python 3.13.9)
- **Node.js & npm:** Node.js 18+ (verified with Node v24.22.3, npm 11.19.1)
- **Ollama:** Local Ollama installation (verified with Ollama 0.40.16)

---

## 7. Local Setup & Installation (Windows)

```powershell
# 1. Backend virtual environment and dependencies
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
cd ..

# 2. Frontend dependencies
cd frontend
npm ci
cd ..
```

*(Note: If `node` or `npm` is not on your default PowerShell `PATH`, prepend `C:\Program Files\nodejs` to `$env:PATH`.)*

---

## 8. Ollama Setup & Model Download

```powershell
# Pull the configured model (matches settings.OLLAMA_MODEL = "qwen3:8b")
ollama pull qwen3:8b

# Start Ollama if the background service is not already running
ollama serve

# Verify local reachability on 127.0.0.1:11434
Invoke-RestMethod http://127.0.0.1:11434/api/tags
```

---

## 9. Running Backend & Frontend Independently

**Terminal 1 — FastAPI Backend (`http://127.0.0.1:8000`):**

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**Terminal 2 — React + Vite Frontend (`http://127.0.0.1:5173`):**

```powershell
cd frontend
npm run dev
```

Verify backend health at `http://127.0.0.1:8000/api/health` (or via the top-right status strip in the UI).

---

## 10. Seeding Synthetic Demo Data

LifeDesk includes an idempotent, strictly synthetic demo dataset (1 user profile, 13 emails, 7 calendar events, 6 bills in INR paise, and 1 unsent draft):

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.seed
```

- **Non-destructive by default:** Running `python -m app.seed` when any data already exists inserts missing starter records only if tables are empty and never wipes existing conversations, drafts, or approvals.
- **Explicit reset (destructive):** Only pass `--reset --force` on a dedicated demo DB if you intentionally want to wipe and re-seed from scratch:

```powershell
# Example using a separate demo database path
$env:LIFEDESK_DB_PATH = "$env:TEMP\lifedesk_demo.db"
.\.venv\Scripts\python.exe -m app.seed --reset --force
```

---

## 11. How to Use the Application

1. Open `http://127.0.0.1:5173` in your browser and confirm both **SQLite OK** and **Ollama: qwen3:8b** badges are green.
2. **Chat Tab:** Ask LifeDesk natural-language requests such as:
   - *"Give me my daily briefing."*
   - *"Show my unread emails and unpaid bills."*
   - *"Draft a polite reply to the landlord email confirming the renewal."*
   - *"Queue sending draft #1 for my approval."*
   - *"Schedule a 1-hour Project Review tomorrow at 3:00 PM."*
   - *"Prepare payment for the City Electricity Board bill."*
3. **Inline & Approval Centre Review:** Inspect tool arguments, snapshotted email/event/bill details, and any calendar conflict warnings.
   - Click **Approve** → **Confirm Approve** to execute locally inside a transaction.
   - Click **Edit** to revise parameters (or draft subject/body for `send_email`), marking the old action `SUPERSEDED` and queuing a new `PENDING` action for fresh approval.
   - Click **Reject** to cancel the queued action without touching domain state.
4. **Activity History Tab:** Filter chronological, PII-redacted audit entries by outcome (`all`, `success`, `pending`, `rejected`, `failure`).

---

## 12. Approval Engine & Safety Design

- **No silent side effects:** In the agent loop (`AgentEngine.run_stream`), any tool with `requires_approval=True` is intercepted before execution and routed through `ApprovalService.create_pending_action`, returning a `pending_approval` status and snapshot to the agent and streaming a `pending_action` SSE event to the UI.
- **Snapshot separation & SHA-256 verification:** For `send_email`, `action_args_json` stores only `{"draft_id": ...}` while `snapshot_json` + `snapshot_hash` freeze `to_addr`, `subject`, and `body`. If the draft changes before approval, approval is rejected with HTTP `409` (`draft_modified`).
- **Two-phase conflict detection:** `create_event` blocks overlapping scheduled events when queued and re-checks inside `BEGIN IMMEDIATE` on approval (returning `409` and persisting an `approval_rejected` audit row if a conflict arose in the meantime).
- **Edit & Supersede workflow:** Editing calls `POST /api/approvals/{id}` with `{ "decision": "edit", "modified_args": ... }`, marking the original record `superseded`, regenerating snapshots/hashes, and inserting a new `pending` action that requires fresh approval.
- **Concurrency safety:** Every approval decision executes inside `BEGIN IMMEDIATE`, preventing duplicate or parallel approvals (`200 OK` vs `409 Conflict`).

---

## 13. Simulated Financial & Email Behaviour

LifeDesk intentionally contains **no SMTP/IMAP clients and no payment gateways**:

- **`send_email` (Simulated):** On approval, updates `email_drafts.status` to `'sent_simulated'` and records `sent_at`. Zero network emails are transmitted.
- **`pay_bill` (Simulated):** Verifies bill status is unpaid and `amount_paise` matches the DB bill, then updates `bills.status` to `'paid_simulated'` and records `paid_at`. Zero real money is moved.
- Persistent UI banners (`SimulationBanner`) and result notices explicitly mark both workflows as simulated.

---

## 14. Privacy & PII Redaction Design

`backend/app/services/redaction.py` applies `redact_pii()` before writing summaries to `activity_log.summary_redacted`:

- Masks email addresses as `[REDACTED_EMAIL]`.
- Masks phone-like sequences (`+XX-...`, `(XXX) ...`, `XXX-XXXX`, 10–15 digit numbers) as `[REDACTED_PHONE]` while preserving ISO dates (`2026-11-28`) and integer amounts in paise (`185000`).

---

## 15. Database Design & Concurrency

SQLite (`backend/data/lifedesk.db` by default, overridable via `LIFEDESK_DB_PATH`) uses 9 tables:
`user_profile`, `emails`, `email_drafts`, `calendar_events`, `bills`, `conversations`, `messages`, `pending_actions`, and `activity_log`.

Every connection configures:
- `isolation_level=None` with explicit `BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK` for writes
- `PRAGMA busy_timeout = 5000`
- `PRAGMA foreign_keys = ON`
- `PRAGMA journal_mode = WAL` and `PRAGMA synchronous = NORMAL`

---

## 16. Testing & Verification

```powershell
# Backend test suite (73 unit & API/DB integration tests)
backend\.venv\Scripts\python.exe -m pytest backend\tests -v

# Frontend production build and dependency security audit
cd frontend
npm run build
npm audit
```

---

## 17. Troubleshooting

- **`Ollama Offline` in Health Strip:** Ensure Ollama is running (`ollama serve`) on `127.0.0.1:11434` and `qwen3:8b` is installed (`ollama pull qwen3:8b`).
- **`npm` or `node` not recognized in PowerShell:** Add `C:\Program Files\nodejs` to `$env:PATH` or restart your terminal after installing Node.js.
- **SQLite database file missing or empty:** Run `backend\.venv\Scripts\python.exe -m app.seed` from `backend/`.
- **Slow first chat response:** The first request after starting Ollama loads `qwen3:8b` into RAM/VRAM; `OLLAMA_CHAT_TIMEOUT_SEC` defaults to `60.0` seconds.

---

## 18. Known Limitations & Non-Goals

- **Local single-user scope:** Designed for single-user localhost execution without user authentication or multi-tenant isolation.
- **Simulated integrations:** Emails, calendar events, and bill payments operate exclusively against local SQLite tables rather than Gmail, Google Calendar, or UPI/bank APIs.
- **Model determinism:** Smaller local quantized models (`qwen3:8b`) depend on local CPU/GPU speed and may occasionally require the built-in reprompt recovery step.
- **Email draft editing in Approval UI:** Editing a pending `send_email` action's subject or body updates the linked unsent draft via `POST /api/drafts/{id}` and then supersedes the old pending action via `POST /api/approvals/{id}` (`decision="edit"`).

---

## 19. Hackathon Track Attribution & Disclaimer

Created for **Homingo Hackathon · Edition 01 · Agents Track (Problem A3: Personal AI Chief of Staff)**.
All seeded names, email addresses, calendar schedules, and INR bill amounts are fictional synthetic data. Financial payments and email deliveries are strictly simulated locally.
