# LifeDesk — Hackathon Demo Script (3–5 Minutes)

**Target Duration:** ~4 minutes
**Environment:** Local Windows machine running Ollama (`127.0.0.1:11434`, `qwen3:8b`), FastAPI (`127.0.0.1:8000`), and Vite (`127.0.0.1:5173`).

---

## Pre-Demo Reliability Checklist & Isolated Dataset Prep

To avoid mutating your working database (`backend/data/lifedesk.db`), launch the demo backend against a fresh isolated demo DB:

```powershell
# Terminal 1: Prepare fresh synthetic demo DB & start FastAPI
$env:LIFEDESK_DB_PATH = "$env:TEMP\lifedesk_hackathon_demo.db"
cd backend
.\.venv\Scripts\python.exe -m app.seed --reset --force
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```powershell
# Terminal 2: Start Vite frontend
cd frontend
npm run dev
```

```powershell
# Quick pre-flight check before presenting
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

Confirm:
- Header badges show **SQLite OK** and **Ollama: qwen3:8b**.
- Keep a terminal open or notes handy reminding judges everything runs offline on `127.0.0.1`.

---

## Scene-by-Scene Walkthrough

### 1. Opening & Architecture Hook (0:00 – 0:40)
- **Show:** `http://127.0.0.1:5173` header health badges (**SQLite OK**, **Ollama: qwen3:8b**).
- **Talk Track:**
  *"LifeDesk is a local-only AI Chief of Staff built for Problem A3. Your emails, schedule, and bills stay in local SQLite, and inference runs locally on Qwen3:8B via Ollama — zero cloud API keys, zero external data leaks. Crucially, the agent can read and draft freely, but cannot send an email, add a calendar event, or pay a bill without your explicit snapshotted approval."*

### 2. Morning Briefing & Read Tools (0:40 – 1:25)
- **Prompt in Chat:**
  `Give me my daily briefing and highlight urgent unread emails and due bills.`
- **Point Out:**
  - SSE `ToolCallIndicator` expands to show `get_daily_briefing` (or `read_emails` / `list_bills`) arguments and structured SQLite output.
  - Token-by-token streamed summary referencing seeded events, urgent landlord/electricity emails, and due bills.

### 3. Draft + Approval + Edit/Supersede Flow (1:25 – 2:35)
- **Prompt in Chat:**
  `Draft a short reply to email #1 confirming we want to renew the lease, and queue sending it for my approval.`
- **Point Out:**
  - `draft_email` runs without blocking (`requires_approval = false`).
  - `send_email` stops at the gate and renders an inline **ApprovalCard** (`PENDING`, `Simulated` badge, `To`, `Subject`, `Body` snapshot).
- **Demonstrate Edit & Supersede:**
  - Click **Edit** on the inline `send_email` card, append `"Please share the updated agreement PDF."` to the body, and click **Save & Queue New Approval**.
  - Point out that the original action flips to **SUPERSEDED** (locked against stale execution) and a fresh **PENDING** action appears with a recomputed snapshot and SHA-256 hash.
- **Approve the Revised Action:**
  - Click **Approve** → **Confirm Approve** → note `SIMULATED EMAIL SEND — no real email was transmitted` (`sent_simulated`).

### 4. Calendar Conflict Detection & Simulated Bill Payment (2:35 – 3:35)
- **Step A (Calendar):** Ask:
  `Schedule a 1-hour Project Sync tomorrow at 4:00 PM.` *(or pick an open slot vs seeded Dentist/Lecture slot to show conflict detection!)*
  If conflicting, highlight `conflict_detected`; if open, show the `create_event` approval card, then **Reject** or **Approve** it.
- **Step B (Simulated Payment):** Ask:
  `Prepare payment of 185000 paise for bill #2 (City Electricity Board).`
  - Show the `pay_bill` approval card displaying `INR 1,850.00 (185000 paise)` and the warning: `SIMULATED PAYMENT — no real money will be transferred.`
  - Click **Approve** → **Confirm Approve** → note `paid_simulated`.

### 5. Auditability & PII Redaction (3:35 – 4:15)
- **Switch to:** **Activity History** tab.
- **Point Out:**
  - Chronological ledger of `tool_call`, `approval_edited`, `approval_granted`, and `approval_rejected`.
  - Email addresses and phone numbers are masked as `[REDACTED_EMAIL]` / `[REDACTED_PHONE]`, while paise amounts and dates remain legible.
  - Mention 73 automated tests passing (including `BEGIN IMMEDIATE` concurrency serialization tests and SHA-256 snapshot integrity checks).
