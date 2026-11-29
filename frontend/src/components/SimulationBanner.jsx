export default function SimulationBanner({ compact = false }) {
  return (
    <div className={`sim-banner ${compact ? "sim-banner-compact" : ""}`} role="note">
      <strong>SIMULATED ENVIRONMENT:</strong> Financial bill payments and email sends in
      LifeDesk are simulated locally. No real money is transferred and no real emails are sent.
    </div>
  );
}
