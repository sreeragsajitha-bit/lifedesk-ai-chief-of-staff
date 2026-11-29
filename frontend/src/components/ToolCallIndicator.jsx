export default function ToolCallIndicator({
  tool,
  args,
  result,
  requiresApproval = false,
  status = "done",
}) {
  const isRunning = status === "running";

  return (
    <div className="tool-card">
      <div className="tool-header">
        <div className="tool-title">
          <span className={`tool-dot ${isRunning ? "tool-dot-running" : "tool-dot-done"}`} />
          <code>{tool}</code>
          <span className="tool-status-label">
            {isRunning ? "Running..." : "Completed"}
          </span>
        </div>
        {requiresApproval && (
          <span className="badge badge-approval">Approval Required</span>
        )}
      </div>

      <details className="tool-details">
        <summary>Inspect tool arguments &amp; result</summary>
        <div className="tool-json-grid">
          <div>
            <div className="tool-json-label">Arguments</div>
            <pre className="tool-pre">{JSON.stringify(args ?? {}, null, 2)}</pre>
          </div>
          {result !== undefined && result !== null && (
            <div>
              <div className="tool-json-label">Result</div>
              <pre className="tool-pre">{JSON.stringify(result, null, 2)}</pre>
            </div>
          )}
        </div>
      </details>
    </div>
  );
}
