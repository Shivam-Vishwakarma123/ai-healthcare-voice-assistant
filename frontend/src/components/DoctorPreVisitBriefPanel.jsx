import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import ModalPortal from "./ModalPortal";
import { useToast } from "./ToastProvider";

function formatSlaCountdown(deadlineIso) {
  if (!deadlineIso) return null;
  const diffMin = Math.round((new Date(deadlineIso).getTime() - Date.now()) / 60000);
  if (diffMin <= 0) return { label: "SLA overdue", urgent: true };
  return { label: `${diffMin}m left`, urgent: diffMin <= 15 };
}

// Doctor Acceptance Queue + DPDP Rules 2025 Cross-Hospital Longitudinal Pre-Visit Brief.
export default function DoctorPreVisitBriefPanel({
  token,
  patientUserId,
  language = "en",
  onAppointmentsChanged,
}) {
  const hi = language === "hi";
  const toast = useToast();

  const [pendingAppts, setPendingAppts] = useState([]);
  const [rejectTarget, setRejectTarget] = useState(null);
  const [rejectReason, setRejectReason] = useState("");
  const [actionBusyId, setActionBusyId] = useState(null);

  const [brief, setBrief] = useState(null);
  const [briefLoading, setBriefLoading] = useState(false);
  const [briefTab, setBriefTab] = useState("summary");

  const loadPendingQueue = useCallback(async () => {
    if (!token) return;
    try {
      const rows = await apiRequest("/providers/appointments", token);
      if (Array.isArray(rows)) {
        const pending = rows.filter(
          (a) =>
            (a.acceptance_status === "pending_acceptance" || a.acceptance_status === "sla_escalated") &&
            a.status !== "cancelled" &&
            a.status !== "completed",
        );
        setPendingAppts(pending);
      }
    } catch {
      // Non-fatal
    }
  }, [token]);

  const loadBrief = useCallback(async (pid) => {
    if (!token || !pid) {
      setBrief(null);
      return;
    }
    setBriefLoading(true);
    try {
      const data = await apiRequest(`/records/patients/${pid}/doctor-brief`, token);
      setBrief(data);
    } catch {
      setBrief(null);
    } finally {
      setBriefLoading(false);
    }
  }, [token]);

  useEffect(() => { loadPendingQueue(); }, [loadPendingQueue]);
  useEffect(() => { loadBrief(patientUserId); }, [patientUserId, loadBrief]);

  async function handleAccept(apptId) {
    setActionBusyId(apptId);
    try {
      const res = await apiRequest(`/providers/appointments/${apptId}/accept`, token, { method: "POST" });
      const ns = res?.notification_summary;
      const summaryText = ns
        ? `In-App: ${ns.in_app || "ok"}, Email: ${ns.email || "—"}, SMS: ${ns.sms || "—"}`
        : "Patient notified.";
      toast(
        hi ? `अपॉइंटमेंट स्वीकार किया गया (${summaryText})` : `Accepted & notified patient (${summaryText})`,
        "success",
        { language },
      );
      await loadPendingQueue();
      onAppointmentsChanged?.();
    } catch (err) {
      toast(err?.message || "Could not accept appointment.", "error", { language });
    } finally {
      setActionBusyId(null);
    }
  }

  async function confirmReject() {
    if (!rejectTarget || rejectReason.trim().length < 3) return;
    setActionBusyId(rejectTarget.id);
    try {
      await apiRequest(`/providers/appointments/${rejectTarget.id}/reject`, token, {
        method: "POST",
        body: JSON.stringify({ reason: rejectReason.trim() }),
      });
      toast(
        hi ? "बुकिंग अस्वीकार की गई — रिफंड सुरक्षा व डेस्क अनुरोध शुरू।" : "Booking declined — slot released & refund protection initiated.",
        "warning",
        { language },
      );
      setRejectTarget(null);
      setRejectReason("");
      await loadPendingQueue();
      onAppointmentsChanged?.();
    } catch (err) {
      toast(err?.message || "Could not decline appointment.", "error", { language });
    } finally {
      setActionBusyId(null);
    }
  }

  const drugAlerts = brief?.safety_alerts?.drug_safety;
  const vitalsAlerts = brief?.safety_alerts?.vitals_safety;
  const aiSummary = brief?.ai_pre_visit_brief;

  return (
    <div style={{ display: "grid", gap: "1rem", marginBottom: "1.25rem" }}>
      {/* Paid-Booking Acceptance Queue */}
      {pendingAppts.length > 0 && (
        <section className="cv-card" style={{ borderColor: "var(--cv-accent, #0f766e)" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap", marginBottom: "0.75rem" }}>
            <h3 style={{ margin: 0 }}>
              {hi ? `भुगतान स्वीकृति कतार (${pendingAppts.length})` : `Paid-Booking Acceptance Queue (${pendingAppts.length})`}
            </h3>
            <span style={{ fontSize: "0.75rem", color: "var(--cv-text-muted)" }}>
              {hi ? "स्वीकृति पर ईमेल + SMS + इन-ऐप सूचना" : "Sends Zero-PHI In-App + Email + SMS on decision"}
            </span>
          </div>
          <div style={{ display: "grid", gap: "0.65rem" }}>
            {pendingAppts.map((appt) => {
              const countdown = formatSlaCountdown(appt.acceptance_sla_deadline_at);
              return (
                <div
                  key={appt.id}
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: "0.75rem",
                    padding: "0.75rem",
                    borderRadius: "10px",
                    border: "1px solid var(--cv-border)",
                    background: "var(--cv-surface-soft)",
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600 }}>
                      CV-{appt.id} · {appt.consultation_type?.replace("_", " ")} · {appt.fee_formatted || `₹${(appt.fee_minor / 100).toFixed(0)}`}
                    </div>
                    <div style={{ fontSize: "0.82rem", color: "var(--cv-text-muted)" }}>
                      {new Date(appt.scheduled_for).toLocaleString(hi ? "hi-IN" : "en-IN")} · {appt.hospital_name || "Clinic"}
                    </div>
                    {countdown && (
                      <span
                        style={{
                          display: "inline-block",
                          marginTop: "0.3rem",
                          padding: "0.15rem 0.5rem",
                          borderRadius: "999px",
                          fontSize: "0.72rem",
                          fontWeight: 600,
                          background: countdown.urgent ? "rgba(220,38,38,0.12)" : "rgba(15,118,110,0.12)",
                          color: countdown.urgent ? "#b91c1c" : "var(--cv-accent, #0f766e)",
                        }}
                      >
                        {appt.acceptance_status === "sla_escalated" ? "Escalated" : countdown.label}
                      </span>
                    )}
                  </div>
                  <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                    <button
                      type="button"
                      className="cv-btn cv-btn-primary"
                      disabled={actionBusyId === appt.id}
                      onClick={() => handleAccept(appt.id)}
                    >
                      {hi ? "स्वीकार करें व सूचित करें" : "Accept & Notify Patient"}
                    </button>
                    <button
                      type="button"
                      className="cv-btn cv-btn-secondary"
                      disabled={actionBusyId === appt.id}
                      onClick={() => { setRejectTarget(appt); setRejectReason(""); }}
                    >
                      {hi ? "अस्वीकार (रिफंड)" : "Decline (Refund)"}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* Cross-Hospital DPDP 2025 Pre-Visit Brief */}
      {patientUserId && (
        <section className="cv-card">
          <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem", alignItems: "center", marginBottom: "0.75rem" }}>
            <div>
              <h3 style={{ margin: 0 }}>
                {hi ? "30-सेकंड प्री-विज़िट क्लिनिकल संक्षिप्त विवरण" : "30-Second Longitudinal Pre-Visit Brief"}
              </h3>
              <p style={{ margin: "0.2rem 0 0", fontSize: "0.78rem", color: "var(--cv-text-muted)" }}>
                {hi
                  ? "गैर-निदान सहायता · DPDP नियम 2025 सहमति-आधारित · न्यूनतम 1-वर्ष ऑडिट लॉग"
                  : "Non-diagnostic intake assistance · DPDP Rules 2025 consent-gated · >=1-year immutable access log"}
              </p>
            </div>
            {brief?.access_log_id && (
              <span style={{ fontSize: "0.72rem", padding: "0.2rem 0.55rem", borderRadius: "999px", border: "1px solid var(--cv-border)" }}>
                Access Logged #{brief.access_log_id}
              </span>
            )}
          </div>

          {briefLoading && <div style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>{hi ? "लोड हो रहा है…" : "Loading longitudinal brief…"}</div>}

          {!briefLoading && brief && (
            <>
              <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap", marginBottom: "0.85rem" }}>
                {[
                  { id: "summary", en: "Brief & Red Flags", hi: "सारांश व अलर्ट" },
                  { id: "visits", en: `Past Visits (${brief.past_visits?.length || 0})`, hi: `पिछली विज़िट (${brief.past_visits?.length || 0})` },
                  { id: "meds", en: `Finalized Meds & DDI (${brief.finalized_medications?.length || 0})`, hi: `हस्ताक्षरित दवाएं (${brief.finalized_medications?.length || 0})` },
                  { id: "vitals", en: `Wearables & Labs`, hi: `वाइटल्स व लैब` },
                  { id: "chat", en: `AI Chat (${brief.ai_conversations?.length || 0})`, hi: `AI चैट (${brief.ai_conversations?.length || 0})` },
                ].map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    className={briefTab === tab.id ? "cv-btn cv-btn-primary" : "cv-btn cv-btn-secondary"}
                    style={{ padding: "0.35rem 0.7rem", fontSize: "0.8rem" }}
                    onClick={() => setBriefTab(tab.id)}
                  >
                    {hi ? tab.hi : tab.en}
                  </button>
                ))}
              </div>

              {briefTab === "summary" && (
                <div style={{ display: "grid", gap: "0.65rem", fontSize: "0.86rem" }}>
                  <div>
                    <strong>{hi ? "मुख्य शिकायतें:" : "Chief Concerns:"}</strong>
                    <ul style={{ margin: "0.25rem 0 0 1.2rem" }}>
                      {(aiSummary?.chief_concerns || []).map((c, idx) => <li key={idx}>{c}</li>)}
                    </ul>
                  </div>
                  {(aiSummary?.safety_red_flags?.length > 0 || (drugAlerts?.total_alerts || 0) > 0 || (vitalsAlerts?.critical_count || 0) > 0) && (
                    <div style={{ padding: "0.65rem", borderRadius: "8px", border: "1px solid #dc2626", background: "rgba(220,38,38,0.06)" }}>
                      <strong>{hi ? "सुरक्षा अलर्ट (एलर्जी / DDI / वाइटल्स):" : "Safety Alerts (Allergy / DDI / NEWS2-AHA):"}</strong>
                      <ul style={{ margin: "0.25rem 0 0 1.2rem" }}>
                        {(aiSummary?.safety_red_flags || []).map((f, idx) => <li key={idx}>{f}</li>)}
                      </ul>
                    </div>
                  )}
                  <div>
                    <strong>{hi ? "सत्यापन हेतु सुझावित प्रश्न:" : "Suggested Verification Questions:"}</strong>
                    <ul style={{ margin: "0.25rem 0 0 1.2rem" }}>
                      {(aiSummary?.suggested_verification_questions || []).map((q, idx) => <li key={idx}>{q}</li>)}
                    </ul>
                  </div>
                </div>
              )}

              {briefTab === "visits" && (
                brief.cross_hospital_shared ? (
                  <div style={{ display: "grid", gap: "0.45rem", fontSize: "0.84rem" }}>
                    {brief.past_visits?.length === 0 && <span>No prior visits found.</span>}
                    {(brief.past_visits || []).map((v) => (
                      <div key={v.appointment_id} style={{ padding: "0.55rem", borderRadius: "8px", border: "1px solid var(--cv-border)" }}>
                        <strong>{v.hospital_name}</strong> ({v.city || "—"} {v.postal_code || ""}) · {v.doctor_name} ({v.specialty}) — {v.scheduled_for_local} · <em>{v.status}</em>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>{brief.cross_hospital_notice}</div>
                )
              )}

              {briefTab === "meds" && (
                brief.cross_hospital_shared ? (
                  <div style={{ display: "grid", gap: "0.55rem", fontSize: "0.84rem" }}>
                    <div style={{ fontSize: "0.75rem", color: "var(--cv-text-muted)" }}>
                      {hi ? "केवल डॉक्टर द्वारा हस्ताक्षरित (finalized) दवाएं — ड्राफ्ट कभी नहीं दिखाए जाते।" : "Strictly FINALIZED prescriptions only — unsigned drafts are NEVER shown across hospitals."}
                    </div>
                    {(drugAlerts?.ddi_alerts || []).map((a, idx) => (
                      <div key={idx} style={{ padding: "0.5rem", borderRadius: "8px", border: "1px solid #d97706", background: "rgba(217,119,6,0.08)" }}>
                        <strong>DDI ({a.severity}):</strong> {a.title} — {a.message}
                      </div>
                    ))}
                    {(drugAlerts?.allergy_alerts || []).map((a, idx) => (
                      <div key={idx} style={{ padding: "0.5rem", borderRadius: "8px", border: "1px solid #dc2626", background: "rgba(220,38,38,0.08)" }}>
                        <strong>Allergy:</strong> {a.message}
                      </div>
                    ))}
                    {(brief.finalized_medications || []).map((m, idx) => (
                      <div key={idx} style={{ padding: "0.5rem", borderRadius: "8px", border: "1px solid var(--cv-border)" }}>
                        <strong>{m.medication_name}</strong> {m.strength || ""} · {m.frequency} · {m.duration} — {m.hospital_name} ({m.doctor_name})
                      </div>
                    ))}
                  </div>
                ) : (
                  <div style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>{brief.cross_hospital_notice}</div>
                )
              )}

              {briefTab === "vitals" && (
                <div style={{ display: "grid", gap: "0.55rem", fontSize: "0.84rem" }}>
                  {(vitalsAlerts?.alerts || []).map((a, idx) => (
                    <div key={idx} style={{ padding: "0.5rem", borderRadius: "8px", border: "1px solid #dc2626", background: "rgba(220,38,38,0.06)" }}>
                      <strong>{a.severity.toUpperCase()}:</strong> {a.triggers.join("; ")}
                    </div>
                  ))}
                  <div style={{ fontSize: "0.75rem", color: "var(--cv-text-muted)" }}>{vitalsAlerts?.scope_note}</div>
                  {brief.lab_documents?.length > 0 && (
                    <div>
                      <strong>{hi ? "लैब दस्तावेज़:" : "Uploaded Lab Documents:"}</strong>
                      <ul style={{ margin: "0.25rem 0 0 1.2rem" }}>
                        {brief.lab_documents.map((d) => <li key={d.id}>{d.title} ({d.document_type})</li>)}
                      </ul>
                    </div>
                  )}
                </div>
              )}

              {briefTab === "chat" && (
                brief.chat_shared ? (
                  <div style={{ display: "grid", gap: "0.65rem", maxHeight: "320px", overflowY: "auto" }}>
                    {brief.ai_conversations?.length === 0 && <span style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>No stored AI conversations.</span>}
                    {(brief.ai_conversations || []).map((conv) => (
                      <div key={conv.id} style={{ padding: "0.65rem", borderRadius: "8px", border: "1px solid var(--cv-border)" }}>
                        <div style={{ fontWeight: 600, marginBottom: "0.35rem" }}>{conv.title} ({conv.urgency_level})</div>
                        {(conv.messages || []).map((m) => (
                          <div key={m.id} style={{ fontSize: "0.8rem", marginBottom: "0.3rem" }}>
                            <strong>{m.role === "user" ? (hi ? "रोगी" : "Patient") : "CareVoice AI"}:</strong> {m.content}
                          </div>
                        ))}
                      </div>
                    ))}
                  </div>
                ) : (
                  <div style={{ padding: "0.8rem", borderRadius: "8px", border: "1px solid var(--cv-border)", fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
                    {brief.chat_notice}
                  </div>
                )
              )}
            </>
          )}
        </section>
      )}

      {/* Decline Modal (ModalPortal centered) */}
      {rejectTarget && (
        <ModalPortal>
          <div className="cv-dialog-backdrop" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) setRejectTarget(null); }}>
            <section className="cv-dialog" role="dialog" aria-modal="true" aria-label={hi ? "अपॉइंटमेंट अस्वीकार करें" : "Decline Appointment"}>
              <div className="cv-dialog-header">
                <h3 style={{ margin: 0 }}>{hi ? "अपॉइंटमेंट अस्वीकार करें" : "Decline Appointment & Refund Patient"}</h3>
                <button className="cv-dialog-close" type="button" aria-label="Close" onClick={() => setRejectTarget(null)}>×</button>
              </div>
              <div className="cv-dialog-body">
                <p style={{ fontSize: "0.84rem", color: "var(--cv-text-muted)", marginTop: 0 }}>
                  {hi
                    ? "कारण दर्ज करें (कोई बीमारी/निदान न लिखें — यह केवल संचालन रिकॉर्ड के लिए है)।"
                    : "Enter a brief non-PHI operational reason. Slot lock will be released and guarded refund protection initiated."}
                </p>
                <textarea
                  value={rejectReason}
                  onChange={(e) => setRejectReason(e.target.value)}
                  rows={3}
                  placeholder="e.g. Emergency ward duty conflict — please rebook"
                  style={{ width: "100%", padding: "0.55rem", borderRadius: "8px", border: "1px solid var(--cv-border-control)", background: "var(--cv-surface)", color: "var(--cv-text-primary)" }}
                />
              </div>
              <div className="cv-dialog-footer">
                <button type="button" className="cv-button cv-button-secondary" onClick={() => setRejectTarget(null)}>
                  {hi ? "रद्द करें" : "Cancel"}
                </button>
                <button
                  type="button"
                  className="cv-button cv-button-primary"
                  disabled={rejectReason.trim().length < 3 || actionBusyId === rejectTarget.id}
                  onClick={confirmReject}
                >
                  {hi ? "अस्वीकार करें व रिफंड शुरू करें" : "Decline & Initiate Refund"}
                </button>
              </div>
            </section>
          </div>
        </ModalPortal>
      )}
    </div>
  );
}
