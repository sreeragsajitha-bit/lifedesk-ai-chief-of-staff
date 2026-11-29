import { useEffect, useRef, useState } from "react";
import { fetchChatHistory } from "../api/client";
import { useSSE } from "../hooks/useSSE";
import ApprovalCard from "./ApprovalCard";
import MessageBubble from "./MessageBubble";
import ToolCallIndicator from "./ToolCallIndicator";

function buildInlinePendingItem(key, actionId, tool, summary, snapshot) {
  return {
    key,
    kind: "pending_action",
    actionId,
    fallbackAction: {
      id: actionId,
      tool_name: tool,
      action_summary: summary,
      snapshot: snapshot || null,
      status: "pending",
      result: null,
      created_at: null,
      resolved_at: null,
    },
  };
}

function hydrateHistoryMessages(rows) {
  const items = [];
  for (const row of rows) {
    if (row.role === "user" || row.role === "assistant") {
      items.push({
        key: `msg-${row.message_id}`,
        kind: "message",
        role: row.role,
        content: row.content,
      });
    } else if (row.role === "tool_call") {
      const payload = row.tool_data_json || {};
      items.push({
        key: `tool-${row.message_id}`,
        kind: "tool",
        tool: payload.tool || row.content,
        args: payload.args || {},
        result: null,
        requiresApproval: false,
        status: "done",
      });
    } else if (row.role === "tool_result") {
      const payload = row.tool_data_json || {};
      const toolName = payload.tool || row.content;
      const resultObj = payload.result ?? null;
      const lastItem = items[items.length - 1];
      if (lastItem && lastItem.kind === "tool" && lastItem.tool === toolName && lastItem.result === null) {
        lastItem.result = resultObj;
        lastItem.requiresApproval = Boolean(payload.requires_approval);
      } else {
        items.push({
          key: `toolres-${row.message_id}`,
          kind: "tool",
          tool: toolName,
          args: {},
          result: resultObj,
          requiresApproval: Boolean(payload.requires_approval),
          status: "done",
        });
      }

      if (
        resultObj &&
        resultObj.status === "pending_approval" &&
        typeof resultObj.action_id === "number"
      ) {
        items.push(
          buildInlinePendingItem(
            `pending-hist-${row.message_id}-${resultObj.action_id}`,
            resultObj.action_id,
            toolName,
            resultObj.summary || "",
            resultObj.snapshot || null
          )
        );
      }
    }
  }
  return items;
}

export default function Chat({ approvalsById = {}, onApprovalsChanged }) {
  const [conversationId, setConversationId] = useState(null);
  const [items, setItems] = useState([]);
  const [input, setInput] = useState("");
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState(null);

  const { isStreaming, error: streamError, sendMessage, cancelStream, clearError } = useSSE();
  const bottomRef = useRef(null);
  const activeAssistantKeyRef = useRef(null);

  useEffect(() => {
    let cancelled = false;
    async function loadLatestHistory() {
      setHistoryLoading(true);
      setHistoryError(null);
      try {
        const data = await fetchChatHistory();
        if (cancelled) return;
        setConversationId(data.conversation_id ?? null);
        setItems(hydrateHistoryMessages(data.messages || []));
      } catch (err) {
        if (cancelled) return;
        setHistoryError(
          err instanceof Error ? err.message : "Failed to load conversation history."
        );
      } finally {
        if (!cancelled) setHistoryLoading(false);
      }
    }
    loadLatestHistory();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [items, isStreaming]);

  async function handleInlineApprovalResolved(res, toolName) {
    if (res && typeof res.new_action_id === "number") {
      setItems((prev) => {
        if (prev.some((it) => it.kind === "pending_action" && it.actionId === res.new_action_id)) {
          return prev;
        }
        return [
          ...prev,
          buildInlinePendingItem(
            `pending-edit-${res.new_action_id}`,
            res.new_action_id,
            toolName,
            `Revised action #${res.new_action_id} (pending fresh approval)`,
            res.snapshot || null
          ),
        ];
      });
    }
    if (onApprovalsChanged) {
      await onApprovalsChanged();
    }
  }

  function handleNewConversation() {
    cancelStream();
    clearError();
    setHistoryError(null);
    activeAssistantKeyRef.current = null;
    setConversationId(null);
    setItems([]);
  }

  async function handleSubmit(event) {
    event.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || isStreaming) return;

    clearError();
    setHistoryError(null);
    setInput("");

    const turnId = Date.now();
    const userKey = `user-${turnId}`;
    activeAssistantKeyRef.current = null;

    setItems((prev) => [
      ...prev,
      { key: userKey, kind: "message", role: "user", content: trimmed },
    ]);

    await sendMessage({
      message: trimmed,
      conversationId,
      onEvent: (eventName, data) => {
        if (eventName === "tool_call") {
          const toolKey = `tool-${turnId}-${Math.random().toString(36).slice(2, 7)}`;
          setItems((prev) => [
            ...prev,
            {
              key: toolKey,
              kind: "tool",
              tool: data.tool,
              args: data.args || {},
              result: null,
              requiresApproval: false,
              status: "running",
            },
          ]);
        } else if (eventName === "tool_result") {
          const fallbackKey = `toolres-${turnId}-${Math.random().toString(36).slice(2, 7)}`;
          setItems((prev) => {
            const next = [...prev];
            for (let i = next.length - 1; i >= 0; i -= 1) {
              if (
                next[i].kind === "tool" &&
                next[i].tool === data.tool &&
                next[i].status === "running"
              ) {
                next[i] = {
                  ...next[i],
                  result: data.result ?? null,
                  requiresApproval: Boolean(data.requires_approval),
                  status: "done",
                };
                return next;
              }
            }
            next.push({
              key: fallbackKey,
              kind: "tool",
              tool: data.tool,
              args: {},
              result: data.result ?? null,
              requiresApproval: Boolean(data.requires_approval),
              status: "done",
            });
            return next;
          });
        } else if (eventName === "pending_action") {
          const pendingKey = `pending-${turnId}-${data.action_id}`;
          setItems((prev) => [
            ...prev,
            buildInlinePendingItem(
              pendingKey,
              data.action_id,
              data.tool,
              data.summary,
              data.snapshot
            ),
          ]);
          if (onApprovalsChanged) {
            onApprovalsChanged();
          }
        } else if (eventName === "token") {
          const chunk = data.content || "";
          const assistantKey = activeAssistantKeyRef.current || `assistant-${turnId}`;
          activeAssistantKeyRef.current = assistantKey;

          setItems((prev) => {
            const idx = prev.findIndex((it) => it.key === assistantKey);
            if (idx === -1) {
              return [
                ...prev,
                {
                  key: assistantKey,
                  kind: "message",
                  role: "assistant",
                  content: chunk,
                  streaming: true,
                },
              ];
            }
            return prev.map((it, i) =>
              i === idx ? { ...it, content: it.content + chunk, streaming: true } : it
            );
          });
        } else if (eventName === "done") {
          const finishedKey = activeAssistantKeyRef.current;
          activeAssistantKeyRef.current = null;
          if (data?.conversation_id) {
            setConversationId(data.conversation_id);
          }
          if (finishedKey) {
            setItems((prev) =>
              prev.map((it) => (it.key === finishedKey ? { ...it, streaming: false } : it))
            );
          }
        } else if (eventName === "error") {
          const erroredKey = activeAssistantKeyRef.current;
          activeAssistantKeyRef.current = null;
          if (erroredKey) {
            setItems((prev) =>
              prev.map((it) => (it.key === erroredKey ? { ...it, streaming: false } : it))
            );
          }
        }
      },
    });
  }

  function handleKeyDown(event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      handleSubmit(event);
    }
  }

  const combinedError = streamError || historyError;

  return (
    <section className="card chat-card" aria-label="LifeDesk Chat">
      <div className="chat-toolbar">
        <div>
          <h2>Chief of Staff Chat</h2>
          <p className="meta">
            {conversationId ? `Conversation #${conversationId}` : "New conversation"}
          </p>
        </div>
        <button
          type="button"
          className="refresh-btn"
          onClick={handleNewConversation}
        >
          New Conversation
        </button>
      </div>

      {combinedError && (
        <div className="alert chat-alert" role="alert">
          <div>
            <strong>Error:</strong> {combinedError}
          </div>
          <button
            type="button"
            className="alert-dismiss"
            onClick={() => {
              clearError();
              setHistoryError(null);
            }}
          >
            Dismiss
          </button>
        </div>
      )}

      <div className="chat-history" aria-live="polite">
        {historyLoading ? (
          <p className="empty-state">Loading conversation history...</p>
        ) : items.length === 0 ? (
          <div className="empty-state">
            <p>Ask LifeDesk to check unread emails, list events, review bills, draft a reply, or prepare an action.</p>
            <p className="meta">
              Read tools and reply drafts execute locally; sending emails, creating events, and simulated bill payments require explicit approval.
            </p>
          </div>
        ) : (
          items.map((item) => {
            if (item.kind === "tool") {
              return (
                <ToolCallIndicator
                  key={item.key}
                  tool={item.tool}
                  args={item.args}
                  result={item.result}
                  requiresApproval={item.requiresApproval}
                  status={item.status}
                />
              );
            }
            if (item.kind === "pending_action") {
              const liveAction = approvalsById[item.actionId] || item.fallbackAction;
              return (
                <ApprovalCard
                  key={item.key}
                  action={liveAction}
                  compact
                  onResolved={(res) => handleInlineApprovalResolved(res, liveAction.tool_name)}
                />
              );
            }
            return (
              <MessageBubble
                key={item.key}
                role={item.role}
                content={item.content}
                streaming={Boolean(item.streaming)}
              />
            );
          })
        )}

        {isStreaming && !activeAssistantKeyRef.current && (
          <div className="thinking-row">LifeDesk is thinking...</div>
        )}
        <div ref={bottomRef} />
      </div>

      <form className="chat-form" onSubmit={handleSubmit}>
        <textarea
          className="chat-input"
          rows={2}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="Message LifeDesk... (Enter to send, Shift+Enter for new line)"
          disabled={isStreaming}
          maxLength={4000}
        />
        <div className="chat-actions">
          {isStreaming ? (
            <button type="button" className="stop-btn" onClick={cancelStream}>
              Stop
            </button>
          ) : (
            <button type="submit" className="send-btn" disabled={!input.trim()}>
              Send
            </button>
          )}
        </div>
      </form>
    </section>
  );
}
