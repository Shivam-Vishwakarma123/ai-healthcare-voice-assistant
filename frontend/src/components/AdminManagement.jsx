import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { useAutoRefresh } from "../hooks/useAutoRefresh";
import AdminUserRow, { requiresPlatformAdminDemotionConfirmation } from "./AdminUserRow";
import Modal from "./Modal";
import NotificationContactForm from "./NotificationContactForm";
import { useToast } from "./ToastProvider";
import { InlineSpinner, PageLoader, SkeletonLoader, TopProgressBar } from "./Loaders";
import { RefreshIcon } from "./NavIcons";

const ClinicPilotHub = lazy(() => import("./ClinicPilotHub"));

function downloadExportFile(content, filename, mimeType) {
  const blob = new Blob([content], { type: mimeType });
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);
}

function toCsv(rows, columns) {
  const escape = (val) => {
    const s = val == null ? "" : String(val);
    return `"${s.replace(/"/g, '""')}"`;
  };
  return [columns.map(escape).join(","), ...rows.map((r) => columns.map((c) => escape(r[c])).join(","))].join("\n");
}

// Formats aggregate metric counts applying DPDP low-cell-count suppression (<5) to protect privacy.
function countLabel(metric) {
  if (!metric) return "0";
  return metric.suppressed ? "<5 (suppressed)" : String(metric.count);
}

// Visual card wrapper for distinct administrative oversight panels.
function AdminSection({ title, children }) {
  return <section className="cv-card cv-admin-section"><h2>{title}</h2>{children}</section>;
}

// Recursively paginates administrative user list endpoint to retrieve complete user directory.
async function fetchAllAdminUsers(token) {
  const firstPage = await apiRequest("/admin/users?limit=100&offset=0", token);
  const pageOffsets = [];
  for (let offset = firstPage.items.length; offset < firstPage.total; offset += firstPage.limit) {
    pageOffsets.push(offset);
  }
  const remainingPages = await Promise.all(
    pageOffsets.map((offset) =>
      apiRequest(`/admin/users?limit=${firstPage.limit}&offset=${offset}`, token),
    ),
  );
  return [firstPage, ...remainingPages].flatMap((page) => page.items);
}

// Multi-tenant administrative portal managing facility oversight, user provisioning, and audit logs.
export default function AdminManagement({
  token,
  onUserUpdated,
  onSessionInvalidated,
  language = "en",
}) {
  const toast = useToast();
  const [data, setData] = useState(null);
  const [currentUser, setCurrentUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [roleDrafts, setRoleDrafts] = useState({});
  const [userSearch, setUserSearch] = useState("");
  const [userRoleFilter, setUserRoleFilter] = useState("all");
  const [pendingToggleAccount, setPendingToggleAccount] = useState(null);
  const [maintainerStatus, setMaintainerStatus] = useState(null);
  const [maintainerLoading, setMaintainerLoading] = useState(false);
  const [auditFilters, setAuditFilters] = useState({ search: "", action: "", since: "", until: "", offset: 0 });
  const [notifFilters, setNotifFilters] = useState({ search: "", event_type: "", status: "", since: "", until: "", offset: 0 });
  const [accountForm, setAccountForm] = useState({
    full_name: "",
    email: "",
    role: "hospital_admin",
    hospital_id: "",
    doctor_id: "",
    password: "",
    password_confirmation: "",
  });
  const hi = language === "hi";
  const platformAdmin = currentUser?.role === "platform_admin";
  const scopedHospitalId = currentUser?.hospital_id ?? data?.hospitals?.[0]?.id ?? "";

  const loadMaintainerStatus = useCallback(async () => {
    if (!platformAdmin || !token) return;
    setMaintainerLoading(true);
    try {
      const res = await apiRequest("/admin/maintainer-status", token);
      setMaintainerStatus(res);
    } catch {
      setMaintainerStatus(null);
    } finally {
      setMaintainerLoading(false);
    }
  }, [platformAdmin, token]);

  useEffect(() => {
    if (platformAdmin && token) loadMaintainerStatus();
  }, [platformAdmin, token, loadMaintainerStatus]);

  useEffect(() => {
    if (error) { toast(error, "error"); setError(""); }
  }, [error, toast]);
  useEffect(() => {
    if (notice) { toast(notice, "success"); setNotice(""); }
  }, [notice, toast]);

  // Loads tenant overview, managed accounts, appointments, payments, audit trails, and facility rosters.
  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const auditParams = new URLSearchParams({ limit: "25", offset: String(auditFilters.offset || 0) });
      if (auditFilters.action.trim()) auditParams.set("action", auditFilters.action.trim());
      if (auditFilters.since) auditParams.set("since", new Date(`${auditFilters.since}T00:00:00+05:30`).toISOString());
      if (auditFilters.until) auditParams.set("until", new Date(`${auditFilters.until}T23:59:59+05:30`).toISOString());

      const notifParams = new URLSearchParams({ limit: "25", offset: String(notifFilters.offset || 0) });
      if (notifFilters.event_type.trim()) notifParams.set("event_type", notifFilters.event_type.trim());
      if (notifFilters.status) notifParams.set("status", notifFilters.status);
      if (notifFilters.since) notifParams.set("since", new Date(`${notifFilters.since}T00:00:00+05:30`).toISOString());
      if (notifFilters.until) notifParams.set("until", new Date(`${notifFilters.until}T23:59:59+05:30`).toISOString());

      const [authenticatedUser, overview, users, appointments, payments, refunds, audit, notifications, hospitals, doctors] = await Promise.all([
        apiRequest("/auth/me", token),
        apiRequest("/admin/overview", token),
        fetchAllAdminUsers(token),
        apiRequest("/admin/appointments?limit=50", token),
        apiRequest("/admin/payments?limit=50", token),
        apiRequest("/billing/refunds", token).catch(() => []),
        apiRequest(`/admin/audit-logs?${auditParams.toString()}`, token),
        apiRequest(`/admin/notifications?${notifParams.toString()}`, token),
        apiRequest("/admin/hospitals", token),
        apiRequest("/admin/doctors", token),
      ]);
      setCurrentUser(authenticatedUser);
      setData({
        overview,
        users,
        appointments: appointments.items,
        payments: payments.items,
        refunds: Array.isArray(refunds) ? refunds : [],
        audit: audit.items,
        auditTotal: audit.total ?? audit.items.length,
        notifications: notifications.items,
        notificationsTotal: notifications.total ?? notifications.items.length,
        hospitals,
        doctors,
      });
      setRoleDrafts({});
      setAccountForm((current) => ({
        ...current,
        role: authenticatedUser.role === "platform_admin" ? "hospital_admin" : "doctor",
        hospital_id: authenticatedUser.hospital_id ? String(authenticatedUser.hospital_id) : current.hospital_id,
      }));
    } catch (reason) {
      setError(reason?.message || (hi ? "प्रशासन की जानकारी लोड नहीं हो सकी।" : "Administration data could not be loaded."));
    } finally {
      setLoading(false);
    }
  }, [token, hi, auditFilters.action, auditFilters.since, auditFilters.until, auditFilters.offset, notifFilters.event_type, notifFilters.status, notifFilters.since, notifFilters.until, notifFilters.offset]);

  useEffect(() => { load(); }, [load]);
  const { lastUpdated, refreshing, triggerRefresh } = useAutoRefresh(load, 30000, Boolean(token));

  function updateUser(account) {
    setPendingToggleAccount(account);
  }

  async function confirmUpdateUser(account) {
    const isCurrentAccount = account.id === currentUser?.id;
    setPendingToggleAccount(null);
    setBusyId(`user-${account.id}`);
    setError("");
    setNotice("");
    try {
      await apiRequest(`/admin/users/${account.id}`, token, {
        method: "PATCH",
        body: JSON.stringify({ is_active: !account.is_active }),
      });
      setNotice(hi ? "खाता अपडेट हुआ।" : "Account updated. Existing sessions were revoked where applicable.");
      if (isCurrentAccount && account.is_active && onSessionInvalidated) {
        onSessionInvalidated();
        return;
      }
      await load();
    } catch (reason) {
      setError(reason?.message || (hi ? "खाता अपडेट नहीं हो सका।" : "Account could not be updated."));
    } finally {
      setBusyId(null);
    }
  }

  // Updates user security role and hospital association with last platform administrator safeguards.
  async function saveRole(account, draft) {
    const selfDemotion = requiresPlatformAdminDemotionConfirmation(
      account,
      currentUser,
      draft.role,
    );
    if (
      selfDemotion &&
      !window.confirm(
        "Changing your own role will immediately remove Platform Admin permissions and sign you out. Continue?",
      )
    ) {
      return;
    }

    setBusyId(`user-${account.id}`);
    setError("");
    setNotice("");
    const body = { role: draft.role };
    if (["hospital_admin", "hospital_staff", "doctor"].includes(draft.role)) {
      body.hospital_id = Number(draft.hospital_id);
    }
    if (draft.role === "doctor") body.doctor_id = Number(draft.doctor_id);
    try {
      const updated = await apiRequest(`/admin/users/${account.id}`, token, {
        method: "PATCH",
        body: JSON.stringify(body),
      });
      setNotice(
        hi
          ? `भूमिका ${updated.role.replaceAll("_", " ")} में अपडेट हुई।`
          : `Role updated to ${updated.role.replaceAll("_", " ")}.`,
      );
      if (selfDemotion && onSessionInvalidated) {
        window.alert("Your role changed. You will be signed out; sign in again with your new role.");
        onSessionInvalidated();
        return;
      }
      await load();
    } catch (reason) {
      setError(reason?.message || (hi ? "भूमिका अपडेट नहीं हो सकी।" : "Role could not be updated."));
    } finally {
      setBusyId(null);
    }
  }

  // Administratively updates or confirms appointment status across managed health facilities.
  async function updateAppointment(appointment, action) {
    setBusyId(`appointment-${appointment.id}`);
    setError("");
    setNotice("");
    try {
      const path = `/providers/appointments/${appointment.id}/${action}`;
      await apiRequest(path, token, { method: action === "confirm" ? "POST" : "PATCH", ...(action === "cancel" ? { body: JSON.stringify({}) } : {}) });
      setNotice(hi ? "अपॉइंटमेंट अपडेट हुआ।" : "Appointment updated.");
      await load();
    } catch (reason) {
      setError(reason?.message || (hi ? "अपॉइंटमेंट अपडेट नहीं हो सका।" : "Appointment could not be updated."));
    } finally {
      setBusyId(null);
    }
  }

  // Provisions a managed clinician or hospital staff account scoped to administrator's authorized facility.
  async function createAccount(event) {
    event.preventDefault();
    setBusyId("create-account");
    setError("");
    setNotice("");
    if (accountForm.password !== accountForm.password_confirmation) {
      setError(hi ? "पासवर्ड मेल नहीं खाते।" : "Passwords do not match.");
      setBusyId(null);
      return;
    }
    try {
      const account = await apiRequest("/admin/accounts", token, {
        method: "POST",
        body: JSON.stringify({
          full_name: accountForm.full_name,
          email: accountForm.email,
          role: accountForm.role,
          hospital_id: Number(accountForm.hospital_id),
          ...(accountForm.role === "doctor" ? { doctor_id: Number(accountForm.doctor_id) } : {}),
          password: accountForm.password,
          password_confirmation: accountForm.password_confirmation,
        }),
      });
      setNotice(hi
        ? `खाता #${account.id} बनाया गया (${account.role.replaceAll("_", " ")}, अस्पताल #${account.hospital_id})।`
        : `Account #${account.id} created: ${account.role.replaceAll("_", " ")} for hospital #${account.hospital_id}.`);
      setAccountForm((current) => ({
        ...current,
        full_name: "",
        email: "",
        role: platformAdmin ? "hospital_admin" : "doctor",
        doctor_id: "",
        password: "",
        password_confirmation: "",
      }));
      await load();
    } catch (reason) {
      setError(reason?.message || (hi ? "खाता नहीं बनाया जा सका।" : "Account could not be created."));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="cv-admin-management">
      <TopProgressBar active={loading || refreshing || busyId !== null} label={hi ? "प्रशासन डेटा लोड हो रहा है…" : "Loading administration…"} />
      <div className="cv-admin-heading">
        <div><span className="eyebrow">{hi ? "प्रशासन" : "ADMINISTRATION"}</span><h2>{hi ? "प्रशासन कार्यक्षेत्र" : "Administration workspace"}</h2>
          <p>{hi ? "डेटा सीधे डेटाबेस से है। कोई डेमो रिकॉर्ड शामिल नहीं है।" : "Live database data only. Demo records are not included."}</p>
        </div>
        <div className="cv-utility-toolbar">
          <span className="cv-sync-meta">
            {hi ? "अंतिम अपडेट" : "Last updated"} {new Intl.DateTimeFormat(hi ? "hi-IN" : "en-IN", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" }).format(lastUpdated)} IST
          </span>
          <button type="button" className="cv-refresh-btn" onClick={() => triggerRefresh()} disabled={loading || refreshing}>
            <RefreshIcon spinning={loading || refreshing} />
            <span>{hi ? "रीफ़्रेश" : "Refresh"}</span>
          </button>
        </div>
      </div>
      {loading && <div className="cv-loading" role="status" style={{ display: "block", minHeight: "auto" }}><PageLoader label={hi ? "प्रशासन डेटा लोड हो रहा है…" : "Loading administration data…"} metricCount={4} rowCount={4} /></div>}
      {data && (
        <>
          <NotificationContactForm token={token} user={currentUser} onUpdated={onUserUpdated} language={language} />
          <div className="cv-metrics">
            {Object.entries(data.overview.users_by_role).map(([role, metric]) => <article className="cv-metric" key={role}><span className="cv-metric-label">{role.replaceAll("_", " ")}</span><strong>{countLabel(metric)}</strong><small>{hi ? "सक्रिय खाते; छोटे समूह छिपाए गए" : "Active accounts; small counts suppressed"}</small></article>)}
            {Object.entries(data.overview.appointments_by_status).map(([state, metric]) => <article className="cv-metric" key={`appointment-${state}`}><span className="cv-metric-label">{hi ? "अपॉइंटमेंट" : "Appointments"} · {state}</span><strong>{countLabel(metric)}</strong><small>{hi ? "एकत्रित स्थिति" : "Aggregated status"}</small></article>)}
          </div>
          <p className="cv-subtle">{hi ? "स्रोत: डेटाबेस · डेमो रिकॉर्ड: नहीं · 5 से कम समूह गणनाएँ गोपनीयता के लिए छिपाई गई हैं।" : "Source: database · Demo records: none · Counts below five are suppressed for privacy."}</p>

          <AdminSection title={hi ? "खाता और भूमिका प्रबंधन" : "User roles and account access"}>
            <div className="cv-admin-explorer-controls">
              <input
                type="text"
                className="cv-input"
                style={{ maxWidth: "300px" }}
                placeholder={hi ? "नाम या ईमेल से खोजें…" : "Search accounts by name or email…"}
                value={userSearch}
                onChange={(e) => setUserSearch(e.target.value)}
              />
              <div className="cv-filter-bar" role="tablist" aria-label={hi ? "भूमिका फ़िल्टर" : "Role filters"}>
                {["all", "doctor", "hospital_staff", ...(platformAdmin ? ["hospital_admin", "patient", "platform_admin"] : [])].map((role) => (
                  <button
                    key={role}
                    type="button"
                    role="tab"
                    aria-selected={userRoleFilter === role}
                    className={`cv-filter-chip ${userRoleFilter === role ? "active" : ""}`}
                    onClick={() => setUserRoleFilter(role)}
                  >
                    {role === "all" ? (hi ? "सभी" : "All") : role.replaceAll("_", " ")}
                  </button>
                ))}
              </div>
            </div>
            {(() => {
              const filteredUsers = data.users.filter((account) => {
                if (userRoleFilter !== "all" && account.role !== userRoleFilter) return false;
                if (!userSearch.trim()) return true;
                const q = userSearch.toLowerCase();
                return (account.full_name || "").toLowerCase().includes(q) || (account.email || "").toLowerCase().includes(q);
              });
              return filteredUsers.length ? <div className="cv-admin-table-wrap"><table className="cv-admin-table"><thead><tr><th>Account</th><th>Role</th><th>Hospital</th><th>Status</th><th>Action</th></tr></thead><tbody>
                {filteredUsers.map((account) => <AdminUserRow
                  key={account.id}
                  account={account}
                  currentUser={currentUser}
                  busy={busyId === `user-${account.id}`}
                  draft={roleDrafts[account.id]}
                  hospitals={data.hospitals}
                  doctors={data.doctors}
                  onDraftChange={(id, patch) => setRoleDrafts((drafts) => ({
                    ...drafts,
                    [id]: {
                      ...(drafts[id] || {
                        role: account.role,
                        hospital_id: account.hospital_id || "",
                        doctor_id: account.doctor_id || "",
                      }),
                      ...patch,
                    },
                  }))}
                  onSaveRole={saveRole}
                  onToggle={updateUser}
                />)}
              </tbody></table></div> : <p className="cv-subtle">No matching staff accounts.</p>;
            })()}
          </AdminSection>

          <AdminSection title={hi ? "खाता बनाएँ (भूमिका आधारित)" : (platformAdmin ? "Provision Hospital Admin, Staff, or Doctor Account" : "Provision Doctor or Hospital Staff Account")}>
            <form className="cv-form" onSubmit={createAccount}>
              <div className="cv-form-row">
                <label>{hi ? "पूरा नाम" : "Full name"}<input required minLength={2} maxLength={120} autoComplete="name" value={accountForm.full_name} onChange={(event) => setAccountForm({ ...accountForm, full_name: event.target.value })} /></label>
                <label>{hi ? "ईमेल" : "Email"}<input required type="email" maxLength={254} autoComplete="email" value={accountForm.email} onChange={(event) => setAccountForm({ ...accountForm, email: event.target.value })} /></label>
              </div>
              <div className="cv-form-row">
                <label>{hi ? "खाता भूमिका" : "Account role"}
                  <select
                    value={accountForm.role}
                    onChange={(event) => setAccountForm({ ...accountForm, role: event.target.value, doctor_id: event.target.value === "doctor" ? accountForm.doctor_id : "" })}
                  >
                    {platformAdmin && <option value="hospital_admin">{hi ? "अस्पताल एडमिन (Hospital Admin)" : "Hospital Administrator"}</option>}
                    <option value="hospital_staff">{hi ? "अस्पताल स्टाफ (Front Desk Staff)" : "Hospital Staff (Front Desk)"}</option>
                    <option value="doctor">{hi ? "डॉक्टर (Clinician)" : "Doctor (Clinician)"}</option>
                  </select>
                </label>
                {platformAdmin ? (
                  <label>{hi ? "अस्पताल" : "Hospital"}<select required value={accountForm.hospital_id} onChange={(event) => setAccountForm({ ...accountForm, hospital_id: event.target.value, doctor_id: "" })}><option value="">Select hospital</option>{data.hospitals.map((hospital) => <option key={hospital.id} value={hospital.id}>#{hospital.id} · {hospital.name} ({hospital.verification_status})</option>)}</select></label>
                ) : (
                  <label>{hi ? "असाइन अस्पताल" : "Assigned hospital"}<input readOnly value={scopedHospitalId ? `Hospital #${scopedHospitalId}${data?.hospitals?.[0]?.name ? ` — ${data.hospitals[0].name}` : ""}` : "—"} /></label>
                )}
              </div>
              {platformAdmin && <p className="cv-subtle">{hi ? "प्लेटफ़ॉर्म एडमिन किसी भी अस्पताल के लिए एडमिन, स्टाफ या डॉक्टर खाता बना सकता है।" : "Platform administrators may provision Hospital Admin, Hospital Staff, or Doctor accounts for any hospital."}</p>}
              {!platformAdmin && <p className="cv-subtle">{hi ? `खाता आपके अस्पताल (#${scopedHospitalId}) तक ही सीमित रहेगा।` : `Hospital administrators may provision Doctor or Hospital Staff accounts scoped strictly to Hospital #${scopedHospitalId}.`}</p>}
              {accountForm.role === "doctor" && <label>{hi ? "चिकित्सक प्रोफ़ाइल" : "Clinician profile"}<select required value={accountForm.doctor_id} onChange={(event) => setAccountForm({ ...accountForm, doctor_id: event.target.value })}><option value="">Select clinician</option>{data.doctors.filter((doctor) => Number(doctor.hospital_id) === Number(accountForm.hospital_id) && doctor.is_active).map((doctor) => <option key={doctor.id} value={doctor.id}>#{doctor.id} · {doctor.full_name} — {doctor.specialty}</option>)}</select></label>}
              <div className="cv-form-row">
                <label>{hi ? "पासवर्ड (12+ अक्षर)" : "Password (12+ characters)"}<input required type="password" minLength={12} maxLength={128} autoComplete="new-password" value={accountForm.password} onChange={(event) => setAccountForm({ ...accountForm, password: event.target.value })} /></label>
                <label>{hi ? "पासवर्ड की पुष्टि" : "Confirm password"}<input required type="password" minLength={12} maxLength={128} autoComplete="new-password" value={accountForm.password_confirmation} onChange={(event) => setAccountForm({ ...accountForm, password_confirmation: event.target.value })} /></label>
              </div>
              <p className="cv-subtle">{hi ? "पासवर्ड में बड़े/छोटे अक्षर, अंक और विशेष चिह्न शामिल हों।" : "Use uppercase and lowercase letters, a number, and a special character. Share the temporary password securely."}</p>
              <button className="cv-button cv-button-primary" type="submit" disabled={busyId === "create-account" || !data.hospitals.length}>{busyId === "create-account" && <InlineSpinner />}{busyId === "create-account" ? (hi ? "खाता बनाया जा रहा है…" : "Creating account…") : (hi ? "खाता बनाएँ" : "Create account")}</button>
            </form>
          </AdminSection>

          <AdminSection title={hi ? "अपॉइंटमेंट" : "Appointment operations"}>
            {data.appointments.length ? <div className="cv-admin-table-wrap"><table className="cv-admin-table"><thead><tr><th>Appointment</th><th>Clinician</th><th>Time</th><th>Status</th><th>Action</th></tr></thead><tbody>
              {data.appointments.map((appointment) => <tr key={appointment.id}>
                <td>#{appointment.id}</td><td>{appointment.doctor_name}</td><td>{new Intl.DateTimeFormat(hi ? "hi-IN" : "en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" }).format(new Date(appointment.scheduled_for))} IST</td><td>{appointment.status}</td>
                <td>
                  <div className="cv-admin-row-actions">
                    {appointment.status === "scheduled" && <button className="cv-button cv-button-quiet" disabled={busyId === `appointment-${appointment.id}`} onClick={() => updateAppointment(appointment, "confirm")}>Confirm</button>}
                    {["scheduled", "confirmed"].includes(appointment.status) && <button className="cv-button cv-button-quiet" disabled={busyId === `appointment-${appointment.id}`} onClick={() => updateAppointment(appointment, "cancel")}>Cancel</button>}
                  </div>
                </td>
              </tr>)}
            </tbody></table></div> : <p className="cv-subtle">No appointments in this scope.</p>}
          </AdminSection>

          <AdminSection title={hi ? "भुगतान एवं रिफंड सारांश" : "Payments & Refund Review Summary"}>
            {(() => {
              const paidPayments = data.payments.filter((p) => p.payment_status === "paid");
              const paidTotal = paidPayments.reduce((sum, p) => sum + (p.amount_minor || 0), 0);
              const pendingOrFailed = data.payments.filter((p) => p.payment_status !== "paid").length;
              return (
                <div className="cv-admin-summary-strip">
                  <div><span>{hi ? "प्राप्त भुगतान" : "Captured Payments"}</span><strong>{paidPayments.length} ({new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(paidTotal / 100)})</strong></div>
                  <div><span>{hi ? "अन्य / लंबित" : "Pending / Failed"}</span><strong>{pendingOrFailed}</strong></div>
                  <div><span>{hi ? "रिफंड अनुरोध" : "Refund Reviews"}</span><strong>{data.refunds?.length || 0}</strong></div>
                </div>
              );
            })()}
            {data.payments.length ? <div className="cv-admin-table-wrap"><table className="cv-admin-table"><thead><tr><th>Invoice</th><th>Amount</th><th>Invoice status</th><th>Payment status</th><th>Issue</th></tr></thead><tbody>
              {data.payments.map((payment) => <tr key={payment.id}><td>{payment.invoice_number}</td><td>{new Intl.NumberFormat("en-IN", { style: "currency", currency: payment.currency }).format(payment.amount_minor / 100)}</td><td>{payment.invoice_status}</td><td>{payment.payment_status}</td><td>{payment.failure_code || "—"}</td></tr>)}
            </tbody></table></div> : <p className="cv-subtle">No payment records in this scope.</p>}
            {data.refunds?.length > 0 && (
              <div className="cv-notification-list" style={{ marginTop: "0.75rem" }}>
                {data.refunds.map((rf) => (
                  <div key={rf.id} className="cv-review-row">
                    <span><strong>Refund #{rf.id}</strong> ({rf.provider_refund_id || "pending"}) · {new Intl.NumberFormat("en-IN", { style: "currency", currency: rf.currency || "INR" }).format((rf.amount_minor || 0) / 100)} · Status: <b>{rf.status}</b></span>
                  </div>
                ))}
              </div>
            )}
          </AdminSection>

          <AdminSection title={hi ? "ऑडिट लॉग एक्सप्लोरर" : "Audit log explorer (privacy-limited)"}>
            {(() => {
              const filteredAudit = data.audit.filter((entry) => {
                if (!auditFilters.search.trim()) return true;
                const q = auditFilters.search.toLowerCase();
                return (
                  (entry.action || "").toLowerCase().includes(q) ||
                  (entry.resource_type || "").toLowerCase().includes(q) ||
                  String(entry.actor_user_id || "").includes(q)
                );
              });
              return (
                <>
                  <div className="cv-admin-explorer-controls">
                    <input type="text" className="cv-input" style={{ maxWidth: "220px" }} placeholder={hi ? "खोजें…" : "Search visible rows…"} value={auditFilters.search} onChange={(e) => setAuditFilters({ ...auditFilters, search: e.target.value })} />
                    <input type="text" className="cv-input" style={{ maxWidth: "200px" }} placeholder={hi ? "Action (उदा. auth.login)" : "Exact action filter…"} value={auditFilters.action} onChange={(e) => setAuditFilters({ ...auditFilters, action: e.target.value, offset: 0 })} />
                    <input type="date" className="cv-input" style={{ maxWidth: "155px" }} aria-label={hi ? "शुरुआती तारीख" : "Audit since date"} value={auditFilters.since} onChange={(e) => setAuditFilters({ ...auditFilters, since: e.target.value, offset: 0 })} />
                    <input type="date" className="cv-input" style={{ maxWidth: "155px" }} aria-label={hi ? "अंतिम तारीख" : "Audit until date"} value={auditFilters.until} onChange={(e) => setAuditFilters({ ...auditFilters, until: e.target.value, offset: 0 })} />
                    <button type="button" className="cv-button cv-button-quiet" onClick={() => downloadExportFile(toCsv(filteredAudit, ["id", "created_at", "action", "actor_user_id", "resource_type", "resource_id"]), "carevoice-audit-logs.csv", "text/csv;charset=utf-8")}>{hi ? "CSV निर्यात" : "Export CSV"}</button>
                    <button type="button" className="cv-button cv-button-quiet" onClick={() => downloadExportFile(JSON.stringify(filteredAudit, null, 2), "carevoice-audit-logs.json", "application/json")}>{hi ? "JSON निर्यात" : "Export JSON"}</button>
                  </div>
                  {filteredAudit.length ? <div className="cv-admin-table-wrap"><table className="cv-admin-table"><thead><tr><th>Time</th><th>Action</th><th>Actor ID</th><th>Resource</th></tr></thead><tbody>
                    {filteredAudit.map((entry) => <tr key={entry.id}><td>{new Date(entry.created_at).toLocaleString()}</td><td>{entry.action}</td><td>{entry.actor_user_id ?? "—"}</td><td>{entry.resource_type || "—"} {entry.resource_id || ""}</td></tr>)}
                  </tbody></table></div> : <p className="cv-subtle">No audit records match current filters.</p>}
                  <div className="cv-directory-pagination">
                    <button type="button" className="cv-button cv-button-quiet" disabled={auditFilters.offset === 0} onClick={() => setAuditFilters((f) => ({ ...f, offset: Math.max(0, f.offset - 25) }))}>{hi ? "पिछला" : "Previous"}</button>
                    <span>{hi ? "पृष्ठ" : "Page"} {Math.floor(auditFilters.offset / 25) + 1} · {data.auditTotal} {hi ? "रिकॉर्ड" : "total"}</span>
                    <button type="button" className="cv-button cv-button-quiet" disabled={auditFilters.offset + 25 >= data.auditTotal} onClick={() => setAuditFilters((f) => ({ ...f, offset: f.offset + 25 }))}>{hi ? "अगला" : "Next"}</button>
                  </div>
                </>
              );
            })()}
          </AdminSection>

          <AdminSection title={hi ? "सूचना वितरण एक्सप्लोरर" : "Notification delivery explorer"}>
            {(() => {
              const filteredNotifs = data.notifications.filter((item) => {
                if (!notifFilters.search.trim()) return true;
                const q = notifFilters.search.toLowerCase();
                return (item.event_type || "").toLowerCase().includes(q) || (item.channel || "").toLowerCase().includes(q) || (item.status || "").toLowerCase().includes(q);
              });
              return (
                <>
                  <div className="cv-admin-explorer-controls">
                    <input type="text" className="cv-input" style={{ maxWidth: "200px" }} placeholder={hi ? "खोजें…" : "Search visible rows…"} value={notifFilters.search} onChange={(e) => setNotifFilters({ ...notifFilters, search: e.target.value })} />
                    <input type="text" className="cv-input" style={{ maxWidth: "200px" }} placeholder={hi ? "Event type" : "Exact event_type…"} value={notifFilters.event_type} onChange={(e) => setNotifFilters({ ...notifFilters, event_type: e.target.value, offset: 0 })} />
                    <select className="cv-select" style={{ maxWidth: "150px" }} value={notifFilters.status} onChange={(e) => setNotifFilters({ ...notifFilters, status: e.target.value, offset: 0 })}>
                      <option value="">{hi ? "सभी स्थितियाँ" : "All statuses"}</option>
                      <option value="delivered">delivered</option>
                      <option value="sent">sent</option>
                      <option value="failed">failed</option>
                    </select>
                    <input type="date" className="cv-input" style={{ maxWidth: "155px" }} aria-label={hi ? "सूचना शुरुआती तारीख" : "Notifications since date"} value={notifFilters.since} onChange={(e) => setNotifFilters({ ...notifFilters, since: e.target.value, offset: 0 })} />
                    <input type="date" className="cv-input" style={{ maxWidth: "155px" }} aria-label={hi ? "सूचना अंतिम तारीख" : "Notifications until date"} value={notifFilters.until} onChange={(e) => setNotifFilters({ ...notifFilters, until: e.target.value, offset: 0 })} />
                    <button type="button" className="cv-button cv-button-quiet" onClick={() => downloadExportFile(toCsv(filteredNotifs, ["id", "created_at", "event_type", "channel", "status", "failure_code", "user_id"]), "carevoice-notifications.csv", "text/csv;charset=utf-8")}>{hi ? "CSV निर्यात" : "Export CSV"}</button>
                    <button type="button" className="cv-button cv-button-quiet" onClick={() => downloadExportFile(JSON.stringify(filteredNotifs, null, 2), "carevoice-notifications.json", "application/json")}>{hi ? "JSON निर्यात" : "Export JSON"}</button>
                  </div>
                  {filteredNotifs.length ? <div className="cv-admin-table-wrap"><table className="cv-admin-table"><thead><tr><th>Time</th><th>Event</th><th>Channel</th><th>Outcome</th></tr></thead><tbody>
                    {filteredNotifs.map((item) => <tr key={item.id}><td>{new Date(item.created_at).toLocaleString()}</td><td>{item.event_type}</td><td>{item.channel}</td><td>{item.status}{item.failure_code ? ` · ${item.failure_code}` : ""}</td></tr>)}
                  </tbody></table></div> : <p className="cv-subtle">No notification delivery attempts match current filters.</p>}
                  <div className="cv-directory-pagination">
                    <button type="button" className="cv-button cv-button-quiet" disabled={notifFilters.offset === 0} onClick={() => setNotifFilters((f) => ({ ...f, offset: Math.max(0, f.offset - 25) }))}>{hi ? "पिछला" : "Previous"}</button>
                    <span>{hi ? "पृष्ठ" : "Page"} {Math.floor(notifFilters.offset / 25) + 1} · {data.notificationsTotal} {hi ? "रिकॉर्ड" : "total"}</span>
                    <button type="button" className="cv-button cv-button-quiet" disabled={notifFilters.offset + 25 >= data.notificationsTotal} onClick={() => setNotifFilters((f) => ({ ...f, offset: f.offset + 25 }))}>{hi ? "अगला" : "Next"}</button>
                  </div>
                </>
              );
            })()}
          </AdminSection>

          <Suspense fallback={<SkeletonLoader lines={4} label={hi ? "पायलट हब लोड हो रहा है…" : "Loading clinic pilot hub…"} />}>
            <ClinicPilotHub
              token={token}
              user={currentUser}
              hospitals={data.hospitals || []}
              language={language}
            />
          </Suspense>

          {platformAdmin && (
            <section className="cv-card cv-ai-card" style={{ marginTop: "18px" }} aria-label={hi ? "स्वायत्त मेंटेनर एजेंट स्थिति" : "Autonomous Agent Status"}>
              <div className="cv-ai-card-head">
                <div>
                  <span className="eyebrow">{hi ? "केवल प्लेटफ़ॉर्म एडमिन · रीड-ओनली" : "PLATFORM ADMIN ONLY · READ-ONLY"}</span>
                  <h2>{hi ? "स्वायत्त मेंटेनर एजेंट स्थिति" : "Autonomous Agent Status"}</h2>
                </div>
                <button type="button" className="cv-button cv-button-quiet" onClick={loadMaintainerStatus} disabled={maintainerLoading}>
                  {maintainerLoading && <InlineSpinner />} ↻ {hi ? "ताज़ा करें" : "Refresh"}
                </button>
              </div>
              {!maintainerStatus?.available ? (
                <p className="cv-subtle">
                  {hi
                    ? "अभी कोई एजेंट रिपोर्ट उपलब्ध नहीं है। CLI से `orchestrator.py --mode plan` चलाएँ।"
                    : "No maintainer report loaded yet. Run `python3 agents/carevoice_maintainer/orchestrator.py --mode plan`."}
                </p>
              ) : (
                <div style={{ display: "grid", gap: "10px" }}>
                  <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" }}>
                    <span className={`cv-ai-badge ${maintainerStatus.paused ? "danger" : ""}`}>
                      {maintainerStatus.paused ? (hi ? "⏸ रोका गया (PAUSE सक्रिय)" : "⏸ Kill-Switch PAUSED") : (hi ? "● तैयार" : "● Ready")}
                    </span>
                    <span className="cv-badge cv-badge-routine">
                      {hi ? "लंबित कार्य:" : "Queued prompts:"} {maintainerStatus.pending_queue?.length || 0}
                    </span>
                  </div>
                  {maintainerStatus.pending_queue?.length > 0 && (
                    <ul className="cv-ai-bullets">
                      {maintainerStatus.pending_queue.slice(0, 5).map((q) => (
                        <li key={q.id}>
                          <strong>[{q.priority}]</strong> {q.title} <small className="cv-subtle">({q.category})</small>
                        </li>
                      ))}
                    </ul>
                  )}
                  {maintainerStatus.latest_report_md && (
                    <details>
                      <summary style={{ cursor: "pointer", fontWeight: 600, fontSize: "0.86rem" }}>
                        {hi ? "नवीनतम स्कोरकार्ड रिपोर्ट देखें" : "View Latest Report (LATEST_REPORT.md)"}
                      </summary>
                      <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", fontSize: "0.78rem", background: "var(--cv-surface-soft)", padding: "10px", borderRadius: "10px", marginTop: "6px" }}>
                        {maintainerStatus.latest_report_md}
                      </pre>
                    </details>
                  )}
                </div>
              )}
            </section>
          )}
        </>
      )}

      <Modal
        isOpen={Boolean(pendingToggleAccount)}
        onClose={() => setPendingToggleAccount(null)}
        title={pendingToggleAccount?.is_active ? (hi ? "खाता निष्क्रिय करें" : "Deactivate Account") : (hi ? "खाता सक्रिय करें" : "Activate Account")}
        size="small"
        language={language}
      >
        <div className="cv-form">
          <p className="cv-subtle">
            {pendingToggleAccount?.id === currentUser?.id
              ? (hi ? "अपना स्वयं का खाता निष्क्रिय करने पर आप तुरंत साइन आउट हो जाएंगे।" : "Deactivating your own account will immediately sign you out.")
              : pendingToggleAccount?.is_active
              ? (hi ? `क्या आप ${pendingToggleAccount?.full_name} (${pendingToggleAccount?.email}) को निष्क्रिय करना चाहते हैं?` : `Deactivate ${pendingToggleAccount?.full_name} (${pendingToggleAccount?.email}) and revoke active sessions?`)
              : (hi ? `क्या आप ${pendingToggleAccount?.full_name} (${pendingToggleAccount?.email}) को पुनः सक्रिय करना चाहते हैं?` : `Re-activate ${pendingToggleAccount?.full_name} (${pendingToggleAccount?.email})?`)}
          </p>
          <div className="cv-card-actions">
            <button type="button" className="cv-button cv-button-quiet" onClick={() => setPendingToggleAccount(null)}>
              {hi ? "रद्द करें" : "Cancel"}
            </button>
            <button type="button" className="cv-button cv-button-primary" onClick={() => confirmUpdateUser(pendingToggleAccount)}>
              {pendingToggleAccount?.is_active ? (hi ? "निष्क्रिय करें" : "Confirm Deactivate") : (hi ? "सक्रिय करें" : "Confirm Activate")}
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
