export const API_BASE_URL = "http://127.0.0.1:8000";

async function parseJsonOrThrow(response, fallbackMsg) {
  if (!response.ok) {
    let detail = `${fallbackMsg} (HTTP ${response.status})`;
    try {
      const errData = await response.json();
      if (typeof errData?.detail === "string") {
        detail = errData.detail;
      } else if (errData?.detail?.message) {
        detail = errData.detail.message;
      } else if (errData?.detail) {
        detail = JSON.stringify(errData.detail);
      }
    } catch {
      // Ignore JSON parse failure on non-JSON error body.
    }
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

export async function fetchHealth() {
  const response = await fetch(`${API_BASE_URL}/api/health`);
  return parseJsonOrThrow(response, "Health check failed");
}

export async function fetchChatHistory(conversationId = null, limit = 50, offset = 0) {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  if (conversationId !== null && conversationId !== undefined) {
    params.set("conversation_id", String(conversationId));
  }
  const response = await fetch(`${API_BASE_URL}/api/chat/history?${params.toString()}`);
  return parseJsonOrThrow(response, "Failed to load chat history");
}

export async function fetchApprovals(status = "all", limit = 50, offset = 0) {
  const params = new URLSearchParams({
    status,
    limit: String(limit),
    offset: String(offset),
  });
  const response = await fetch(`${API_BASE_URL}/api/approvals?${params.toString()}`);
  return parseJsonOrThrow(response, "Failed to load approvals");
}

export async function fetchApprovalDetail(actionId) {
  const response = await fetch(`${API_BASE_URL}/api/approvals/${actionId}`);
  return parseJsonOrThrow(response, "Failed to load approval details");
}

export async function actOnApproval(actionId, decision, modifiedArgs = null) {
  const payload = { decision };
  if (decision === "edit") {
    payload.modified_args = modifiedArgs;
  }
  const response = await fetch(`${API_BASE_URL}/api/approvals/${actionId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow(response, "Approval action failed");
}

export async function updateDraft(draftId, { subject, body }) {
  const payload = {};
  if (subject !== undefined && subject !== null) {
    payload.subject = subject;
  }
  if (body !== undefined && body !== null) {
    payload.body = body;
  }
  const response = await fetch(`${API_BASE_URL}/api/drafts/${draftId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow(response, "Failed to update email draft");
}

export async function fetchActivity(outcome = "all", limit = 50, offset = 0) {
  const params = new URLSearchParams({
    outcome,
    limit: String(limit),
    offset: String(offset),
  });
  const response = await fetch(`${API_BASE_URL}/api/activity?${params.toString()}`);
  return parseJsonOrThrow(response, "Failed to load activity history");
}
