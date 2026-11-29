import { useCallback, useEffect, useMemo, useState } from "react";
import { fetchApprovals, fetchHealth } from "./api/client";
import ActivityHistory from "./components/ActivityHistory";
import ApprovalCentre from "./components/ApprovalCentre";
import Chat from "./components/Chat";

function StatusBadge({ ok, label }) {
  return (
    <span className={`badge ${ok ? "badge-ok" : "badge-warn"}`}>
      {label}
    </span>
  );
}

export default function App() {
  const [activeTab, setActiveTab] = useState("chat");
  const [health, setHealth] = useState(null);
  const [healthError, setHealthError] = useState(null);
  const [healthLoading, setHealthLoading] = useState(true);

  const [approvals, setApprovals] = useState([]);
  const [refreshSignal, setRefreshSignal] = useState(0);

  async function loadHealth() {
    setHealthLoading(true);
    setHealthError(null);
    try {
      const data = await fetchHealth();
      setHealth(data);
    } catch (err) {
      setHealthError(err instanceof Error ? err.message : "Unable to reach backend");
    } finally {
      setHealthLoading(false);
    }
  }

  const refreshApprovalsAndLogs = useCallback(async () => {
    try {
      const data = await fetchApprovals("all", 100, 0);
      setApprovals(data.items || []);
    } catch {
      // Errors surface in the dedicated Approval Centre / Activity panels.
    }
    setRefreshSignal((prev) => prev + 1);
  }, []);

  useEffect(() => {
    loadHealth();
    refreshApprovalsAndLogs();
  }, [refreshApprovalsAndLogs]);

  const approvalsById = useMemo(() => {
    const map = {};
    for (const item of approvals) {
      map[item.id] = item;
    }
    return map;
  }, [approvals]);

  const pendingCount = useMemo(
    () => approvals.filter((item) => item.status === "pending").length,
    [approvals]
  );

  return (
    <main className="page">
      <header className="header">
        <div>
          <p className="eyebrow">Homingo Hackathon · Edition 01 · Agents Track</p>
          <h1>LifeDesk</h1>
          <p className="subtitle">
            Local-only personal AI chief of staff
          </p>
        </div>

        <div className="health-strip">
          {healthError ? (
            <StatusBadge ok={false} label="Backend Offline" />
          ) : health ? (
            <>
              <StatusBadge ok={Boolean(health.db)} label={health.db ? "SQLite OK" : "SQLite Err"} />
              <StatusBadge
                ok={Boolean(health.ollama && health.details?.ollama?.model_available)}
                label={
                  health.ollama
                    ? `Ollama: ${health.details?.ollama?.model || "ready"}`
                    : "Ollama Offline"
                }
              />
            </>
          ) : (
            <StatusBadge ok={false} label="Checking..." />
          )}
          <button className="refresh-btn" onClick={loadHealth} disabled={healthLoading}>
            {healthLoading ? "Checking..." : "Refresh Health"}
          </button>
        </div>
      </header>

      {healthError && (
        <div className="alert">
          <strong>Backend unreachable:</strong> {healthError}. Make sure FastAPI is
          running on <code>127.0.0.1:8000</code>.
        </div>
      )}

      <nav className="nav-tabs" aria-label="LifeDesk views">
        <button
          type="button"
          className={`nav-tab ${activeTab === "chat" ? "nav-tab-active" : ""}`}
          onClick={() => setActiveTab("chat")}
        >
          Chat
        </button>
        <button
          type="button"
          className={`nav-tab ${activeTab === "approvals" ? "nav-tab-active" : ""}`}
          onClick={() => setActiveTab("approvals")}
        >
          Approval Centre
          {pendingCount > 0 && <span className="tab-count">{pendingCount}</span>}
        </button>
        <button
          type="button"
          className={`nav-tab ${activeTab === "activity" ? "nav-tab-active" : ""}`}
          onClick={() => setActiveTab("activity")}
        >
          Activity History
        </button>
      </nav>

      <div className={activeTab === "chat" ? "" : "hidden-panel"}>
        <Chat
          approvalsById={approvalsById}
          onApprovalsChanged={refreshApprovalsAndLogs}
        />
      </div>

      {activeTab === "approvals" && (
        <ApprovalCentre
          refreshSignal={refreshSignal}
          onApprovalsChanged={refreshApprovalsAndLogs}
        />
      )}

      {activeTab === "activity" && (
        <ActivityHistory refreshSignal={refreshSignal} />
      )}
    </main>
  );
}
