import { useCallback, useEffect, useState } from "react";
import Modal from "./Modal";
import CareIcon from "./CareIcons";
import PublicTriage from "./PublicTriage";
import { apiRequest, formatMoney } from "../services/api";
import { formatAppointmentDateTime, getISTDate } from "../services/appointments";
import { InlineSpinner, SkeletonDirectoryGrid } from "./Loaders";

export const PENDING_BOOKING_STORAGE_KEY = "carevoice_pending_booking";

export function savePendingBooking(payload) {
  try {
    window.sessionStorage.setItem(PENDING_BOOKING_STORAGE_KEY, JSON.stringify(payload));
  } catch {
    // ignore storage errors
  }
}

export function readAndClearPendingBooking() {
  try {
    const raw = window.sessionStorage.getItem(PENDING_BOOKING_STORAGE_KEY);
    if (!raw) return null;
    window.sessionStorage.removeItem(PENDING_BOOKING_STORAGE_KEY);
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function CarePathPreviewModal({ open, onClose, language = "en", onOpenAuth }) {
  const hi = language === "hi";
  const steps = hi
    ? [
        { num: "01", title: "सुरक्षित खाता बनाएँ", detail: "आपके खाते से जुड़ी प्रोफ़ाइल और DPDP सहमति रिकॉर्ड।" },
        { num: "02", title: "स्वास्थ्य प्रोफ़ाइल पूरी करें", detail: "आयु, लिंग और वैकल्पिक एलर्जी/वाइटल्स जोड़ें ताकि डॉक्टर को संदर्भ मिले।" },
        { num: "03", title: "सत्यापित स्लॉट बुक करें", detail: "लाइव Asia/Kolkata 30-मिनट स्लॉट और डबल-बुकिंग सुरक्षा (Idempotency-Key)।" },
        { num: "04", title: "सत्यापित बिल का भुगतान करें", detail: "सर्वर द्वारा सत्यापित INR शुल्क; रसीद व रिफंड समीक्षा इतिहास।" },
      ]
    : [
        { num: "01", title: "Create your account", detail: "Account-scoped profile protected by server-enforced RBAC and a DPDP consent ledger." },
        { num: "02", title: "Complete your health profile", detail: "Add age, gender, and optional allergies or vitals so clinicians have safe context." },
        { num: "03", title: "Book a verified slot", detail: "Pick live Asia/Kolkata 30-minute open slots protected by atomic locks and Idempotency-Key." },
        { num: "04", title: "Pay verified clinic invoice", detail: "Server-side INR paise totals only — never client-supplied amounts — with receipt PDFs." },
      ];

  return (
    <Modal
      isOpen={open}
      onClose={onClose}
      title={hi ? "01 · अपने क्लिनिक से जुड़ें" : "01 · Connect with your clinic"}
      language={language}
    >
      <p className="cv-subtle">
        {hi
          ? "CareVoice एक वास्तविक, सत्यापित क्लिनिक पोर्टल है। कोई नकली बुकिंग या मनगढ़ंत प्रदाता सूची नहीं दिखाई जाती।"
          : "CareVoice connects you to real, verified clinic records — never fabricated provider listings or fake confirmations."}
      </p>
      <div className="cv-workflow-steps" style={{ marginTop: "14px" }}>
        {steps.map((step) => (
          <div key={step.num} className="cv-workflow-step-card">
            <span className="cv-step-num">{step.num}</span>
            <div>
              <strong>{step.title}</strong>
              <p>{step.detail}</p>
            </div>
          </div>
        ))}
      </div>
      <div className="cv-inline-actions" style={{ marginTop: "18px", justifyContent: "flex-end" }}>
        <button type="button" className="cv-button cv-button-secondary" onClick={() => { onClose(); onOpenAuth("login"); }}>
          {hi ? "साइन इन" : "Sign in"}
        </button>
        <button type="button" className="cv-button cv-button-primary" onClick={() => { onClose(); onOpenAuth("register"); }}>
          {hi ? "खाता बनाएँ →" : "Create account →"}
        </button>
      </div>
    </Modal>
  );
}

export function PublicCareDirectoryModal({
  open,
  onClose,
  language = "en",
  initialSpecialty = "",
  onBookWithAuth,
}) {
  const hi = language === "hi";
  const [search, setSearch] = useState("");
  const [specialty, setSpecialty] = useState(initialSpecialty || "");
  const [city, setCity] = useState("");
  const [languageFilter, setLanguageFilter] = useState("");
  const [mode, setMode] = useState("");
  const [doctors, setDoctors] = useState([]);
  const [hospitals, setHospitals] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [expandedHospitalId, setExpandedHospitalId] = useState(null);
  const [hospitalPublicInfo, setHospitalPublicInfo] = useState({});
  const [hospitalInfoLoading, setHospitalInfoLoading] = useState(null);
  const [slotDoctorId, setSlotDoctorId] = useState(null);
  const [slotDay, setSlotDay] = useState(() => getISTDate(1));
  const [slots, setSlots] = useState([]);
  const [slotsLoading, setSlotsLoading] = useState(false);
  const [selectedSlot, setSelectedSlot] = useState("");

  useEffect(() => {
    if (open && initialSpecialty) {
      setSpecialty(initialSpecialty);
    }
  }, [open, initialSpecialty]);

  const loadDirectory = useCallback(async () => {
    if (!open) return;
    setLoading(true);
    setError("");
    try {
      const docParams = new URLSearchParams({ limit: "24", offset: "0" });
      if (search.trim()) docParams.set("search", search.trim());
      if (specialty.trim()) docParams.set("specialty", specialty.trim());
      if (city.trim()) docParams.set("city", city.trim());
      if (languageFilter.trim()) docParams.set("language", languageFilter.trim());
      if (mode) docParams.set("consultation_type", mode);

      const hospParams = new URLSearchParams({ limit: "24", offset: "0" });
      if (search.trim()) hospParams.set("search", search.trim());
      if (city.trim()) hospParams.set("city", city.trim());

      const [docRes, hospRes] = await Promise.all([
        apiRequest(`/providers/doctors?${docParams.toString()}`, ""),
        apiRequest(`/providers/hospitals?${hospParams.toString()}`, ""),
      ]);
      setDoctors(Array.isArray(docRes?.items) ? docRes.items : []);
      setHospitals(Array.isArray(hospRes?.items) ? hospRes.items : []);
    } catch (err) {
      setError(err?.message || (hi ? "लाइव डायरेक्टरी लोड नहीं हो सकी।" : "Could not load the live care directory."));
    } finally {
      setLoading(false);
    }
  }, [open, search, specialty, city, languageFilter, mode, hi]);

  useEffect(() => {
    if (!open) return;
    const timer = setTimeout(loadDirectory, 180);
    return () => clearTimeout(timer);
  }, [open, loadDirectory]);

  async function toggleHospitalInfo(hospitalId) {
    if (expandedHospitalId === hospitalId) {
      setExpandedHospitalId(null);
      return;
    }
    setExpandedHospitalId(hospitalId);
    if (hospitalPublicInfo[hospitalId]) return;
    setHospitalInfoLoading(hospitalId);
    try {
      const info = await apiRequest(`/providers/hospitals/${hospitalId}/public-info`, "");
      setHospitalPublicInfo((prev) => ({ ...prev, [hospitalId]: info }));
    } catch {
      setHospitalPublicInfo((prev) => ({ ...prev, [hospitalId]: { faqs: [], opd_hours_summary: "", refund_policy_text: "" } }));
    } finally {
      setHospitalInfoLoading(null);
    }
  }

  async function loadSlotsForDoctor(doctor, day) {
    const consultType = doctor.consultation_types?.[0] || doctor.consultation_mode || "in_person";
    setSlotDoctorId(doctor.id);
    setSlotDay(day);
    setSelectedSlot("");
    setSlotsLoading(true);
    try {
      const data = await apiRequest(
        `/providers/doctors/${doctor.id}/available-slots?${new URLSearchParams({ day, consultation_type: consultType })}`,
        "",
      );
      setSlots(Array.isArray(data) ? data : []);
    } catch {
      setSlots([]);
    } finally {
      setSlotsLoading(false);
    }
  }

  function handleBookClick(doctor, slotIso = "") {
    const pending = {
      doctor_id: doctor.id,
      id: doctor.id,
      doctor_name: doctor.full_name,
      full_name: doctor.full_name,
      specialty: doctor.specialty,
      hospital_id: doctor.hospital_id,
      hospital_name: doctor.hospital_name || "",
      fee_minor: doctor.fee_minor || 0,
      consultation_types: doctor.consultation_types || [doctor.consultation_mode || "in_person"],
      schedules: doctor.schedules || [],
      slotIso: slotIso || "",
      consultationType: doctor.consultation_types?.[0] || doctor.consultation_mode || "in_person",
    };
    savePendingBooking(pending);
    onClose();
    onBookWithAuth(pending);
  }

  const specialtyChips = ["General Medicine", "Cardiology", "Pediatrics", "Neurology", "Gynaecology", "Orthopedics"];

  return (
    <Modal
      isOpen={open}
      onClose={onClose}
      title={hi ? "02 · लाइव सत्यापित देखभाल डायरेक्टरी" : "02 · Live verified care directory"}
      size="large"
      language={language}
      className="cv-modal-wide"
    >
      <p className="cv-subtle" style={{ marginTop: 0 }}>
        {hi
          ? "केवल सक्रिय और सत्यापित क्लिनिक व डॉक्टर यहाँ दिखाए जाते हैं। लाइव API से प्राप्त डेटा।"
          : "Showing only active, verified hospitals and clinicians returned live by the API — no fabricated listings."}
      </p>

      <div className="cv-dir-filters">
        <input
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder={hi ? "डॉक्टर, क्लिनिक या शहर खोजें…" : "Search doctor, clinic, or city…"}
          aria-label={hi ? "खोजें" : "Search care directory"}
        />
        <input
          type="text"
          value={city}
          onChange={(e) => setCity(e.target.value)}
          placeholder={hi ? "शहर (उदा. Raipur)" : "City"}
          aria-label={hi ? "शहर" : "City filter"}
        />
        <input
          type="text"
          value={languageFilter}
          onChange={(e) => setLanguageFilter(e.target.value)}
          placeholder={hi ? "भाषा (Hindi/English)" : "Language"}
          aria-label={hi ? "भाषा" : "Language filter"}
        />
        <select
          value={mode}
          onChange={(e) => setMode(e.target.value)}
          aria-label={hi ? "परामर्श माध्यम" : "Consultation mode"}
        >
          <option value="">{hi ? "कोई भी माध्यम" : "Any mode"}</option>
          <option value="in_person">{hi ? "व्यक्तिगत" : "In person"}</option>
          <option value="online">{hi ? "ऑनलाइन" : "Online"}</option>
          <option value="phone">{hi ? "फ़ोन" : "Phone"}</option>
        </select>
      </div>

      <div className="cv-chip-row" style={{ marginBottom: "14px" }}>
        <button
          type="button"
          className={`cv-filter-chip ${specialty === "" ? "active" : ""}`}
          onClick={() => setSpecialty("")}
        >
          {hi ? "सभी विशेषज्ञताएँ" : "All specialties"}
        </button>
        {specialtyChips.map((chip) => (
          <button
            key={chip}
            type="button"
            className={`cv-filter-chip ${specialty.toLowerCase() === chip.toLowerCase() ? "active" : ""}`}
            onClick={() => setSpecialty(specialty.toLowerCase() === chip.toLowerCase() ? "" : chip)}
          >
            {chip}
          </button>
        ))}
      </div>

      {error && <div className="cv-error" role="alert">{error}</div>}
      {loading && <SkeletonDirectoryGrid count={2} label={hi ? "लाइव डायरेक्टरी लोड हो रही है…" : "Loading live care directory…"} />}

      {!loading && !error && hospitals.length === 0 && doctors.length === 0 && (
        <div className="cv-empty" style={{ padding: "16px" }}>
          <CareIcon name="building" size={24} />
          <h3>{hi ? "अभी कोई सत्यापित क्लिनिक/डॉक्टर उपलब्ध नहीं है।" : "No verified clinics or doctors available yet."}</h3>
          <p>
            {hi
              ? "फ़िल्टर बदलकर पुनः प्रयास करें या व्यवस्थापक द्वारा क्लिनिक सत्यापित होने की प्रतीक्षा करें।"
              : "Try clearing filters, or check back once clinics complete platform verification."}
          </p>
        </div>
      )}

      {!loading && hospitals.length > 0 && (
        <div style={{ marginBottom: "18px" }}>
          <h3 className="cv-dir-subheading">{hi ? "सत्यापित अस्पताल व क्लिनिक" : "Verified clinics & hospitals"} ({hospitals.length})</h3>
          <div className="cv-public-dir-list">
            {hospitals.map((hospital) => {
              const info = hospitalPublicInfo[hospital.id];
              const isExpanded = expandedHospitalId === hospital.id;
              return (
                <article key={hospital.id} className="cv-public-dir-card">
                  <div className="cv-public-dir-head">
                    <div>
                      <strong>{hospital.name}</strong>
                      <div className="cv-subtle">{hospital.city}, {hospital.state} · {hospital.departments}</div>
                    </div>
                    <span className="cv-badge cv-badge-routine cv-inline-icon-label"><CareIcon name="check" size={12} /> {hi ? "सत्यापित" : "Verified"}</span>
                  </div>
                  {hospital.description && <p style={{ margin: "6px 0", fontSize: "0.88rem" }}>{hospital.description}</p>}
                  <div className="cv-inline-actions">
                    <button
                      type="button"
                      className="cv-button cv-button-quiet"
                      onClick={() => toggleHospitalInfo(hospital.id)}
                    >
                      {isExpanded
                        ? (hi ? "OPD व FAQ छुपाएँ ▲" : "Hide OPD hours & FAQs ▲")
                        : (hi ? "OPD समय, रिफंड व FAQ देखें ▼" : "View OPD hours, refund policy & FAQs ▼")}
                    </button>
                  </div>
                  {isExpanded && (
                    <div className="cv-public-faq-drawer">
                      {hospitalInfoLoading === hospital.id ? (
                        <p className="cv-subtle"><InlineSpinner /> {hi ? "लोड हो रहा है…" : "Loading clinic info…"}</p>
                      ) : info ? (
                        <>
                          {info.opd_hours_summary && (
                            <p><strong>{hi ? "OPD समय:" : "OPD hours:"}</strong> {info.opd_hours_summary}</p>
                          )}
                          {info.refund_policy_text && (
                            <p><strong>{hi ? "रिफंड नीति:" : "Refund policy:"}</strong> {info.refund_policy_text}</p>
                          )}
                          <h4 style={{ margin: "10px 0 6px", fontSize: "0.9rem" }}>{hi ? "क्लिनिक FAQ" : "Clinic FAQs"}</h4>
                          {info.faqs?.length > 0 ? (
                            <ul className="cv-faq-mini-list">
                              {info.faqs.map((faq) => (
                                <li key={faq.id}>
                                  <span className="cv-faq-cat">{faq.category}</span>
                                  <strong>{hi && faq.question_hi ? faq.question_hi : faq.question_en}</strong>
                                  <p>{hi && faq.answer_hi ? faq.answer_hi : faq.answer_en}</p>
                                </li>
                              ))}
                            </ul>
                          ) : (
                            <p className="cv-subtle">{hi ? "इस क्लिनिक ने अभी कोई सार्वजनिक FAQ नहीं जोड़ा है।" : "No public FAQs published by this clinic yet."}</p>
                          )}
                        </>
                      ) : null}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        </div>
      )}

      {!loading && doctors.length > 0 && (
        <div>
          <h3 className="cv-dir-subheading">{hi ? "सत्यापित डॉक्टर" : "Verified doctors"} ({doctors.length})</h3>
          <div className="cv-public-dir-list">
            {doctors.map((doctor) => {
              const showingSlots = slotDoctorId === doctor.id;
              return (
                <article key={doctor.id} className="cv-public-dir-card">
                  <div className="cv-public-dir-head">
                    <div>
                      <strong>{doctor.full_name}</strong>
                      <div className="cv-subtle">
                        {doctor.specialty}
                        {doctor.hospital_name ? ` · ${doctor.hospital_name}` : ""}
                      </div>
                    </div>
                    <div style={{ textAlign: "right" }}>
                      <strong>{formatMoney(doctor.fee_minor)}</strong>
                      <div className="cv-subtle">{doctor.experience_years} {hi ? "वर्ष अनुभव" : "yrs exp"}</div>
                    </div>
                  </div>
                  <div className="cv-chip-row" style={{ margin: "6px 0" }}>
                    {(doctor.languages || []).map((lang) => (
                      <span key={lang} className="cv-symptom-tag">{lang}</span>
                    ))}
                    {(doctor.qualifications || []).slice(0, 2).map((q) => (
                      <span key={q.id} className="cv-symptom-tag">{q.degree}</span>
                    ))}
                  </div>
                  <div className="cv-inline-actions" style={{ marginTop: "8px" }}>
                    <button
                      type="button"
                      className="cv-button cv-button-secondary"
                      onClick={() => showingSlots ? setSlotDoctorId(null) : loadSlotsForDoctor(doctor, slotDay)}
                    >
                      {showingSlots ? (hi ? "स्लॉट छुपाएँ" : "Hide slots") : (hi ? "उपलब्ध स्लॉट देखें (IST)" : "Check open slots (IST)")}
                    </button>
                    <button
                      type="button"
                      className="cv-button cv-button-primary"
                      onClick={() => handleBookClick(doctor, showingSlots ? selectedSlot : "")}
                    >
                      {hi ? "अपॉइंटमेंट बुक करें →" : "Book visit →"}
                    </button>
                  </div>
                  {showingSlots && (
                    <div className="cv-public-faq-drawer">
                      <label style={{ display: "inline-flex", gap: "8px", alignItems: "center", marginBottom: "8px" }}>
                        <strong>{hi ? "तारीख (IST):" : "Date (IST):"}</strong>
                        <input
                          type="date"
                          min={getISTDate()}
                          value={slotDay}
                          onChange={(e) => loadSlotsForDoctor(doctor, e.target.value)}
                        />
                      </label>
                      {slotsLoading ? (
                        <p className="cv-subtle"><InlineSpinner /> {hi ? "स्लॉट लोड हो रहे हैं…" : "Checking live slots…"}</p>
                      ) : slots.length > 0 ? (
                        <div className="cv-chip-row">
                          {slots.slice(0, 12).map((slot) => (
                            <button
                              key={slot.scheduled_for}
                              type="button"
                              className={`cv-filter-chip ${selectedSlot === slot.scheduled_for ? "active" : ""}`}
                              onClick={() => setSelectedSlot(slot.scheduled_for)}
                            >
                              {formatAppointmentDateTime(slot.scheduled_for, hi ? "hi-IN" : "en-IN")}
                            </button>
                          ))}
                        </div>
                      ) : (
                        <p className="cv-subtle">{hi ? "इस तारीख को कोई खुला स्लॉट नहीं है।" : "No open slots on this date."}</p>
                      )}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        </div>
      )}
    </Modal>
  );
}

export function PublicTriageModal({ open, onClose, language = "en", onExploreSpecialty }) {
  const hi = language === "hi";
  return (
    <Modal
      isOpen={open}
      onClose={onClose}
      title={hi ? "03 · सुरक्षा से शुरुआत करें" : "03 · Start with safety"}
      size="large"
      language={language}
      className="cv-modal-wide"
    >
      <PublicTriage
        language={language}
        onExploreSpecialty={(hint) => {
          onClose();
          onExploreSpecialty?.(hint || "");
        }}
      />
    </Modal>
  );
}
