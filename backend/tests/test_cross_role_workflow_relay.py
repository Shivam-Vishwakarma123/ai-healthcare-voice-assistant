from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.security import hash_password, issue_access_token
from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app
from app.models.user import User


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_full_five_role_workflow_relay_and_security_matrix(monkeypatch):
    monkeypatch.setattr(settings, "payment_mode", "demo")
    monkeypatch.setattr(settings, "razorpay_key_id", "")
    monkeypatch.setattr(settings, "razorpay_key_secret", "")

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    try:
        with TestingSessionLocal() as db:
            platform_user = User(
                full_name="Platform Admin Relay",
                email="platform.relay@example.test",
                password_hash=hash_password("RelayStrongPass123!"),
                role="platform_admin",
                is_active=True,
            )
            db.add(platform_user)
            db.flush()
            platform_token = issue_access_token(db, platform_user)
            db.commit()

        with TestClient(app) as client:
            # =========================================================================
            # STAGE 1: platform_admin creates & verifies Hospital A & B + provisions Hospital Admins
            # =========================================================================
            hosp_a = client.post(
                "/api/v1/providers/hospitals",
                headers=_headers(platform_token),
                json={
                    "name": "Sunrise Relay Hospital",
                    "city": "Bengaluru",
                    "state": "Karnataka",
                    "departments": "General Medicine, Cardiology",
                },
            )
            assert hosp_a.status_code == 201, hosp_a.text
            hosp_a_id = hosp_a.json()["id"]

            hosp_b = client.post(
                "/api/v1/providers/hospitals",
                headers=_headers(platform_token),
                json={
                    "name": "Horizon Isolation Hospital",
                    "city": "Pune",
                    "state": "Maharashtra",
                    "departments": "General Medicine",
                },
            )
            assert hosp_b.status_code == 201
            hosp_b_id = hosp_b.json()["id"]

            # Pending hospitals must NOT appear in verified public/patient discovery yet
            pre_hosp_list = client.get("/api/v1/providers/hospitals", headers=_headers(platform_token)).json()["items"]
            assert all(h["id"] not in {hosp_a_id, hosp_b_id} for h in pre_hosp_list)

            # Verify both hospitals via review-queue workflow
            queue_before = client.get("/api/v1/providers/review-queue", headers=_headers(platform_token)).json()
            assert {h["id"] for h in queue_before["hospitals"]} >= {hosp_a_id, hosp_b_id}

            for hid in (hosp_a_id, hosp_b_id):
                v_resp = client.patch(
                    f"/api/v1/providers/hospitals/{hid}/verification",
                    headers=_headers(platform_token),
                    json={"verification_status": "verified"},
                )
                assert v_resp.status_code == 200
                assert v_resp.json()["verified"] is True

            admin_a_resp = client.post(
                "/api/v1/admin/accounts",
                headers=_headers(platform_token),
                json={
                    "full_name": "Hospital A Admin",
                    "email": "admin.a@relay.example.test",
                    "role": "hospital_admin",
                    "hospital_id": hosp_a_id,
                    "password": "RelayStrongPass123!",
                    "password_confirmation": "RelayStrongPass123!",
                },
            )
            assert admin_a_resp.status_code == 201, admin_a_resp.text

            admin_b_resp = client.post(
                "/api/v1/admin/accounts",
                headers=_headers(platform_token),
                json={
                    "full_name": "Hospital B Admin",
                    "email": "admin.b@relay.example.test",
                    "role": "hospital_admin",
                    "hospital_id": hosp_b_id,
                    "password": "RelayStrongPass123!",
                    "password_confirmation": "RelayStrongPass123!",
                },
            )
            assert admin_b_resp.status_code == 201

            admin_a_token = client.post(
                "/api/v1/auth/login",
                json={"email": "admin.a@relay.example.test", "password": "RelayStrongPass123!"},
            ).json()["access_token"]
            admin_b_token = client.post(
                "/api/v1/auth/login",
                json={"email": "admin.b@relay.example.test", "password": "RelayStrongPass123!"},
            ).json()["access_token"]

            # =========================================================================
            # STAGE 2: hospital_admin A creates Doctor A & B, Qualification, Doctor A login, Staff A login
            # =========================================================================
            doc_a_resp = client.post(
                f"/api/v1/providers/hospitals/{hosp_a_id}/doctors",
                headers=_headers(admin_a_token),
                json={
                    "full_name": "Dr. Ananya Relay",
                    "specialty": "General Medicine",
                    "fee_minor": 60000,
                    "experience_years": 9,
                    "bio": "Internal medicine specialist.",
                },
            )
            assert doc_a_resp.status_code == 201, doc_a_resp.text
            doc_a_id = doc_a_resp.json()["id"]

            doc_b_resp = client.post(
                f"/api/v1/providers/hospitals/{hosp_b_id}/doctors",
                headers=_headers(admin_b_token),
                json={
                    "full_name": "Dr. Vikram Unassigned",
                    "specialty": "Cardiology",
                    "fee_minor": 90000,
                    "experience_years": 12,
                },
            )
            assert doc_b_resp.status_code == 201
            doc_b_id = doc_b_resp.json()["id"]

            # hospital_admin A cannot escalate to hospital_admin/platform_admin or touch Hospital B
            assert client.post(
                "/api/v1/admin/accounts",
                headers=_headers(admin_a_token),
                json={
                    "full_name": "Illegal Escalation",
                    "email": "illegal@relay.example.test",
                    "role": "hospital_admin",
                    "hospital_id": hosp_a_id,
                    "password": "RelayStrongPass123!",
                    "password_confirmation": "RelayStrongPass123!",
                },
            ).status_code == 403

            assert client.post(
                "/api/v1/admin/accounts",
                headers=_headers(admin_a_token),
                json={
                    "full_name": "Cross Hosp Staff",
                    "email": "cross@relay.example.test",
                    "role": "hospital_staff",
                    "hospital_id": hosp_b_id,
                    "password": "RelayStrongPass123!",
                    "password_confirmation": "RelayStrongPass123!",
                },
            ).status_code == 404

            # hospital_admin A provisions Doctor A login & Hospital Staff A login
            doc_a_acct = client.post(
                "/api/v1/admin/accounts",
                headers=_headers(admin_a_token),
                json={
                    "full_name": "Dr. Ananya Relay",
                    "email": "doctor.a@relay.example.test",
                    "role": "doctor",
                    "hospital_id": hosp_a_id,
                    "doctor_id": doc_a_id,
                    "password": "RelayStrongPass123!",
                    "password_confirmation": "RelayStrongPass123!",
                },
            )
            assert doc_a_acct.status_code == 201, doc_a_acct.text

            doc_b_acct = client.post(
                "/api/v1/admin/accounts",
                headers=_headers(admin_b_token),
                json={
                    "full_name": "Dr. Vikram Unassigned",
                    "email": "doctor.b@relay.example.test",
                    "role": "doctor",
                    "hospital_id": hosp_b_id,
                    "doctor_id": doc_b_id,
                    "password": "RelayStrongPass123!",
                    "password_confirmation": "RelayStrongPass123!",
                },
            )
            assert doc_b_acct.status_code == 201

            staff_a_acct = client.post(
                "/api/v1/admin/accounts",
                headers=_headers(admin_a_token),
                json={
                    "full_name": "Front Desk Staff A",
                    "email": "staff.a@relay.example.test",
                    "role": "hospital_staff",
                    "hospital_id": hosp_a_id,
                    "password": "RelayStrongPass123!",
                    "password_confirmation": "RelayStrongPass123!",
                },
            )
            assert staff_a_acct.status_code == 201, staff_a_acct.text

            doc_a_token = client.post("/api/v1/auth/login", json={"email": "doctor.a@relay.example.test", "password": "RelayStrongPass123!"}).json()["access_token"]
            doc_b_token = client.post("/api/v1/auth/login", json={"email": "doctor.b@relay.example.test", "password": "RelayStrongPass123!"}).json()["access_token"]
            staff_a_token = client.post("/api/v1/auth/login", json={"email": "staff.a@relay.example.test", "password": "RelayStrongPass123!"}).json()["access_token"]

            # Doctor A submits medical qualification for verification
            qual_patch = client.patch(
                f"/api/v1/providers/doctors/{doc_a_id}",
                headers=_headers(doc_a_token),
                json={"qualifications": [{"degree": "MBBS, MD", "institution": "AIIMS Delhi", "completion_year": 2017}]},
            )
            assert qual_patch.status_code == 200, qual_patch.text
            qual_a_id = qual_patch.json()["qualifications"][0]["id"]

            # =========================================================================
            # STAGE 3: platform_admin verifies Doctor A & qualification -> visible in discovery
            # =========================================================================
            assert all(d["id"] != doc_a_id for d in client.get("/api/v1/providers/doctors", headers=_headers(platform_token)).json()["items"])

            q_queue = client.get("/api/v1/providers/review-queue", headers=_headers(platform_token)).json()
            assert any(d["id"] == doc_a_id for d in q_queue["doctors"])
            assert any(q["id"] == qual_a_id and q["doctor_name"] == "Dr. Ananya Relay" for q in q_queue["qualifications"])

            assert client.patch(
                f"/api/v1/providers/doctors/{doc_a_id}/verification",
                headers=_headers(platform_token),
                json={"verification_status": "verified"},
            ).status_code == 200
            assert client.patch(
                f"/api/v1/providers/qualifications/{qual_a_id}/verification",
                headers=_headers(platform_token),
                json={"verification_status": "verified"},
            ).status_code == 200

            assert any(d["id"] == doc_a_id and d["verified"] for d in client.get("/api/v1/providers/doctors", headers=_headers(platform_token)).json()["items"])

            # Doctor A & Hospital A Admin receive verification notifications
            doc_notifs = client.get("/api/v1/notifications/me", headers=_headers(doc_a_token)).json()
            assert any(n["event_type"] == "provider.verification.updated" for n in doc_notifs["items"])

            # =========================================================================
            # STAGE 4: Doctor A sets weekly IST schedule -> Patient A sees live slots
            # =========================================================================
            target_day = date.today() + timedelta(days=3)
            target_weekday = target_day.weekday()
            sched_resp = client.put(
                f"/api/v1/providers/doctors/{doc_a_id}/schedules",
                headers=_headers(doc_a_token),
                json=[
                    {
                        "day_of_week": target_weekday,
                        "starts_at": "09:00:00",
                        "ends_at": "12:00:00",
                        "timezone": "Asia/Kolkata",
                        "consultation_type": "in_person",
                        "is_active": True,
                    }
                ],
            )
            assert sched_resp.status_code == 200, sched_resp.text

            # =========================================================================
            # STAGE 5: Patient A registers, sets profile + allergy, books slot (with replay & 409 conflict),
            # uploads PDF, creates AI assessment report
            # =========================================================================
            reg_a = client.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Patient Alpha Relay",
                    "email": "patient.a@relay.example.test",
                    "password": "RelayStrongPass123!",
                    "password_confirmation": "RelayStrongPass123!",
                },
            )
            assert reg_a.status_code == 201, reg_a.text
            patient_a_token = reg_a.json()["access_token"]
            patient_a_id = reg_a.json()["user"]["id"]

            reg_b = client.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Patient Beta Isolation",
                    "email": "patient.b@relay.example.test",
                    "password": "RelayStrongPass123!",
                    "password_confirmation": "RelayStrongPass123!",
                },
            )
            assert reg_b.status_code == 201
            patient_b_token = reg_b.json()["access_token"]

            # Fresh patient without demographic row can safely hit /records/overview & summary PDF before profile creation
            assert client.get("/api/v1/records/overview", headers=_headers(patient_a_token)).status_code == 200
            assert client.get("/api/v1/records/summary/pdf", headers=_headers(patient_a_token)).status_code == 200

            # Complete Patient A profile + Penicillin allergy
            assert client.post(
                "/api/v1/patients/",
                headers=_headers(patient_a_token),
                json={"full_name": "Patient Alpha Relay", "email": "patient.a@relay.example.test", "age": 34, "gender": "female"},
            ).status_code == 201

            allergy_resp = client.post(
                "/api/v1/records/allergies",
                headers=_headers(patient_a_token),
                json={"allergen_or_condition": "Penicillin", "category": "allergy", "severity": "severe", "reaction": "Anaphylaxis"},
            )
            assert allergy_resp.status_code == 201

            slots_resp = client.get(
                f"/api/v1/providers/doctors/{doc_a_id}/available-slots",
                params={"day": target_day.isoformat(), "consultation_type": "in_person"},
                headers=_headers(patient_a_token),
            )
            assert slots_resp.status_code == 200
            slots = slots_resp.json()
            assert len(slots) > 0
            chosen_slot = slots[0]["scheduled_for"]

            # Book with idempotency key + verify replay returns 200 same ID + Patient B conflict returns 409
            book_payload = {"doctor_id": doc_a_id, "scheduled_for": chosen_slot, "consultation_type": "in_person", "notes": "Fever 3 days"}
            appt_1 = client.post(
                "/api/v1/providers/appointments",
                headers={**_headers(patient_a_token), "Idempotency-Key": "relay-book-patient-a-0001"},
                json=book_payload,
            )
            assert appt_1.status_code == 201, appt_1.text
            appt_id = appt_1.json()["id"]

            appt_replay = client.post(
                "/api/v1/providers/appointments",
                headers={**_headers(patient_a_token), "Idempotency-Key": "relay-book-patient-a-0001"},
                json=book_payload,
            )
            assert appt_replay.status_code == 200
            assert appt_replay.json()["id"] == appt_id

            appt_conflict = client.post(
                "/api/v1/providers/appointments",
                headers={**_headers(patient_b_token), "Idempotency-Key": "relay-book-patient-b-0001"},
                json=book_payload,
            )
            assert appt_conflict.status_code == 409

            # Upload PDF diagnostic doc & generate AI assessment report
            up_resp = client.post(
                "/api/v1/records/documents/upload",
                headers=_headers(patient_a_token),
                data={"title": "CBC Report Relay", "document_type": "lab_report"},
                files={"file": ("cbc.pdf", b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\n3 0 obj<</Type/Page/MediaBox[0 0 200 200]/Parent 2 0 R>>endobj\nxref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \ntrailer<</Size 4/Root 1 0 R>>\nstartxref\n190\n%%EOF\n", "application/pdf")},
            )
            assert up_resp.status_code == 201, up_resp.text
            doc_upload_id = up_resp.json()["id"]

            rep_resp = client.post(
                "/api/v1/records/reports/generate",
                headers=_headers(patient_a_token),
                json={"appointment_id": appt_id, "report_type": "symptom_assessment"},
            )
            assert rep_resp.status_code == 201, rep_resp.text
            report_uuid = rep_resp.json()["report_id"]

            # Patient A, Doctor A, and Hospital Staff A all received booking notifications
            assert any(n["event_type"] == "appointment.booked" for n in client.get("/api/v1/notifications/me", headers=_headers(patient_a_token)).json()["items"])
            assert any(n["event_type"] == "appointment.booked" for n in client.get("/api/v1/notifications/me", headers=_headers(doc_a_token)).json()["items"])
            assert any(n["event_type"] == "appointment.booked" for n in client.get("/api/v1/notifications/me", headers=_headers(staff_a_token)).json()["items"])

            # =========================================================================
            # STAGE 6: Staff A confirms visit & issues invoice -> Patient A demo checkout -> Paid across all roles
            # =========================================================================
            confirm_resp = client.post(f"/api/v1/providers/appointments/{appt_id}/confirm", headers=_headers(staff_a_token))
            assert confirm_resp.status_code == 200
            assert confirm_resp.json()["status"] == "confirmed"

            inv_resp = client.post(
                "/api/v1/billing/invoices",
                headers=_headers(staff_a_token),
                json={
                    "patient_user_id": patient_a_id,
                    "appointment_id": appt_id,
                    "description": "Consultation fee with Dr. Ananya Relay",
                    "amount_minor": 60000,
                },
            )
            assert inv_resp.status_code == 201, inv_resp.text
            invoice_id = inv_resp.json()["id"]

            checkout_resp = client.post(
                "/api/v1/billing/checkout",
                headers=_headers(patient_a_token),
                json={"invoice_id": invoice_id},
            )
            assert checkout_resp.status_code == 200
            order_id = checkout_resp.json()["order_id"]

            demo_done = client.post(
                "/api/v1/billing/demo/complete",
                headers=_headers(patient_a_token),
                json={"order_id": order_id, "outcome": "success"},
            )
            assert demo_done.status_code == 200
            assert demo_done.json()["invoice_status"] == "paid"

            # Verify Paid reflects for Patient, Hospital Staff, Hospital Admin, Platform Admin
            assert any(i["id"] == invoice_id and i["status"] == "paid" for i in client.get("/api/v1/billing/invoices", headers=_headers(patient_a_token)).json())
            assert any(i["id"] == invoice_id and i["status"] == "paid" for i in client.get("/api/v1/billing/invoices", headers=_headers(staff_a_token)).json())
            assert any(p["invoice_status"] == "paid" for p in client.get("/api/v1/admin/payments", headers=_headers(admin_a_token)).json()["items"])
            assert any(p["invoice_status"] == "paid" for p in client.get("/api/v1/admin/payments", headers=_headers(platform_token)).json()["items"])

            # =========================================================================
            # STAGE 7: Doctor A workspace -> review report -> draft note & Rx (allergy warning) -> draft isolation -> finalize -> PDFs & FHIR
            # =========================================================================
            ws = client.get("/api/v1/records/doctor/workspace", headers=_headers(doc_a_token))
            assert ws.status_code == 200
            assert any(p["patient_user_id"] == patient_a_id and p["active_allergies_count"] >= 1 for p in ws.json()["assigned_patients"])

            doc_view_docs = client.get(f"/api/v1/records/documents?patient_user_id={patient_a_id}", headers=_headers(doc_a_token))
            assert doc_view_docs.status_code == 200
            assert any(d["id"] == doc_upload_id for d in doc_view_docs.json())

            rev_resp = client.post(f"/api/v1/records/reports/{report_uuid}/review", headers=_headers(doc_a_token))
            assert rev_resp.status_code == 200
            assert rev_resp.json()["status"] == "reviewed"

            # Generate AI Draft Note & persist as clinician draft
            ai_draft = client.post(
                "/api/v1/records/notes/ai-draft",
                headers=_headers(doc_a_token),
                json={"patient_user_id": patient_a_id, "appointment_id": appt_id, "symptoms_context": "Fever and cough for 3 days"},
            )
            assert ai_draft.status_code == 200, ai_draft.text
            draft_payload = ai_draft.json()
            assert draft_payload["is_ai_draft"] is True

            note_draft = client.post(
                "/api/v1/records/notes",
                headers=_headers(doc_a_token),
                json={
                    "patient_user_id": patient_a_id,
                    "appointment_id": appt_id,
                    "note_type": "consultation_note",
                    "chief_complaint": draft_payload.get("chief_complaint") or "Fever and cough",
                    "history_of_present_illness": draft_payload.get("history_of_present_illness") or "Fever for 3 days",
                    "examination_findings": draft_payload.get("examination_findings") or "Temp 100.8F",
                    "assessment": draft_payload.get("assessment") or "Acute URTI",
                    "plan": draft_payload.get("plan") or "Supportive care",
                    "follow_up_instructions": draft_payload.get("follow_up_instructions") or "Follow up in 3 days",
                    "is_ai_draft": True,
                },
            )
            assert note_draft.status_code == 201, note_draft.text
            note_id = note_draft.json()["id"]
            assert note_draft.json()["status"] == "draft"
            assert note_draft.json()["is_ai_draft"] is True

            # Verify AI Draft Prescription endpoint also works & keeps draft status
            rx_ai = client.post(
                "/api/v1/records/prescriptions/ai-draft",
                headers=_headers(doc_a_token),
                json={"patient_user_id": patient_a_id, "diagnosis_hint": "Viral febrile illness"},
            )
            assert rx_ai.status_code == 200, rx_ai.text
            assert rx_ai.json().get("is_ai_draft", True) is True

            # Create Draft Prescription with Amoxicillin (Penicillin cross-reactivity allergy warning!)
            rx_draft = client.post(
                "/api/v1/records/prescriptions",
                headers=_headers(doc_a_token),
                json={
                    "patient_user_id": patient_a_id,
                    "appointment_id": appt_id,
                    "diagnosis": "Viral febrile illness (supportive care)",
                    "items": [
                        {
                            "medication_name": "Amoxicillin",
                            "strength": "500mg",
                            "dosage_form": "capsule",
                            "route": "oral",
                            "frequency": "1-0-1",
                            "duration": "5 days",
                            "quantity": "10",
                        }
                    ],
                },
            )
            assert rx_draft.status_code == 201, rx_draft.text
            rx_id = rx_draft.json()["id"]
            assert rx_draft.json()["status"] == "draft"
            assert len(rx_draft.json()["allergy_warnings"]) > 0

            # CRITICAL DRAFT ISOLATION CHECK: Patient A MUST NOT see draft note or draft Rx even with ?include_drafts=true
            assert client.get("/api/v1/records/notes?include_drafts=true", headers=_headers(patient_a_token)).json() == []
            assert client.get("/api/v1/records/prescriptions?include_drafts=true", headers=_headers(patient_a_token)).json() == []
            timeline_pre = client.get("/api/v1/records/timeline", headers=_headers(patient_a_token)).json()["events"]
            assert all(ev["event_type"] not in {"note", "prescription"} for ev in timeline_pre)

            # Finalize both clinical note & prescription
            assert client.post(f"/api/v1/records/notes/{note_id}/finalize", headers=_headers(doc_a_token)).status_code == 200
            assert client.post(f"/api/v1/records/prescriptions/{rx_id}/finalize", headers=_headers(doc_a_token)).status_code == 200

            # Patient A immediately sees finalized note, Rx, timeline, downloads PDFs, and exports FHIR R4 bundle
            assert len(client.get("/api/v1/records/notes", headers=_headers(patient_a_token)).json()) == 1
            assert len(client.get("/api/v1/records/prescriptions", headers=_headers(patient_a_token)).json()) == 1
            for pdf_url in (
                f"/api/v1/records/notes/{note_id}/pdf",
                f"/api/v1/records/prescriptions/{rx_id}/pdf",
                "/api/v1/records/summary/pdf",
            ):
                pdf_r = client.get(pdf_url, headers=_headers(patient_a_token))
                assert pdf_r.status_code == 200
                assert "application/pdf" in pdf_r.headers["content-type"]

            fhir_r = client.get("/api/v1/records/fhir/export", headers=_headers(patient_a_token))
            assert fhir_r.status_code == 200
            assert fhir_r.json()["resourceType"] == "Bundle"

            # =========================================================================
            # STAGE 8: NEGATIVE SECURITY & TENANCY MATRIX (HTTP 403/404)
            # =========================================================================
            # Patient B cannot read Patient A records, notifications, or invoice PDFs
            assert client.get(f"/api/v1/records/overview?patient_user_id={patient_a_id}", headers=_headers(patient_b_token)).status_code == 403
            assert client.get(f"/api/v1/records/notes?patient_user_id={patient_a_id}", headers=_headers(patient_b_token)).status_code == 403
            assert client.get(f"/api/v1/records/prescriptions?patient_user_id={patient_a_id}", headers=_headers(patient_b_token)).status_code == 403
            assert client.get(f"/api/v1/records/documents?patient_user_id={patient_a_id}", headers=_headers(patient_b_token)).status_code == 403
            assert client.get(f"/api/v1/billing/invoices/{invoice_id}/pdf", headers=_headers(patient_b_token)).status_code in (403, 404)
            pat_a_notif_id = client.get("/api/v1/notifications/me", headers=_headers(patient_a_token)).json()["items"][0]["id"]
            assert client.patch(f"/api/v1/notifications/{pat_a_notif_id}/read", headers=_headers(patient_b_token)).status_code == 404

            # Unassigned Doctor B cannot read or review Patient A records
            assert client.get(f"/api/v1/records/overview?patient_user_id={patient_a_id}", headers=_headers(doc_b_token)).status_code == 403
            assert client.get(f"/api/v1/records/notes?patient_user_id={patient_a_id}", headers=_headers(doc_b_token)).status_code == 403
            assert client.post(f"/api/v1/records/reports/{report_uuid}/review", headers=_headers(doc_b_token)).status_code == 403

            # Hospital Admin B cannot mutate Hospital A doctor/appointment/invoice
            assert client.put(f"/api/v1/providers/doctors/{doc_a_id}/schedules", headers=_headers(admin_b_token), json=[]).status_code == 403
            assert client.post(f"/api/v1/providers/appointments/{appt_id}/confirm", headers=_headers(admin_b_token)).status_code in (403, 404)
            assert client.post(
                "/api/v1/billing/invoices",
                headers=_headers(admin_b_token),
                json={"patient_user_id": patient_a_id, "appointment_id": appt_id, "description": "Illegal", "amount_minor": 60000},
            ).status_code in (403, 404)

            # Hospital Staff A cannot edit hospital/doctor profile or create managed accounts
            assert client.patch(f"/api/v1/providers/hospitals/{hosp_a_id}", headers=_headers(staff_a_token), json={"city": "Hacked"}).status_code == 403
            assert client.patch(f"/api/v1/providers/doctors/{doc_a_id}", headers=_headers(staff_a_token), json={"bio": "Hacked"}).status_code == 403
            assert client.post(
                "/api/v1/admin/accounts",
                headers=_headers(staff_a_token),
                json={
                    "full_name": "Unauthorized",
                    "email": "staff-create@relay.example.test",
                    "role": "doctor",
                    "hospital_id": hosp_a_id,
                    "doctor_id": doc_a_id,
                    "password": "RelayStrongPass123!",
                    "password_confirmation": "RelayStrongPass123!",
                },
            ).status_code == 403

            # Patient cannot access admin or clinician endpoints
            assert client.get("/api/v1/admin/overview", headers=_headers(patient_a_token)).status_code == 403
            assert client.get("/api/v1/admin/users", headers=_headers(patient_a_token)).status_code == 403
            assert client.get("/api/v1/providers/review-queue", headers=_headers(patient_a_token)).status_code == 403
            assert client.post(
                f"/api/v1/providers/hospitals/{hosp_a_id}/doctors",
                headers=_headers(patient_a_token),
                json={"full_name": "Rogue", "specialty": "None"},
            ).status_code == 403
            assert client.post(f"/api/v1/records/notes/{note_id}/finalize", headers=_headers(patient_a_token)).status_code == 403
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
