# LifeDesk — Hackathon Presentation Outline

**Track:** Homingo Hackathon · Edition 01 · Agents Track (Problem A3)
**Project:** LifeDesk — Local-Only Personal AI Chief of Staff

---

## Slide 1: Title & Hook
- **LifeDesk:** Private, Local-Only Personal AI Chief of Staff.
- Runs 100% on `127.0.0.1` (Ollama `qwen3:8b` + FastAPI + SQLite WAL + React/Vite).
- Zero cloud LLM dependencies, zero API keys, human-in-the-loop safety by construction.

## Slide 2: The Problem
- Personal chiefs of staff touch our most sensitive records: emails, calendars, and bills.
- Cloud agents leak private context off-device.
- Unconstrained autonomous tool loops risk silent mistakes (wrong recipient, double payments, calendar double-bookings).

## Slide 3: System Architecture
- **Local Frontend (`127.0.0.1:5173`):** React 18 + Vite 6 with SSE streaming Chat, inline & tabbed Approval Centre, and Activity History.
- **Local Backend (`127.0.0.1:8000`):** FastAPI with strict Pydantic v2 (`extra="forbid"`) schemas and `ToolRegistry` allowlist.
- **Local LLM (`127.0.0.1:11434`):** Ollama `qwen3:8b` constrained by `format=AGENT_OUTPUT_SCHEMA`, `MAX_STEPS = 8`, and capped parse retries.
- **Local Storage:** SQLite configured with `WAL`, `PRAGMA busy_timeout = 5000`, `foreign_keys = ON`, and `BEGIN IMMEDIATE` transactions.

## Slide 4: Tiered Autonomy & Approval Snapshots
- **Tier 1 — Autonomous Read (`requires_approval=False`):** `read_emails`, `list_events`, `list_bills`, `get_daily_briefing`.
- **Tier 2 — Reversible Local Draft (`requires_approval=False`):** `draft_email`.
- **Tier 3 — Explicit Approval Gate (`requires_approval=True`):** `send_email`, `create_event`, `pay_bill`.
- **Anti-Tampering Guarantees:**
  - `send_email` freezes a `snapshot_json` + SHA-256 `snapshot_hash` and rejects (`409`) if the draft mutates before approval.
  - `create_event` performs two-phase overlap detection (at queue time and inside `BEGIN IMMEDIATE` on approval).
  - **Edit Flow** supersedes the original action (`superseded`) and queues a new `pending` action requiring fresh confirmation.

## Slide 5: Privacy, Simulation & Auditability
- **Clearly Simulated Execution:** `sent_simulated` email drafts and `paid_simulated` bills — zero real emails or money transfers.
- **PII Redaction:** `activity_log` masks email addresses and phone numbers automatically before persistence.
- **Concurrency Safety:** `BEGIN IMMEDIATE` prevents concurrent double-approval race conditions (`200 OK` vs `409 Conflict`).

## Slide 6: Live Demo Flow
1. Health strip (`SQLite OK`, `Ollama: qwen3:8b`).
2. Morning briefing (`get_daily_briefing` via SSE).
3. Draft email → `send_email` gate → **Edit & Supersede** → Approve (`sent_simulated`).
4. Calendar conflict check & simulated INR bill payment (`paid_simulated`).
5. PII-redacted **Activity History** tab.

## Slide 7: Verification & Engineering Quality
- Automated `pytest` suite covering schemas, parser, ReAct loop, SSE/history persistence, SQLite concurrency, conflict checks, snapshot tampering, edit/supersede flow, PII redaction, and non-destructive seeding.
- Clean `vite build` with `0` `npm audit` vulnerabilities.
- Non-destructive seed safety and full local localhost isolation.
