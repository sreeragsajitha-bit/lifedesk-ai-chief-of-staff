import { useEffect, useState } from "react";
import { fetchActivity } from "../api/client";
import SimulationBanner from "./SimulationBanner";

const OUTCOME_FILTERS = ["all", "success", "pending", "rejected", "failure"];

const OUTCOME_BADGE_MAP = {
  success: "badge-ok",
  pending: "badge-approval",
  rejected: "badge-danger",
  failure: "badge-danger",
};

function formatTime(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export default function ActivityHistory({ refreshSignal = 0 }) {
  const [outcomeFilter, setOutcomeFilter] = useState("all");
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  async function loadActivity(targetOutcome = outcomeFilter) {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchActivity(targetOutcome);
      setItems(data.items || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load activity history.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadActivity(outcomeFilter);
  }, [outcomeFilter, refreshSignal]);

  return (
    <section className="card panel-card" aria-label="Activity History">
      <div className="panel-header">
        <div>
          <h2>Activity History</h2>
          <p className="meta">
            Chronological, PII-redacted audit trail of LifeDesk actions and approval decisions.
          </p>
        </div>
        <button
          type="button"
          className="refresh-btn"
          onClick={() => loadActivity(outcomeFilter)}
          disabled={loading}
        >
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      <SimulationBanner compact />

      <div className="filter-row" role="tablist" aria-label="Activity outcome filter">
        {OUTCOME_FILTERS.map((outcome) => (
          <button
            key={outcome}
            type="button"
            className={`filter-pill ${outcomeFilter === outcome ? "filter-pill-active" : ""}`}
            onClick={() => setOutcomeFilter(outcome)}
          >
            {outcome.charAt(0).toUpperCase() + outcome.slice(1)}
          </button>
        ))}
      </div>

      {error && (
        <div className="alert" role="alert">
          <strong>Error:</strong> {error}
        </div>
      )}

      {loading ? (
        <p className="empty-state">Loading activity history...</p>
      ) : items.length === 0 ? (
        <p className="empty-state">No activity records match this filter.</p>
      ) : (
        <ul className="activity-list">
          {items.map((item) => {
            const isSim = item.tool_name === "pay_bill" || item.tool_name === "send_email";
            return (
              <li key={item.id} className="activity-row">
                <div className="activity-main">
                  <div className="activity-badges">
                    <span className={`badge ${OUTCOME_BADGE_MAP[item.outcome] || "badge-muted"}`}>
                      {item.outcome.toUpperCase()}
                    </span>
                    <code className="activity-type">{item.action_type}</code>
                    {item.tool_name && <code>{item.tool_name}</code>}
                    {isSim && <span className="badge badge-sim">Simulated</span>}
                  </div>
                  <p className="activity-summary">{item.summary_redacted}</p>
                </div>
                <div className="activity-time">{formatTime(item.created_at)}</div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
