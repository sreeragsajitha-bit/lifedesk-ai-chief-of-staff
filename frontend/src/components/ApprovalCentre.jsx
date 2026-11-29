import { useEffect, useState } from "react";
import { fetchApprovals } from "../api/client";
import ApprovalCard from "./ApprovalCard";
import SimulationBanner from "./SimulationBanner";

const STATUS_FILTERS = ["all", "pending", "approved", "rejected", "superseded"];

export default function ApprovalCentre({ refreshSignal = 0, onApprovalsChanged }) {
  const [statusFilter, setStatusFilter] = useState("all");
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  async function loadApprovals(targetFilter = statusFilter) {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchApprovals(targetFilter);
      setItems(data.items || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load approvals.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadApprovals(statusFilter);
  }, [statusFilter, refreshSignal]);

  async function handleResolved() {
    await loadApprovals(statusFilter);
    if (onApprovalsChanged) {
      await onApprovalsChanged();
    }
  }

  return (
    <section className="card panel-card" aria-label="Approval Centre">
      <div className="panel-header">
        <div>
          <h2>Approval Centre</h2>
          <p className="meta">
            Review exact snapshotted details before authorizing simulated sends, events, or bill payments.
          </p>
        </div>
        <button
          type="button"
          className="refresh-btn"
          onClick={() => loadApprovals(statusFilter)}
          disabled={loading}
        >
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      <SimulationBanner compact />

      <div className="filter-row" role="tablist" aria-label="Approval status filter">
        {STATUS_FILTERS.map((st) => (
          <button
            key={st}
            type="button"
            className={`filter-pill ${statusFilter === st ? "filter-pill-active" : ""}`}
            onClick={() => setStatusFilter(st)}
          >
            {st.charAt(0).toUpperCase() + st.slice(1)}
          </button>
        ))}
      </div>

      {error && (
        <div className="alert" role="alert">
          <strong>Error:</strong> {error}
        </div>
      )}

      {loading ? (
        <p className="empty-state">Loading approval queue...</p>
      ) : items.length === 0 ? (
        <p className="empty-state">No {statusFilter === "all" ? "" : statusFilter} approval actions found.</p>
      ) : (
        <div className="approval-list">
          {items.map((item) => (
            <ApprovalCard key={item.id} action={item} onResolved={handleResolved} />
          ))}
        </div>
      )}
    </section>
  );
}
