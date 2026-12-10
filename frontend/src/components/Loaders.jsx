import React from "react";

/**
 * Slim animated top progress bar shown during active background refreshes or initial data fetches.
 */
export function TopProgressBar({ active = false, label = "Loading…" }) {
  if (!active) return null;
  return (
    <div
      className="cv-top-progress"
      role="progressbar"
      aria-busy="true"
      aria-label={label}
    >
      <div className="cv-top-progress-bar" />
    </div>
  );
}

/**
 * Inline button/label mini spinner for disabled/in-flight buttons.
 */
export function InlineSpinner({ size = 14, className = "" }) {
  return (
    <span
      className={`cv-inline-spinner ${className}`.trim()}
      style={{ width: size, height: size }}
      aria-hidden="true"
    />
  );
}

/**
 * Base shimmering skeleton block respecting prefers-reduced-motion.
 */
export function SkeletonBlock({ width = "100%", height = 16, radius = 8, className = "", style = {} }) {
  return (
    <span
      className={`cv-skeleton ${className}`.trim()}
      aria-hidden="true"
      style={{ width, height, borderRadius: radius, ...style }}
    />
  );
}

/**
 * Contextual skeleton grid for metric summary cards.
 */
export function SkeletonMetricGrid({ count = 4, columns = 4 }) {
  return (
    <div
      className={columns === 8 ? "cv-metrics-grid-8" : "cv-metrics"}
      aria-hidden="true"
    >
      {Array.from({ length: count }).map((_, idx) => (
        <div className="cv-metric cv-skeleton-card" key={idx}>
          <SkeletonBlock width={36} height={36} radius={10} />
          <SkeletonBlock width="58%" height={12} style={{ marginTop: 12 }} />
          <SkeletonBlock width="42%" height={26} style={{ marginTop: 10 }} />
          <SkeletonBlock width="74%" height={10} style={{ marginTop: 10 }} />
        </div>
      ))}
    </div>
  );
}

/**
 * Contextual skeleton cards for doctor/hospital directory listings.
 */
export function SkeletonDirectoryGrid({ count = 4 }) {
  return (
    <div className="cv-doctor-grid" aria-hidden="true">
      {Array.from({ length: count }).map((_, idx) => (
        <div className="cv-doctor-card cv-skeleton-card" key={idx}>
          <SkeletonBlock width={46} height={46} radius={14} />
          <div style={{ display: "flex", justifyContent: "space-between", gap: 8, marginTop: 14 }}>
            <SkeletonBlock width="62%" height={16} />
            <SkeletonBlock width={64} height={22} radius={999} />
          </div>
          <SkeletonBlock width="48%" height={12} style={{ marginTop: 8 }} />
          <SkeletonBlock width="72%" height={11} style={{ marginTop: 8 }} />
          <div style={{ display: "flex", justifyContent: "space-between", marginTop: 16, paddingTop: 12, borderTop: "1px solid var(--cv-border-soft)" }}>
            <SkeletonBlock width="40%" height={12} />
            <SkeletonBlock width="22%" height={14} />
          </div>
          <div style={{ display: "flex", gap: 10, marginTop: 14 }}>
            <SkeletonBlock width="48%" height={40} radius={10} />
            <SkeletonBlock width="48%" height={40} radius={10} />
          </div>
        </div>
      ))}
    </div>
  );
}

/**
 * Contextual skeleton list for appointment rows or billing invoices.
 */
export function SkeletonRowList({ count = 3, variant = "appointment" }) {
  return (
    <div className={variant === "invoice" ? "invoice-list" : "cv-appointment-list"} aria-hidden="true">
      {Array.from({ length: count }).map((_, idx) => (
        <div
          key={idx}
          className={variant === "invoice" ? "invoice-row cv-skeleton-row" : "cv-appointment-row cv-skeleton-row"}
        >
          {variant !== "invoice" && <SkeletonBlock width={46} height={50} radius={11} />}
          <div style={{ display: "grid", gap: 8, minWidth: 0, flex: 1 }}>
            <SkeletonBlock width="54%" height={15} />
            <SkeletonBlock width="78%" height={12} />
            <SkeletonBlock width="38%" height={11} />
          </div>
          <SkeletonBlock width={76} height={26} radius={999} />
          <div style={{ display: "flex", gap: 8 }}>
            <SkeletonBlock width={90} height={36} radius={10} />
            <SkeletonBlock width={84} height={36} radius={10} />
          </div>
        </div>
      ))}
    </div>
  );
}

/**
 * Full-page contextual skeleton loader matching portal workspace cards.
 */
export function PageLoader({ label = "Loading…", metricCount = 4, rowCount = 3, layout = "dashboard" }) {
  return (
    <div className="cv-page-loader" role="status" aria-live="polite" aria-label={label}>
      <span className="cv-sr-only">{label}</span>
      <SkeletonMetricGrid count={metricCount} columns={metricCount === 8 ? 8 : 4} />
      {layout === "directory" ? (
        <div className="cv-card cv-skeleton-card">
          <SkeletonBlock width="28%" height={18} style={{ marginBottom: 16 }} />
          <SkeletonDirectoryGrid count={4} />
        </div>
      ) : layout === "records" ? (
        <div className="cv-card cv-skeleton-card">
          <div style={{ display: "flex", gap: 8, overflow: "hidden", marginBottom: 18 }}>
            {Array.from({ length: 5 }).map((_, i) => (
              <SkeletonBlock key={i} width={110} height={38} radius={999} />
            ))}
          </div>
          <SkeletonRowList count={rowCount} />
        </div>
      ) : (
        <div className="cv-card cv-skeleton-card">
          <SkeletonBlock width="32%" height={18} style={{ marginBottom: 14 }} />
          <SkeletonRowList count={rowCount} variant={layout === "billing" ? "invoice" : "appointment"} />
        </div>
      )}
    </div>
  );
}

/**
 * Reusable SkeletonLoader wrapper for inline sections or cards.
 */
export function SkeletonLoader({ lines = 3, label = "Loading…", compact = false }) {
  return (
    <div
      className={`cv-skeleton-panel ${compact ? "is-compact" : ""}`.trim()}
      role="status"
      aria-live="polite"
      aria-label={label}
    >
      <span className="cv-sr-only">{label}</span>
      {Array.from({ length: lines }).map((_, idx) => (
        <SkeletonBlock
          key={idx}
          width={idx === 0 ? "56%" : idx === lines - 1 ? "72%" : "94%"}
          height={idx === 0 ? 16 : 12}
        />
      ))}
    </div>
  );
}

/**
 * Interactive AI / Voice thinking indicator with animated pulsing waveform and stage text.
 */
export function ThinkingIndicator({ stage = "Thinking…", subtext = "", variant = "waveform" }) {
  return (
    <div className="cv-thinking-indicator" role="status" aria-live="polite">
      <div className={`cv-thinking-visual cv-thinking-${variant}`} aria-hidden="true">
        {variant === "dots" ? (
          <>
            <span className="cv-thinking-dot" />
            <span className="cv-thinking-dot" />
            <span className="cv-thinking-dot" />
          </>
        ) : (
          <>
            <span className="cv-wave-bar" />
            <span className="cv-wave-bar" />
            <span className="cv-wave-bar" />
            <span className="cv-wave-bar" />
            <span className="cv-wave-bar" />
          </>
        )}
      </div>
      <div className="cv-thinking-copy">
        <strong className="cv-thinking-stage">{stage}</strong>
        {subtext && <span className="cv-thinking-subtext">{subtext}</span>}
      </div>
    </div>
  );
}
