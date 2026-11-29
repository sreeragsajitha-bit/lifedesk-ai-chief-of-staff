# LifeDesk — Hackathon Screenshot Checklist

Capture these real screenshots from the live local UI (`http://127.0.0.1:5173`) before submitting slides or Devpost/GitHub showcase media:

| # | Shot | What Should Be Visible | Status |
|---|---|---|---|
| 1 | **Header & Briefing Chat** | Green `SQLite OK` & `Ollama: qwen3:8b` badges, user prompt asking for daily briefing, expanded `ToolCallIndicator` (`get_daily_briefing`), streamed assistant answer | Pending User Capture |
| 2 | **Inline Email Approval Card** | `draft_email` completed + `send_email` inline `ApprovalCard` showing `PENDING`, `Simulated` badge, To/Subject/Body snapshot, and **Approve / Edit / Reject** buttons | Pending User Capture |
| 3 | **Approval Edit & Supersede** | `ApprovalCard` Edit form open (or resulting `SUPERSEDED` original card paired with fresh `PENDING` revised card) | Pending User Capture |
| 4 | **Approval Centre Tab** | Dedicated **Approval Centre** tab showing status filter pills, `SIMULATED ENVIRONMENT` banner, `pay_bill` INR amount (`INR 1,850.00 (185000 paise)`), and `Confirm Approve` bar | Pending User Capture |
| 5 | **Calendar Conflict Warning** | `create_event` conflict alert (`Scheduling Conflict Detected` or `conflict_detected` tool output) | Pending User Capture |
| 6 | **PII-Redacted Activity History** | **Activity History** tab with outcome badges (`SUCCESS`, `PENDING`, `REJECTED`) and `[REDACTED_EMAIL]` / `[REDACTED_PHONE]` entries | Pending User Capture |
