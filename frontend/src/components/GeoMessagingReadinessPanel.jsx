import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { useToast } from "./ToastProvider";

// Non-secret readiness scorecard for Country Registry, Geolocation, TRAI DLT, HTTPS Email, Outbox/DLQ, and DPDP 2025 logs.
export default function GeoMessagingReadinessPanel({ token, isPlatformAdmin = false, language = "en" }) {
  const hi = language === "hi";
  const toast = useToast();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busySweep, setBusySweep] = useState(false);

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    try {
      const res = await apiRequest("/admin/readiness/geo-messaging", token);
      setData(res);
    } catch {
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => { load(); }, [load]);

  async function handleRunSweep() {
    setBusySweep(true);
    try {
      const res = await apiRequest("/admin/maintenance/run-sweeps", token, { method: "POST" });
      toast(
        `Sweep done — Escalated: ${res?.sla?.escalated ?? 0}, Refunds: ${res?.sla?.refund_initiated ?? 0}, Outbox processed: ${res?.outbox?.processed ?? 0}`,
        "success",
        { language },
      );
      await load();
    } catch (err) {
      toast(err?.message || "Sweep failed.", "error", { language });
    } finally {
      setBusySweep(false);
    }
  }

  async function handleRetry(outboxId) {
    try {
      await apiRequest(`/admin/outbox/${outboxId}/retry`, token, { method: "POST" });
      toast(hi ? "आउटबॉक्स पुनः प्रयास किया गया।" : "Outbox message retried.", "success", { language });
      await load();
    } catch (err) {
      toast(err?.message || "Retry failed.", "error", { language });
    }
  }

  if (loading) {
    return <div style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>{hi ? "डायग्नोस्टिक्स लोड हो रहे हैं…" : "Loading Geo / DLT / Outbox readiness…"}</div>;
  }
  if (!data) return null;

  const badge = (ok, yesLabel = "Configured", noLabel = "Not Set") => (
    <span style={{
      padding: "0.12rem 0.5rem",
      borderRadius: "999px",
      fontSize: "0.72rem",
      fontWeight: 600,
      background: ok ? "rgba(15,118,110,0.12)" : "rgba(217,119,6,0.14)",
      color: ok ? "var(--cv-accent, #0f766e)" : "#b45309",
    }}>
      {ok ? yesLabel : noLabel}
    </span>
  );

  return (
    <section className="cv-card cv-admin-section">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap", marginBottom: "0.75rem" }}>
        <h2 style={{ margin: 0 }}>
          {hi ? "ग्लोबल जियो, TRAI DLT, आउटबॉक्स और DPDP 2025 रेडीनेस" : "Global Geo, TRAI DLT, Outbox & DPDP 2025 Readiness"}
        </h2>
        {isPlatformAdmin && (
          <button type="button" className="cv-btn cv-btn-secondary" disabled={busySweep} onClick={handleRunSweep}>
            {busySweep ? "Running…" : (hi ? "SLA व आउटबॉक्स स्वीप चलाएं" : "Run SLA & Outbox Sweep")}
          </button>
        )}
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "0.75rem", fontSize: "0.84rem" }}>
        <div style={{ padding: "0.75rem", borderRadius: "10px", border: "1px solid var(--cv-border)" }}>
          <strong>Country Registry & Centroids</strong>
          <div>Active: {(data.country_registry?.enabled_countries || []).join(", ")}</div>
          <div>Centroids loaded: {data.geolocation?.total_centroids ?? 0}</div>
          <div>Geocoded hospitals: {data.geolocation?.geocoded_hospitals ?? 0}/{data.geolocation?.total_hospitals_in_scope ?? 0}</div>
          <div style={{ fontSize: "0.72rem", color: "var(--cv-text-muted)", marginTop: "0.25rem" }}>
            {data.geolocation?.attribution}
          </div>
        </div>

        <div style={{ padding: "0.75rem", borderRadius: "10px", border: "1px solid var(--cv-border)" }}>
          <strong>HTTPS Email Delivery</strong>
          <div>Provider: {data.email_delivery?.provider} {badge(data.email_delivery?.configured)}</div>
          <div>Port 443 Render-safe: {badge(data.email_delivery?.https_port_443_safe, "Yes", "Check")}</div>
          {data.email_delivery?.render_smtp_block_warning && (
            <div style={{ fontSize: "0.74rem", color: "#b91c1c", marginTop: "0.25rem" }}>
              Warning: SMTP ports 25/465/587 are blocked on Render free tier. Switch EMAIL_PROVIDER to resend/brevo/zeptomail.
            </div>
          )}
        </div>

        <div style={{ padding: "0.75rem", borderRadius: "10px", border: "1px solid var(--cv-border)" }}>
          <strong>India TRAI DLT & SMS</strong>
          <div>Provider: {data.sms_dlt?.provider}</div>
          <div>DLT Entity ID: {badge(data.sms_dlt?.entity_id_set)}</div>
          <div>DLT Sender ID: {badge(data.sms_dlt?.sender_id_set)}</div>
          <div>MSG91 / Fast2SMS: {badge(data.sms_dlt?.msg91_authkey_set || data.sms_dlt?.fast2sms_key_set)}</div>
        </div>

        <div style={{ padding: "0.75rem", borderRadius: "10px", border: "1px solid var(--cv-border)" }}>
          <strong>DPDP 2025 & SLA Ledger</strong>
          <div>Immutable access logs: {data.dpdp_2025?.clinical_access_logs_count ?? 0}</div>
          <div>Min retention (IN): {data.dpdp_2025?.minimum_retention_days_in} days</div>
          <div>Outbox pending: {data.outbox?.counts_by_status?.pending ?? 0} · Sent: {data.outbox?.counts_by_status?.sent ?? 0}</div>
        </div>
      </div>

      {data.outbox?.dlq_items?.length > 0 && (
        <div style={{ marginTop: "0.85rem" }}>
          <h3 style={{ fontSize: "0.9rem", marginBottom: "0.4rem" }}>Outbox Retry / Dead-Letter Queue</h3>
          <div style={{ display: "grid", gap: "0.4rem", fontSize: "0.8rem" }}>
            {data.outbox.dlq_items.map((item) => (
              <div key={item.id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", padding: "0.45rem 0.65rem", borderRadius: "8px", border: "1px solid var(--cv-border)" }}>
                <span>#{item.id} · {item.channel} · {item.event_type} · {item.recipient_masked} · {item.status} ({item.last_error_code || "—"})</span>
                {isPlatformAdmin && (
                  <button type="button" className="cv-btn cv-btn-secondary" style={{ fontSize: "0.75rem", padding: "0.25rem 0.55rem" }} onClick={() => handleRetry(item.id)}>
                    Retry
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
