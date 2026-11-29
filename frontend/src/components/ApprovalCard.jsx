import { useEffect, useState } from "react";
import { actOnApproval, fetchApprovalDetail, updateDraft } from "../api/client";

const STATUS_BADGE_MAP = {
  pending: "badge-approval",
  approved: "badge-ok",
  rejected: "badge-danger",
  superseded: "badge-muted",
};

function formatTime(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export default function ApprovalCard({ action, onResolved, compact = false }) {
  const [confirmingApprove, setConfirmingApprove] = useState(false);
  const [isEditing, setIsEditing] = useState(false);
  const [editForm, setEditForm] = useState({});
  const [origDraftId, setOrigDraftId] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [errorMsg, setErrorMsg] = useState(null);
  const [conflicts, setConflicts] = useState(action.current_conflicts || []);

  useEffect(() => {
    if (action.status !== "pending") {
      setConfirmingApprove(false);
      setIsEditing(false);
    }
  }, [action.status]);

  useEffect(() => {
    let cancelled = false;
    if (action.tool_name === "create_event" && action.status === "pending" && !action.current_conflicts) {
      fetchApprovalDetail(action.id)
        .then((detail) => {
          if (!cancelled && Array.isArray(detail.current_conflicts)) {
            setConflicts(detail.current_conflicts);
          }
        })
        .catch(() => {
          // Ignore preview conflict fetch errors; approval endpoint still enforces server-side.
        });
    }
    return () => {
      cancelled = true;
    };
  }, [action.id, action.tool_name, action.status, action.current_conflicts]);

  const isPending = action.status === "pending";
  const isSimulated = action.tool_name === "pay_bill" || action.tool_name === "send_email";
  const snapshot = action.snapshot || {};

  async function openEditMode() {
    setErrorMsg(null);
    setFeedback(null);
    setConfirmingApprove(false);

    let args = action.action_args;
    let snap = snapshot;
    if (!args) {
      try {
        const detail = await fetchApprovalDetail(action.id);
        args = detail.action_args || {};
        snap = detail.snapshot || snap;
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Failed to load action arguments for editing.");
        return;
      }
    }

    if (action.tool_name === "send_email") {
      const draftIdNum = args.draft_id ?? "";
      setOrigDraftId(draftIdNum === "" ? null : Number(draftIdNum));
      setEditForm({
        draft_id: String(draftIdNum),
        subject: snap.subject || "",
        body: snap.body || "",
      });
    } else if (action.tool_name === "create_event") {
      setEditForm({
        title: args.title ?? snap.title ?? "",
        start_time: args.start_time ?? snap.start_time ?? "",
        end_time: args.end_time ?? snap.end_time ?? "",
        location: args.location ?? snap.location ?? "",
        description: args.description ?? snap.description ?? "",
      });
    } else if (action.tool_name === "pay_bill") {
      setEditForm({
        bill_id: String(args.bill_id ?? snap.bill_id ?? ""),
        amount_paise: String(args.amount_paise ?? snap.amount_paise ?? ""),
      });
    }
    setIsEditing(true);
  }

  async function submitEdit(event) {
    event.preventDefault();
    setSubmitting(true);
    setErrorMsg(null);
    setFeedback(null);

    try {
      let modifiedArgs;
      if (action.tool_name === "send_email") {
        const draftId = Number.parseInt(String(editForm.draft_id), 10);
        if (!Number.isInteger(draftId) || draftId < 1) {
          throw new Error("Draft ID must be a positive integer.");
        }
        const trimmedSubject = (editForm.subject || "").trim();
        const trimmedBody = (editForm.body || "").trim();
        if (!trimmedSubject || !trimmedBody) {
          throw new Error("Subject and body must not be blank.");
        }
        const contentChanged =
          origDraftId !== null &&
          draftId === origDraftId &&
          (trimmedSubject !== (snapshot.subject || "") || trimmedBody !== (snapshot.body || ""));
        if (contentChanged) {
          await updateDraft(draftId, { subject: trimmedSubject, body: trimmedBody });
        }
        modifiedArgs = { draft_id: draftId };
      } else if (action.tool_name === "create_event") {
        const title = (editForm.title || "").trim();
        const startTime = (editForm.start_time || "").trim();
        const endTime = (editForm.end_time || "").trim();
        if (!title || !startTime || !endTime) {
          throw new Error("Title, start time, and end time are required.");
        }
        modifiedArgs = {
          title,
          start_time: startTime,
          end_time: endTime,
        };
        const loc = (editForm.location || "").trim();
        const desc = (editForm.description || "").trim();
        if (loc) modifiedArgs.location = loc;
        if (desc) modifiedArgs.description = desc;
      } else if (action.tool_name === "pay_bill") {
        const billId = Number.parseInt(String(editForm.bill_id), 10);
        const amountPaise = Number.parseInt(String(editForm.amount_paise), 10);
        if (!Number.isInteger(billId) || billId < 1) {
          throw new Error("Bill ID must be a positive integer.");
        }
        if (!Number.isInteger(amountPaise) || amountPaise <= 0) {
          throw new Error("Amount in paise must be a positive integer.");
        }
        modifiedArgs = { bill_id: billId, amount_paise: amountPaise };
      } else {
        throw new Error(`Editing is not supported for tool '${action.tool_name}'.`);
      }

      const res = await actOnApproval(action.id, "edit", modifiedArgs);
      setIsEditing(false);
      setFeedback(
        `Action #${action.id} superseded. Created pending Action #${res.new_action_id} (requires fresh approval).`
      );
      if (onResolved) {
        await onResolved(res);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save edited action.");
      if (err?.status === 409 && onResolved) {
        await onResolved();
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function submitDecision(decision) {
    setSubmitting(true);
    setErrorMsg(null);
    setFeedback(null);
    try {
      const res = await actOnApproval(action.id, decision);
      setConfirmingApprove(false);
      if (decision === "approve") {
        setFeedback(
          res.result?.notice || `Approved and executed ${action.tool_name} (#${action.id}).`
        );
      } else if (decision === "reject") {
        setFeedback(`Action #${action.id} rejected.`);
      }
      if (onResolved) {
        await onResolved(res);
      }
    } catch (err) {
      setConfirmingApprove(false);
      setErrorMsg(err instanceof Error ? err.message : "Failed to process approval decision.");
      if (err?.status === 409 && onResolved) {
        await onResolved();
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <article className={`approval-card ${compact ? "approval-card-compact" : ""}`}>
      <div className="approval-header">
        <div className="approval-title-group">
          <span className="approval-id">Action #{action.id}</span>
          <code>{action.tool_name}</code>
          {isSimulated && (
            <span className="badge badge-sim">Simulated</span>
          )}
        </div>
        <span className={`badge ${STATUS_BADGE_MAP[action.status] || "badge-muted"}`}>
          {action.status.toUpperCase()}
        </span>
      </div>

      <p className="approval-summary">{action.action_summary}</p>

      {action.tool_name === "send_email" && snapshot && (
        <div className="snapshot-box">
          <div className="snapshot-row">
            <strong>To:</strong> <span>{snapshot.to_addr}</span>
          </div>
          <div className="snapshot-row">
            <strong>Subject:</strong> <span>{snapshot.subject}</span>
          </div>
          <div className="snapshot-body">{snapshot.body}</div>
          <p className="meta">
            Simulated email only — approving marks the draft <code>sent_simulated</code> without sending.
          </p>
        </div>
      )}

      {action.tool_name === "create_event" && snapshot && (
        <div className="snapshot-box">
          <div className="snapshot-row">
            <strong>Title:</strong> <span>{snapshot.title}</span>
          </div>
          <div className="snapshot-row">
            <strong>When:</strong> <span>{snapshot.start_time} → {snapshot.end_time}</span>
          </div>
          {snapshot.location && (
            <div className="snapshot-row">
              <strong>Location:</strong> <span>{snapshot.location}</span>
            </div>
          )}
          {snapshot.description && (
            <div className="snapshot-row">
              <strong>Description:</strong> <span>{snapshot.description}</span>
            </div>
          )}
          {conflicts.length > 0 && (
            <div className="alert conflict-warn" role="alert">
              <strong>Scheduling Conflict Detected:</strong>{" "}
              {conflicts.map((c) => `${c.title} (${c.start_time}–${c.end_time})`).join("; ")}
            </div>
          )}
        </div>
      )}

      {action.tool_name === "pay_bill" && snapshot && (
        <div className="snapshot-box">
          <div className="snapshot-row">
            <strong>Payee:</strong> <span>{snapshot.payee}</span>
          </div>
          <div className="snapshot-row">
            <strong>Amount:</strong>{" "}
            <span>
              {snapshot.amount_display} ({snapshot.amount_paise} paise)
            </span>
          </div>
          <div className="snapshot-row">
            <strong>Due Date:</strong> <span>{snapshot.due_date}</span>
          </div>
          <p className="meta sim-warning-text">
            SIMULATED PAYMENT — no real money will be transferred.
          </p>
        </div>
      )}

      <div className="approval-meta">
        <span>Created: {formatTime(action.created_at)}</span>
        {action.resolved_at && <span>Resolved: {formatTime(action.resolved_at)}</span>}
      </div>

      {errorMsg && (
        <div className="alert" role="alert">
          <strong>Action Error:</strong> {errorMsg}
        </div>
      )}

      {feedback && (
        <div className="feedback-ok" role="status">
          {feedback}
        </div>
      )}

      {action.result && (
        <div className="result-summary">
          <strong>Outcome:</strong> <code>{action.result.status}</code>
          {action.result.notice ? ` — ${action.result.notice}` : ""}
        </div>
      )}

      {isPending && (
        <div className="approval-actions">
          {isEditing ? (
            <form className="edit-form" onSubmit={submitEdit}>
              <div className="edit-form-title">
                Edit Action #{action.id} (creates a fresh pending action requiring new approval)
              </div>

              {action.tool_name === "send_email" && (
                <>
                  <label className="edit-field">
                    <span>Draft ID</span>
                    <input
                      type="number"
                      min={1}
                      className="edit-input"
                      value={editForm.draft_id ?? ""}
                      onChange={(e) => setEditForm((p) => ({ ...p, draft_id: e.target.value }))}
                      disabled={submitting}
                    />
                  </label>
                  <label className="edit-field">
                    <span>Subject</span>
                    <input
                      type="text"
                      className="edit-input"
                      value={editForm.subject ?? ""}
                      maxLength={300}
                      onChange={(e) => setEditForm((p) => ({ ...p, subject: e.target.value }))}
                      disabled={submitting || Number(editForm.draft_id) !== origDraftId}
                    />
                  </label>
                  <label className="edit-field">
                    <span>Body</span>
                    <textarea
                      rows={4}
                      className="edit-textarea"
                      value={editForm.body ?? ""}
                      maxLength={10000}
                      onChange={(e) => setEditForm((p) => ({ ...p, body: e.target.value }))}
                      disabled={submitting || Number(editForm.draft_id) !== origDraftId}
                    />
                  </label>
                </>
              )}

              {action.tool_name === "create_event" && (
                <>
                  <label className="edit-field">
                    <span>Title</span>
                    <input
                      type="text"
                      className="edit-input"
                      value={editForm.title ?? ""}
                      maxLength={200}
                      onChange={(e) => setEditForm((p) => ({ ...p, title: e.target.value }))}
                      disabled={submitting}
                    />
                  </label>
                  <label className="edit-field">
                    <span>Start Time (ISO 8601)</span>
                    <input
                      type="text"
                      className="edit-input"
                      value={editForm.start_time ?? ""}
                      onChange={(e) => setEditForm((p) => ({ ...p, start_time: e.target.value }))}
                      disabled={submitting}
                    />
                  </label>
                  <label className="edit-field">
                    <span>End Time (ISO 8601)</span>
                    <input
                      type="text"
                      className="edit-input"
                      value={editForm.end_time ?? ""}
                      onChange={(e) => setEditForm((p) => ({ ...p, end_time: e.target.value }))}
                      disabled={submitting}
                    />
                  </label>
                  <label className="edit-field">
                    <span>Location (optional)</span>
                    <input
                      type="text"
                      className="edit-input"
                      value={editForm.location ?? ""}
                      maxLength={200}
                      onChange={(e) => setEditForm((p) => ({ ...p, location: e.target.value }))}
                      disabled={submitting}
                    />
                  </label>
                  <label className="edit-field">
                    <span>Description (optional)</span>
                    <textarea
                      rows={2}
                      className="edit-textarea"
                      value={editForm.description ?? ""}
                      maxLength={2000}
                      onChange={(e) => setEditForm((p) => ({ ...p, description: e.target.value }))}
                      disabled={submitting}
                    />
                  </label>
                </>
              )}

              {action.tool_name === "pay_bill" && (
                <>
                  <label className="edit-field">
                    <span>Bill ID</span>
                    <input
                      type="number"
                      min={1}
                      className="edit-input"
                      value={editForm.bill_id ?? ""}
                      onChange={(e) => setEditForm((p) => ({ ...p, bill_id: e.target.value }))}
                      disabled={submitting}
                    />
                  </label>
                  <label className="edit-field">
                    <span>Amount (paise)</span>
                    <input
                      type="number"
                      min={1}
                      className="edit-input"
                      value={editForm.amount_paise ?? ""}
                      onChange={(e) => setEditForm((p) => ({ ...p, amount_paise: e.target.value }))}
                      disabled={submitting}
                    />
                  </label>
                </>
              )}

              <div className="edit-actions">
                <button type="submit" className="btn-edit" disabled={submitting}>
                  {submitting ? "Saving..." : "Save & Queue New Approval"}
                </button>
                <button
                  type="button"
                  className="refresh-btn"
                  disabled={submitting}
                  onClick={() => {
                    setIsEditing(false);
                    setErrorMsg(null);
                  }}
                >
                  Cancel
                </button>
              </div>
            </form>
          ) : !confirmingApprove ? (
            <>
              <button
                type="button"
                className="btn-approve"
                disabled={submitting}
                onClick={() => setConfirmingApprove(true)}
              >
                Approve
              </button>
              <button
                type="button"
                className="btn-edit"
                disabled={submitting}
                onClick={openEditMode}
              >
                Edit
              </button>
              <button
                type="button"
                className="btn-reject"
                disabled={submitting}
                onClick={() => submitDecision("reject")}
              >
                Reject
              </button>
            </>
          ) : (
            <div className="confirm-bar">
              <span>Confirm executing saved action #{action.id}?</span>
              <button
                type="button"
                className="btn-approve"
                disabled={submitting}
                onClick={() => submitDecision("approve")}
              >
                {submitting ? "Executing..." : "Confirm Approve"}
              </button>
              <button
                type="button"
                className="refresh-btn"
                disabled={submitting}
                onClick={() => setConfirmingApprove(false)}
              >
                Cancel
              </button>
            </div>
          )}
        </div>
      )}
    </article>
  );
}
