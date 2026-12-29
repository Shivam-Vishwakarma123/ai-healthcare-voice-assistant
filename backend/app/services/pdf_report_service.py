from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


_PDF_AUTHOR = "CareVoice Health"
_PDF_CREATOR = "CareVoice Health"


def _pdf_meta_text(value: str | None, fallback: str) -> str:
    clean = " ".join(str(value or "").replace("\x00", " ").split()).strip()
    return (clean or fallback)[:180]


# Formats datetime objects into human-readable UTC timestamp strings.
def _format_datetime(dt: datetime | None) -> str:
    if not dt:
        return "N/A"
    return dt.strftime("%d %b %Y, %I:%M %p UTC")


_IST_TZ = timezone(timedelta(hours=5, minutes=30))


# Formats datetime objects into crisp Indian Standard Time (IST) strings.
def _format_ist_datetime(dt: datetime | None) -> str:
    if not dt:
        return "N/A"
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return aware.astimezone(_IST_TZ).strftime("%d %b %Y, %I:%M %p IST")


# Formats integer paise cleanly into INR string without floating-point drift.
def _format_inr_paise(amount_minor: int, currency: str = "INR") -> str:
    amount = (Decimal(int(amount_minor or 0)) / Decimal(100)).quantize(Decimal("0.01"))
    symbol = "₹" if (currency or "INR").upper() == "INR" else f"{(currency or '').upper()} "
    return f"{symbol}{amount:,.2f}"


# Generates a clinical assessment PDF with triage level, findings, and disclaimer.
def generate_medical_report_pdf(
    report_title: str,
    report_id: str,
    report_type: str,
    created_at: datetime,
    patient_name: str,
    patient_email: str,
    urgency_level: str,
    summary: str,
    findings: list[dict[str, Any]],
    red_flags: list[str],
    recommended_next_steps: list[str],
    evidence_sources: list[dict[str, Any]],
    uncertainty_notes: str | None,
    disclaimer: str,
    doctor_name: str | None = None,
    hospital_name: str | None = None,
    reviewed_at: datetime | None = None,
) -> bytes:
    buffer = io.BytesIO()
    short_report_id = _pdf_meta_text((report_id or "")[:8], "report")
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40,
        title=_pdf_meta_text(f"CareVoice Clinical Assessment Report - {short_report_id}", "CareVoice Clinical Assessment Report"),
        author=_PDF_AUTHOR,
        subject="Clinical Assessment Report",
        creator=_PDF_CREATOR,
    )

    styles = getSampleStyleSheet()

    # Custom styles
    primary_color = colors.HexColor("#0284c7")  # Sky 600
    dark_text = colors.HexColor("#0f172a")  # Slate 900
    muted_text = colors.HexColor("#475569")  # Slate 600
    danger_color = colors.HexColor("#dc2626")  # Red 600
    warning_color = colors.HexColor("#d97706")  # Amber 600
    success_color = colors.HexColor("#16a34a")  # Green 600

    title_style = ParagraphStyle(
        "DocTitle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=20,
        leading=24,
        textColor=primary_color,
    )
    subtitle_style = ParagraphStyle(
        "DocSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        textColor=muted_text,
    )
    heading_style = ParagraphStyle(
        "SectionHeading",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=dark_text,
        spaceBefore=10,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "BodyText",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=dark_text,
    )
    disclaimer_style = ParagraphStyle(
        "Disclaimer",
        parent=styles["Normal"],
        fontName="Helvetica-Oblique",
        fontSize=8,
        leading=11,
        textColor=muted_text,
    )

    elements = []

    # Header branding
    elements.append(Paragraph("CareVoice Healthcare AI", title_style))
    elements.append(Paragraph(f"Clinical Assessment Report • {report_title}", subtitle_style))
    elements.append(Spacer(1, 10))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=primary_color, spaceAfter=12))

    # Patient & Metadata Block
    urgency_color = danger_color if urgency_level == "emergency" else (warning_color if urgency_level == "urgent" else success_color)
    meta_data = [
        [
            Paragraph("<b>Patient Name:</b>", body_style),
            Paragraph(patient_name, body_style),
            Paragraph("<b>Report ID:</b>", body_style),
            Paragraph(report_id, body_style),
        ],
        [
            Paragraph("<b>Patient Email:</b>", body_style),
            Paragraph(patient_email, body_style),
            Paragraph("<b>Date Generated:</b>", body_style),
            Paragraph(_format_datetime(created_at), body_style),
        ],
        [
            Paragraph("<b>Report Type:</b>", body_style),
            Paragraph(report_type.replace("_", " ").title(), body_style),
            Paragraph("<b>Clinical Urgency:</b>", body_style),
            Paragraph(f"<font color='{urgency_color.hexval()}'><b>{urgency_level.upper()}</b></font>", body_style),
        ],
    ]
    if doctor_name or hospital_name:
        meta_data.append([
            Paragraph("<b>Assigned Clinician:</b>", body_style),
            Paragraph(doctor_name or "Self-initiated", body_style),
            Paragraph("<b>Hospital/Facility:</b>", body_style),
            Paragraph(hospital_name or "CareVoice Platform", body_style),
        ])

    meta_table = Table(meta_data, colWidths=[110, 150, 110, 160])
    meta_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("PADDING", (0, 0), (-1, -1), 5),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ])
    )
    elements.append(meta_table)
    elements.append(Spacer(1, 12))

    # Summary
    elements.append(Paragraph("Clinical Summary", heading_style))
    elements.append(Paragraph(summary, body_style))
    elements.append(Spacer(1, 10))

    # Red Flags if any
    if red_flags:
        elements.append(Paragraph("<font color='#dc2626'><b>Critical Red Flags Detected:</b></font>", heading_style))
        for flag in red_flags:
            elements.append(Paragraph(f"• <b>{flag}</b>", body_style))
        elements.append(Spacer(1, 10))

    # Findings
    if findings:
        elements.append(Paragraph("Clinical Findings & Observations", heading_style))
        for finding in findings:
            f_title = finding.get("title") or finding.get("name") or "Observation"
            f_desc = finding.get("description") or str(finding)
            elements.append(Paragraph(f"• <b>{f_title}:</b> {f_desc}", body_style))
        elements.append(Spacer(1, 10))

    # Recommendations
    if recommended_next_steps:
        elements.append(Paragraph("Recommended Next Steps", heading_style))
        for step in recommended_next_steps:
            elements.append(Paragraph(f"• {step}", body_style))
        elements.append(Spacer(1, 10))

    # Evidence Sources & Provenance
    if evidence_sources:
        elements.append(Paragraph("Grounded Medical Evidence & Citations", heading_style))
        for src in evidence_sources:
            stitle = src.get("title", "Clinical Reference")
            surl = src.get("source_url") or src.get("url", "")
            sprov = src.get("provenance", "Reviewed Health Source")
            citation_text = f"• <b>{stitle}</b> ({sprov})"
            if surl:
                citation_text += f"<br/>&nbsp;&nbsp;&nbsp;&nbsp;<u>Provenance URL:</u> {surl}"
            elements.append(Paragraph(citation_text, body_style))
        elements.append(Spacer(1, 10))

    # Uncertainty Notes
    if uncertainty_notes:
        elements.append(Paragraph("Diagnostic Uncertainty & Boundary Notes", heading_style))
        elements.append(Paragraph(uncertainty_notes, body_style))
        elements.append(Spacer(1, 10))

    # Review status
    if reviewed_at:
        elements.append(
            Paragraph(
                f"<i>Clinician Review: Completed by {doctor_name or 'Authorized Doctor'} on {_format_datetime(reviewed_at)}</i>",
                body_style,
            )
        )
        elements.append(Spacer(1, 10))

    # Disclaimer Box
    elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cbd5e1"), spaceAfter=8))
    disc_data = [[Paragraph(f"<b>LEGAL & CLINICAL DISCLAIMER:</b> {disclaimer}", disclaimer_style)]]
    disc_table = Table(disc_data, colWidths=[530])
    disc_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fef2f2")),
            ("PADDING", (0, 0), (-1, -1), 6),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#fecaca")),
        ])
    )
    elements.append(disc_table)

    doc.build(elements)
    return buffer.getvalue()



# Generates an official prescription PDF with medication schedule and doctor sign-off.
def generate_prescription_pdf(
    prescription_number: str,
    created_at: datetime,
    patient_name: str,
    patient_email: str,
    patient_age: int | None,
    patient_gender: str | None,
    doctor_name: str,
    doctor_specialty: str,
    doctor_qualifications: str,
    hospital_name: str | None,
    hospital_address: str | None,
    diagnosis: str | None,
    notes: str | None,
    allergy_warnings: list[str],
    items: list[dict[str, Any]],
    is_finalized: bool,
    finalized_at: datetime | None = None,
) -> bytes:
    buffer = io.BytesIO()
    rx_ref = _pdf_meta_text(prescription_number, "RX")
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40,
        title=_pdf_meta_text(f"CareVoice Prescription - {rx_ref}", "CareVoice Prescription"),
        author=_PDF_AUTHOR,
        subject="Digital Prescription",
        creator=_PDF_CREATOR,
    )

    styles = getSampleStyleSheet()

    primary_color = colors.HexColor("#0d9488")  # Teal 600
    dark_text = colors.HexColor("#0f172a")
    muted_text = colors.HexColor("#475569")
    danger_color = colors.HexColor("#dc2626")

    hosp_style = ParagraphStyle(
        "HospName",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=15,
        leading=18,
        textColor=primary_color,
    )
    doc_style = ParagraphStyle(
        "DocName",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=15,
        textColor=dark_text,
    )
    meta_style = ParagraphStyle(
        "MetaText",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor=muted_text,
    )
    body_style = ParagraphStyle(
        "PrescBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=dark_text,
    )
    rx_symbol_style = ParagraphStyle(
        "RxSymbol",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=24,
        leading=26,
        textColor=primary_color,
    )

    elements = []

    # Header: Hospital & Doctor
    header_data = [
        [
            Paragraph(hospital_name or "CareVoice Clinical Network", hosp_style),
            Paragraph(f"<b>{doctor_name}</b>", doc_style),
        ],
        [
            Paragraph(hospital_address or "Authorized Healthcare Provider Facility", meta_style),
            Paragraph(f"{doctor_specialty} • {doctor_qualifications or 'Registered Medical Practitioner'}", meta_style),
        ],
    ]
    h_table = Table(header_data, colWidths=[310, 220])
    h_table.setStyle(
        TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("PADDING", (0, 0), (-1, -1), 2),
        ])
    )
    elements.append(h_table)
    elements.append(Spacer(1, 8))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=primary_color, spaceAfter=10))

    # Prescription metadata & Patient info
    patient_details_str = f"<b>{patient_name}</b>"
    if patient_age:
        patient_details_str += f" | Age: {patient_age}"
    if patient_gender:
        patient_details_str += f" | Gender: {patient_gender.capitalize()}"

    patient_table_data = [
        [
            Paragraph("<b>Patient:</b>", body_style),
            Paragraph(patient_details_str, body_style),
            Paragraph("<b>Rx No:</b>", body_style),
            Paragraph(f"<b>{prescription_number}</b>", body_style),
        ],
        [
            Paragraph("<b>Email:</b>", body_style),
            Paragraph(patient_email, body_style),
            Paragraph("<b>Date:</b>", body_style),
            Paragraph(_format_datetime(finalized_at or created_at), body_style),
        ],
    ]
    if diagnosis:
        patient_table_data.append([
            Paragraph("<b>Diagnosis:</b>", body_style),
            Paragraph(f"<b>{diagnosis}</b>", body_style),
            Paragraph("<b>Status:</b>", body_style),
            Paragraph(
                "<font color='#16a34a'><b>FINALIZED / SIGNED</b></font>" if is_finalized else "<font color='#d97706'><b>DRAFT</b></font>",
                body_style,
            ),
        ])

    p_table = Table(patient_table_data, colWidths=[60, 250, 60, 160])
    p_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("PADDING", (0, 0), (-1, -1), 4),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ])
    )
    elements.append(p_table)
    elements.append(Spacer(1, 10))

    # Allergy warnings if present
    if allergy_warnings:
        warn_data = [[
            Paragraph(
                f"<font color='#dc2626'><b>ALLERGY WARNINGS CHECKED:</b> {', '.join(allergy_warnings)}</font>",
                body_style,
            )
        ]]
        w_table = Table(warn_data, colWidths=[530])
        w_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fef2f2")),
                ("PADDING", (0, 0), (-1, -1), 4),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#fecaca")),
            ])
        )
        elements.append(w_table)
        elements.append(Spacer(1, 8))

    # Rx Symbol
    elements.append(Paragraph("℞", rx_symbol_style))
    elements.append(Spacer(1, 4))

    # Medication Table
    med_headers = [
        Paragraph("<b>#</b>", body_style),
        Paragraph("<b>Medication & Strength</b>", body_style),
        Paragraph("<b>Form / Route</b>", body_style),
        Paragraph("<b>Frequency</b>", body_style),
        Paragraph("<b>Duration</b>", body_style),
        Paragraph("<b>Instructions</b>", body_style),
    ]
    med_rows = [med_headers]

    for idx, item in enumerate(items, 1):
        m_name = item.get("medication_name", "Medication")
        m_str = item.get("strength")
        name_cell = f"<b>{m_name}</b>" + (f" ({m_str})" if m_str else "")
        med_rows.append([
            Paragraph(str(idx), body_style),
            Paragraph(name_cell, body_style),
            Paragraph(f"{item.get('dosage_form', 'tab').capitalize()} / {item.get('route', 'oral')}", body_style),
            Paragraph(item.get("frequency", "1-0-1"), body_style),
            Paragraph(item.get("duration", "5 days"), body_style),
            Paragraph(item.get("instructions", "As directed"), body_style),
        ])

    med_table = Table(med_rows, colWidths=[25, 140, 85, 100, 65, 115])
    med_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
            ("PADDING", (0, 0), (-1, -1), 5),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ])
    )
    elements.append(med_table)
    elements.append(Spacer(1, 12))

    # Notes / Clinical Instructions
    if notes:
        elements.append(Paragraph("<b>Clinician Advice & Notes:</b>", body_style))
        elements.append(Paragraph(notes, body_style))
        elements.append(Spacer(1, 14))

    # Signature Block
    elements.append(Spacer(1, 15))
    sig_data = [
        [
            "",
            Paragraph("<b>Electronically Signed By:</b>", body_style),
        ],
        [
            "",
            Paragraph(f"<b>{doctor_name}</b><br/>{doctor_specialty}<br/>Date: {_format_datetime(finalized_at or created_at)}", meta_style),
        ],
    ]
    sig_table = Table(sig_data, colWidths=[330, 200])
    sig_table.setStyle(
        TableStyle([
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("LINEABOVE", (1, 0), (1, 0), 1, colors.HexColor("#0f172a")),
            ("PADDING", (0, 0), (-1, -1), 2),
        ])
    )
    elements.append(sig_table)
    elements.append(Spacer(1, 10))

    # Footer note
    elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cbd5e1"), spaceAfter=6))
    elements.append(
        Paragraph(
            "This digital prescription is generated via CareVoice Clinical Records. "
            "Valid under relevant Telemedicine Practice Guidelines when finalized by an authorized licensed practitioner.",
            meta_style,
        )
    )

    doc.build(elements)
    return buffer.getvalue()



# Generates a clinical consultation note PDF structured in SOAP note format.
def generate_clinical_note_pdf(
    note_id: int,
    note_type: str,
    status: str,
    is_ai_draft: bool,
    created_at: datetime,
    finalized_at: datetime | None,
    patient_name: str,
    patient_email: str,
    patient_age: int | None,
    patient_gender: str | None,
    doctor_name: str,
    doctor_specialty: str,
    doctor_qualifications: str,
    hospital_name: str | None,
    hospital_address: str | None,
    chief_complaint: str | None,
    history_of_present_illness: str | None,
    examination_findings: str | None,
    assessment: str | None,
    plan: str | None,
    follow_up_instructions: str | None,
    appointment_date: datetime | None = None,
) -> bytes:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40,
        title=f"CareVoice Clinical Note - NOTE-{note_id:06d}",
        author=_PDF_AUTHOR,
        subject="Clinical Consultation Note",
        creator=_PDF_CREATOR,
    )
    styles = getSampleStyleSheet()

    primary_color = colors.HexColor("#0d9488")  # Teal 600
    dark_text = colors.HexColor("#0f172a")
    muted_text = colors.HexColor("#475569")
    amber_color = colors.HexColor("#d97706")
    badge_bg = colors.HexColor("#fef3c7") if is_ai_draft else colors.HexColor("#ccfbf1")

    hosp_style = ParagraphStyle(
        "NoteHospName",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=15,
        leading=18,
        textColor=primary_color,
    )
    doc_style = ParagraphStyle(
        "NoteDocName",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=15,
        textColor=dark_text,
    )
    meta_style = ParagraphStyle(
        "NoteMetaText",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor=muted_text,
    )
    sec_style = ParagraphStyle(
        "NoteSecHeading",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=15,
        textColor=dark_text,
        spaceBefore=8,
        spaceAfter=3,
    )
    body_style = ParagraphStyle(
        "NoteBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=dark_text,
    )

    elements = []

    # Header: Hospital & Doctor
    header_data = [
        [
            Paragraph(hospital_name or "CareVoice Clinical Network", hosp_style),
            Paragraph(f"<b>{doctor_name}</b>", doc_style),
        ],
        [
            Paragraph(hospital_address or "Authorized Healthcare Provider Facility", meta_style),
            Paragraph(f"{doctor_specialty} • {doctor_qualifications or 'Registered Medical Practitioner'}", meta_style),
        ],
    ]
    h_table = Table(header_data, colWidths=[310, 220])
    h_table.setStyle(
        TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("PADDING", (0, 0), (-1, -1), 2),
        ])
    )
    elements.append(h_table)
    elements.append(Spacer(1, 8))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=primary_color, spaceAfter=8))

    # Note Title and Status Badge
    type_display = note_type.replace("_", " ").title()
    status_label = "FINALIZED & ELECTRONICALLY SIGNED" if status == "finalized" else "CLINICAL DRAFT - NOT SIGNED"
    if is_ai_draft and status != "finalized":
        status_label = "AI-ASSISTED CLINICAL DRAFT (PENDING CLINICIAN REVIEW)"

    banner_data = [
        [
            Paragraph(f"<b>CLINICAL DOCUMENTATION — {type_display.upper()}</b>", ParagraphStyle("TitleB", fontName="Helvetica-Bold", fontSize=13, textColor=dark_text)),
            Paragraph(f"<b>{status_label}</b>", ParagraphStyle("BadgeB", fontName="Helvetica-Bold", fontSize=8, textColor=primary_color if status == "finalized" else amber_color, alignment=2)),
        ]
    ]
    banner_table = Table(banner_data, colWidths=[330, 200])
    banner_table.setStyle(
        TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("BACKGROUND", (0, 0), (-1, -1), badge_bg),
            ("PADDING", (0, 0), (-1, -1), 6),
        ])
    )
    elements.append(banner_table)
    elements.append(Spacer(1, 8))

    # Patient & Encounter details
    patient_details_str = f"<b>{patient_name}</b>"
    if patient_age:
        patient_details_str += f" | Age: {patient_age}"
    if patient_gender:
        patient_details_str += f" | Gender: {patient_gender.capitalize()}"

    enc_date_str = _format_datetime(appointment_date or created_at)
    patient_table_data = [
        [
            Paragraph("<b>Patient:</b>", body_style),
            Paragraph(patient_details_str, body_style),
            Paragraph("<b>Note ID:</b>", body_style),
            Paragraph(f"NOTE-{note_id:06d}", body_style),
        ],
        [
            Paragraph("<b>Email:</b>", body_style),
            Paragraph(patient_email, body_style),
            Paragraph("<b>Date & Time:</b>", body_style),
            Paragraph(enc_date_str, body_style),
        ],
    ]
    p_table = Table(patient_table_data, colWidths=[65, 230, 85, 150])
    p_table.setStyle(
        TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("PADDING", (0, 0), (-1, -1), 3),
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ])
    )
    elements.append(p_table)
    elements.append(Spacer(1, 10))

    # Clinical Sections (SOAP style)
    sections = [
        ("Chief Complaint", chief_complaint),
        ("History of Present Illness (HPI)", history_of_present_illness),
        ("Examination Findings / Vitals", examination_findings),
        ("Clinical Assessment & Diagnosis", assessment),
        ("Treatment Plan & Medical Orders", plan),
        ("Follow-up Instructions & Warning Signs", follow_up_instructions),
    ]

    for title, content in sections:
        if content:
            elements.append(Paragraph(title, sec_style))
            elements.append(Paragraph(content, body_style))
            elements.append(Spacer(1, 6))

    # Clinician Signature / Sign-off block
    elements.append(Spacer(1, 15))
    if status == "finalized":
        sig_data = [
            [
                "",
                Paragraph("<b>Electronically Signed By:</b>", body_style),
            ],
            [
                "",
                Paragraph(f"<b>{doctor_name}</b><br/>{doctor_specialty}<br/>Verified at: {_format_datetime(finalized_at or created_at)}", meta_style),
            ],
        ]
    else:
        sig_data = [
            [
                "",
                Paragraph("<b>Draft Status:</b>", body_style),
            ],
            [
                "",
                Paragraph("Unsigned Draft Document — For review and clinical evaluation only.", meta_style),
            ],
        ]

    sig_table = Table(sig_data, colWidths=[330, 200])
    sig_table.setStyle(
        TableStyle([
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("LINEABOVE", (1, 0), (1, 0), 1, primary_color if status == "finalized" else amber_color),
            ("PADDING", (0, 0), (-1, -1), 2),
        ])
    )
    elements.append(sig_table)
    elements.append(Spacer(1, 8))

    # Footer Disclaimer
    elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cbd5e1"), spaceAfter=6))
    elements.append(
        Paragraph(
            "Confidential Medical Record. This document contains protected health information (PHI) "
            "maintained under applicable clinical governance and data confidentiality regulations.",
            meta_style,
        )
    )

    doc.build(elements)
    return buffer.getvalue()



# Generates a comprehensive longitudinal patient health passport summary PDF.
def generate_patient_health_summary_pdf(
    patient_name: str,
    patient_email: str,
    patient_age: int | None,
    patient_gender: str | None,
    allergies: list[dict[str, Any]],
    recent_assessments: list[dict[str, Any]],
    recent_prescriptions: list[dict[str, Any]],
    recent_notes: list[dict[str, Any]],
    upcoming_appointments: list[dict[str, Any]],
    generated_at: datetime | None = None,
    patient_id: int | str | None = None,
) -> bytes:
    buffer = io.BytesIO()
    passport_title = (
        _pdf_meta_text(f"CareVoice Health Passport - Patient {patient_id}", "CareVoice Health Passport")
        if patient_id is not None
        else "CareVoice Health Passport"
    )
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40,
        title=passport_title,
        author=_PDF_AUTHOR,
        subject="Health Passport",
        creator=_PDF_CREATOR,
    )
    styles = getSampleStyleSheet()

    primary_color = colors.HexColor("#0d9488")
    dark_text = colors.HexColor("#0f172a")
    muted_text = colors.HexColor("#475569")
    danger_color = colors.HexColor("#dc2626")

    title_style = ParagraphStyle(
        "SummTitle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=primary_color,
    )
    sec_style = ParagraphStyle(
        "SummSec",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=14,
        textColor=dark_text,
        spaceBefore=10,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "SummBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=dark_text,
    )
    meta_style = ParagraphStyle(
        "SummMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=11,
        textColor=muted_text,
    )

    elements = []

    # Title & Header
    header_data = [
        [
            Paragraph("CareVoice Health", title_style),
            Paragraph("<b>COMPREHENSIVE PATIENT HEALTH SUMMARY</b>", ParagraphStyle("SubH", fontName="Helvetica-Bold", fontSize=10, textColor=dark_text, alignment=2)),
        ],
        [
            Paragraph("Digital Patient Health Passport", meta_style),
            Paragraph(f"Generated: {_format_datetime(generated_at or datetime.now())}", ParagraphStyle("SubM", fontName="Helvetica", fontSize=8, textColor=muted_text, alignment=2)),
        ],
    ]
    h_table = Table(header_data, colWidths=[260, 270])
    elements.append(h_table)
    elements.append(Spacer(1, 6))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=primary_color, spaceAfter=8))

    # Patient Identification
    demo_str = f"<b>Name:</b> {patient_name}  |  <b>Email:</b> {patient_email}"
    if patient_age:
        demo_str += f"  |  <b>Age:</b> {patient_age}"
    if patient_gender:
        demo_str += f"  |  <b>Gender:</b> {patient_gender.capitalize()}"

    p_table = Table([[Paragraph(demo_str, body_style)]], colWidths=[530])
    p_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f0fdfa")),
            ("PADDING", (0, 0), (-1, -1), 6),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#99f6e4")),
        ])
    )
    elements.append(p_table)
    elements.append(Spacer(1, 8))

    # 1. Allergies & Adverse Reactions
    elements.append(Paragraph("1. Recorded Allergies & Adverse Reactions", sec_style))
    if allergies:
        alg_rows = [[Paragraph("<b>Allergen / Condition</b>", body_style), Paragraph("<b>Severity</b>", body_style), Paragraph("<b>Reaction Notes</b>", body_style)]]
        for a in allergies:
            alg_rows.append([
                Paragraph(f"<font color='{danger_color}'><b>{a.get('allergen_or_condition', 'Allergy')}</b></font>", body_style),
                Paragraph(a.get("severity", "moderate").upper(), body_style),
                Paragraph(a.get("reaction_description") or "Documented in health record", body_style),
            ])
        alg_table = Table(alg_rows, colWidths=[180, 100, 250])
        alg_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#fef2f2")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#fecaca")),
                ("PADDING", (0, 0), (-1, -1), 4),
            ])
        )
        elements.append(alg_table)
    else:
        elements.append(Paragraph("<i>No active drug or food allergies on record.</i>", body_style))
    elements.append(Spacer(1, 8))

    # 2. Recent Active Prescriptions
    elements.append(Paragraph("2. Recent Prescriptions & Medications", sec_style))
    if recent_prescriptions:
        rx_rows = [[Paragraph("<b>Rx #</b>", body_style), Paragraph("<b>Diagnosis / Condition</b>", body_style), Paragraph("<b>Prescribed Meds</b>", body_style), Paragraph("<b>Date</b>", body_style)]]
        for rx in recent_prescriptions:
            med_list = ", ".join([it.get("medication_name", "") for it in rx.get("items", [])]) or "Standard protocol"
            rx_rows.append([
                Paragraph(rx.get("prescription_number", "RX"), body_style),
                Paragraph(rx.get("diagnosis") or "Clinical assessment", body_style),
                Paragraph(med_list, body_style),
                Paragraph(_format_datetime(rx.get("created_at")), meta_style),
            ])
        rx_table = Table(rx_rows, colWidths=[95, 145, 190, 100])
        rx_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f8fafc")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                ("PADDING", (0, 0), (-1, -1), 4),
            ])
        )
        elements.append(rx_table)
    else:
        elements.append(Paragraph("<i>No active prescriptions on record.</i>", body_style))
    elements.append(Spacer(1, 8))

    # 3. Recent AI Triage & Clinical Assessments
    elements.append(Paragraph("3. Recent AI Symptom Assessments & Triage History", sec_style))
    if recent_assessments:
        rep_rows = [[Paragraph("<b>Assessment Title</b>", body_style), Paragraph("<b>Urgency Level</b>", body_style), Paragraph("<b>Summary & Recommended Next Steps</b>", body_style)]]
        for r in recent_assessments:
            rep_rows.append([
                Paragraph(f"<b>{r.get('title', 'Health Assessment')}</b>", body_style),
                Paragraph(r.get("urgency_level", "routine").upper(), body_style),
                Paragraph(r.get("summary") or "Triage complete.", body_style),
            ])
        rep_table = Table(rep_rows, colWidths=[150, 90, 290])
        rep_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f8fafc")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                ("PADDING", (0, 0), (-1, -1), 4),
            ])
        )
        elements.append(rep_table)
    else:
        elements.append(Paragraph("<i>No AI assessments recorded.</i>", body_style))
    elements.append(Spacer(1, 8))

    # 4. Upcoming Consultations & Review Dates
    elements.append(Paragraph("4. Scheduled Appointments & Review Encounters", sec_style))
    if upcoming_appointments:
        app_rows = [[Paragraph("<b>Doctor / Specialist</b>", body_style), Paragraph("<b>Specialty</b>", body_style), Paragraph("<b>Scheduled For</b>", body_style), Paragraph("<b>Type</b>", body_style)]]
        for a in upcoming_appointments:
            app_rows.append([
                Paragraph(a.get("doctor_name", "Doctor"), body_style),
                Paragraph(a.get("specialty", "General"), body_style),
                Paragraph(_format_datetime(a.get("scheduled_for")), body_style),
                Paragraph(a.get("consultation_type", "in_person").replace("_", " ").title(), body_style),
            ])
        app_table = Table(app_rows, colWidths=[150, 130, 150, 100])
        app_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f8fafc")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                ("PADDING", (0, 0), (-1, -1), 4),
            ])
        )
        elements.append(app_table)
    else:
        elements.append(Paragraph("<i>No upcoming appointments currently scheduled.</i>", body_style))
    elements.append(Spacer(1, 12))

    # Footer Disclaimer
    elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cbd5e1"), spaceAfter=6))
    elements.append(
        Paragraph(
            "<b>Clinical Notice:</b> This summary is compiled from CareVoice patient records. "
            "AI assessments are informational and not a substitute for clinical diagnosis. "
            "For medical emergencies, dial 112 or 108 immediately.",
            meta_style,
        )
    )

    doc.build(elements)
    return buffer.getvalue()



# Generates an appointment confirmation booking slip PDF with facility instructions.
def generate_appointment_confirmation_pdf(
    appointment_id: int,
    scheduled_for: datetime,
    duration_minutes: int,
    consultation_type: str,
    status: str,
    doctor_name: str,
    doctor_specialty: str,
    hospital_name: str | None,
    hospital_address: str | None,
    patient_name: str,
    patient_email: str,
    created_at: datetime | None = None,
    notes: str | None = None,
) -> bytes:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40,
        title=f"CareVoice Appointment Confirmation - #{appointment_id:06d}",
        author=_PDF_AUTHOR,
        subject="Appointment Confirmation Slip",
        creator=_PDF_CREATOR,
    )
    styles = getSampleStyleSheet()

    primary_color = colors.HexColor("#0d9488")
    dark_text = colors.HexColor("#0f172a")
    muted_text = colors.HexColor("#475569")

    title_style = ParagraphStyle(
        "ApptTitle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=primary_color,
    )
    body_style = ParagraphStyle(
        "ApptBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=dark_text,
    )
    meta_style = ParagraphStyle(
        "ApptMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=11,
        textColor=muted_text,
    )

    elements = []

    # Header
    header_data = [
        [
            Paragraph("CareVoice Health", title_style),
            Paragraph("<b>APPOINTMENT CONFIRMATION SLIP</b>", ParagraphStyle("SubH", fontName="Helvetica-Bold", fontSize=11, textColor=dark_text, alignment=2)),
        ],
        [
            Paragraph(hospital_name or "CareVoice Clinical Network", meta_style),
            Paragraph(f"Booking Ref: #{appointment_id:06d}", ParagraphStyle("SubM", fontName="Helvetica-Bold", fontSize=9, textColor=primary_color, alignment=2)),
        ],
    ]
    h_table = Table(header_data, colWidths=[260, 270])
    elements.append(h_table)
    elements.append(Spacer(1, 8))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=primary_color, spaceAfter=10))

    # Details Grid
    details_data = [
        [Paragraph("<b>Status:</b>", body_style), Paragraph(f"<b>{status.upper()}</b>", body_style)],
        [Paragraph("<b>Scheduled For:</b>", body_style), Paragraph(f"<b>{_format_datetime(scheduled_for)}</b> ({duration_minutes} minutes)", body_style)],
        [Paragraph("<b>Consultation Mode:</b>", body_style), Paragraph(consultation_type.replace("_", " ").title(), body_style)],
        [Paragraph("<b>Doctor / Clinician:</b>", body_style), Paragraph(f"<b>{doctor_name}</b> ({doctor_specialty})", body_style)],
        [Paragraph("<b>Facility / Address:</b>", body_style), Paragraph(f"{hospital_name or 'CareVoice Clinic'}<br/>{hospital_address or 'Authorized Medical Centre'}", body_style)],
        [Paragraph("<b>Patient Name:</b>", body_style), Paragraph(f"<b>{patient_name}</b>", body_style)],
        [Paragraph("<b>Patient Email:</b>", body_style), Paragraph(patient_email, body_style)],
    ]
    if notes:
        details_data.append([Paragraph("<b>Instructions:</b>", body_style), Paragraph(notes, body_style)])

    d_table = Table(details_data, colWidths=[140, 390])
    d_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
            ("PADDING", (0, 0), (-1, -1), 6),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ])
    )
    elements.append(d_table)
    elements.append(Spacer(1, 14))

    # Patient Instructions
    elements.append(Paragraph("<b>Important Guidelines for your Visit:</b>", body_style))
    elements.append(Paragraph("• Please arrive 15 minutes before your scheduled appointment time.", body_style))
    elements.append(Paragraph("• Bring any relevant prior medical records, lab reports, and medication lists.", body_style))
    elements.append(Paragraph("• For online video consultations, ensure a stable internet connection in a quiet space.", body_style))
    elements.append(Paragraph("• If you need to reschedule or cancel, please do so at least 2 hours in advance.", body_style))
    elements.append(Spacer(1, 12))

    # Footer
    elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cbd5e1"), spaceAfter=6))
    elements.append(
        Paragraph(
            "CareVoice Digital Healthcare Platform. For appointment support or queries, contact your healthcare provider.",
            meta_style,
        )
    )

    doc.build(elements)
    return buffer.getvalue()



# Generates an itemized healthcare invoice PDF with billing and provider details.
def generate_invoice_pdf(
    invoice_number: str,
    created_at: datetime,
    patient_name: str,
    patient_email: str,
    hospital_name: str | None,
    hospital_address: str | None,
    description: str,
    amount_minor: int,
    currency: str,
    status: str,
    paid_at: datetime | None = None,
    appointment_reference: str | None = None,
    doctor_name: str | None = None,
) -> bytes:
    buffer = io.BytesIO()
    inv_ref = _pdf_meta_text(invoice_number, "invoice")
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40,
        title=_pdf_meta_text(f"CareVoice Invoice - {inv_ref}", "CareVoice Invoice"),
        author=_PDF_AUTHOR,
        subject="Billing Invoice",
        creator=_PDF_CREATOR,
    )
    styles = getSampleStyleSheet()

    primary_color = colors.HexColor("#0d9488")
    dark_text = colors.HexColor("#0f172a")
    muted_text = colors.HexColor("#475569")
    status_color = colors.HexColor("#16a34a") if status == "paid" else colors.HexColor("#ea580c")

    title_style = ParagraphStyle(
        "InvTitle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=20,
        leading=24,
        textColor=primary_color,
    )
    body_style = ParagraphStyle(
        "InvBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=dark_text,
    )
    meta_style = ParagraphStyle(
        "InvMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=11,
        textColor=muted_text,
    )

    elements = []

    # Header
    header_data = [
        [
            Paragraph("CareVoice Health", title_style),
            Paragraph("<b>TAX INVOICE</b>", ParagraphStyle("SubH", fontName="Helvetica-Bold", fontSize=14, textColor=dark_text, alignment=2)),
        ],
        [
            Paragraph(f"{hospital_name or 'CareVoice Clinical Network'}<br/>{hospital_address or 'Healthcare Provider Facility'}", meta_style),
            Paragraph(f"<b>Invoice #: {invoice_number}</b><br/>Date: {_format_datetime(created_at)}<br/>Status: <font color='{status_color}'><b>{status.upper()}</b></font>", ParagraphStyle("SubM", fontName="Helvetica", fontSize=9, leading=12, alignment=2)),
        ],
    ]
    h_table = Table(header_data, colWidths=[280, 250])
    elements.append(h_table)
    elements.append(Spacer(1, 8))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=primary_color, spaceAfter=10))

    # Billed to
    bill_data = [
        [Paragraph("<b>Billed To:</b>", body_style), Paragraph("<b>Healthcare Facility:</b>", body_style)],
        [
            Paragraph(f"<b>{patient_name}</b><br/>Email: {patient_email}", body_style),
            Paragraph(f"<b>{hospital_name or 'CareVoice Health Network'}</b><br/>{hospital_address or 'Authorized Clinical Network'}", body_style),
        ],
    ]
    b_table = Table(bill_data, colWidths=[265, 265])
    b_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("PADDING", (0, 0), (-1, -1), 5),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ])
    )
    elements.append(b_table)
    elements.append(Spacer(1, 12))

    # Line Items Table
    amount_major = amount_minor / 100.0
    item_rows = [
        [Paragraph("<b>#</b>", body_style), Paragraph("<b>Service Description</b>", body_style), Paragraph("<b>Clinician / Reference</b>", body_style), Paragraph("<b>Amount (INR)</b>", ParagraphStyle("RAlign", parent=body_style, alignment=2))],
        [
            Paragraph("1", body_style),
            Paragraph(description, body_style),
            Paragraph(f"{doctor_name or 'Clinical Service'}" + (f" (Ref #{appointment_reference})" if appointment_reference else ""), body_style),
            Paragraph(f"₹{amount_major:,.2f}", ParagraphStyle("RAlign", parent=body_style, alignment=2)),
        ],
        [
            "",
            "",
            Paragraph("<b>Total Due:</b>", ParagraphStyle("TotB", parent=body_style, alignment=2)),
            Paragraph(f"<b>₹{amount_major:,.2f}</b>", ParagraphStyle("TotVal", fontName="Helvetica-Bold", fontSize=10, textColor=primary_color, alignment=2)),
        ],
    ]
    it_table = Table(item_rows, colWidths=[30, 240, 140, 120])
    it_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
            ("GRID", (0, 0), (-1, -2), 0.5, colors.HexColor("#cbd5e1")),
            ("LINEABOVE", (2, 2), (-1, 2), 1, primary_color),
            ("PADDING", (0, 0), (-1, -1), 5),
        ])
    )
    elements.append(it_table)
    elements.append(Spacer(1, 14))

    # Status / Payment Notice
    if status == "paid":
        elements.append(Paragraph(f"<b>Payment Received:</b> This invoice was paid on {_format_datetime(paid_at)}.", body_style))
    else:
        elements.append(Paragraph("<b>Payment Terms:</b> Payment is due upon receipt. Pay online via CareVoice Billing Portal using UPI, Card, or Net Banking.", body_style))
    elements.append(Spacer(1, 14))

    # Footer
    elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cbd5e1"), spaceAfter=6))
    elements.append(
        Paragraph(
            "This is a system-generated Tax Invoice issued through CareVoice Health. Subject to applicable healthcare GST exemptions where provided under law.",
            meta_style,
        )
    )

    doc.build(elements)
    return buffer.getvalue()



# Generates an official payment & refund receipt PDF with IST timestamps, metadata, and demo/test watermark.
def generate_payment_receipt_pdf(
    receipt_number: str,
    transaction_id: str,
    invoice_number: str,
    payment_date: datetime,
    amount_minor: int,
    currency: str,
    patient_name: str,
    patient_email: str,
    hospital_name: str | None,
    hospital_address: str | None,
    description: str,
    payment_method: str = "Razorpay Online",
    is_demo: bool = False,
    appointment_reference: str | None = None,
    doctor_name: str | None = None,
    receipt_status: str = "paid",
    refunds: list[dict[str, Any]] | None = None,
    refunded_amount_minor: int = 0,
    mode_label: str | None = None,
    receipt_title: str | None = None,
) -> bytes:
    buffer = io.BytesIO()
    receipt_ref = _pdf_meta_text(receipt_number or invoice_number, "receipt")
    resolved_title = _pdf_meta_text(
        receipt_title or f"CareVoice Payment Receipt - {invoice_number or receipt_ref}",
        "CareVoice Payment Receipt",
    )
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40,
        title=resolved_title,
        author=_PDF_AUTHOR,
        subject="Payment Receipt",
        creator=_PDF_CREATOR,
    )
    styles = getSampleStyleSheet()

    primary_color = colors.HexColor("#0d9488")
    dark_text = colors.HexColor("#0f172a")
    muted_text = colors.HexColor("#475569")
    success_color = colors.HexColor("#16a34a")
    amber_color = colors.HexColor("#d97706")
    slate_refund_color = colors.HexColor("#0369a1")

    normalized_status = (receipt_status or "paid").strip().lower()
    if normalized_status == "refunded":
        status_display = "REFUNDED"
        status_hex = "#0369a1"
        header_heading = "PAYMENT & REFUND RECEIPT"
        header_color = slate_refund_color
    elif normalized_status == "partially_refunded":
        status_display = "PARTIALLY REFUNDED"
        status_hex = "#d97706"
        header_heading = "PAYMENT & REFUND RECEIPT"
        header_color = amber_color
    else:
        status_display = "PAID & VERIFIED"
        status_hex = "#16a34a"
        header_heading = "OFFICIAL PAYMENT RECEIPT"
        header_color = success_color

    watermark_text = mode_label or ("TEST / DEMO MODE" if is_demo else None)

    def _draw_watermark(canvas, _doc):
        if not watermark_text:
            return
        canvas.saveState()
        canvas.setFont("Helvetica-Bold", 44)
        canvas.setFillColor(colors.Color(0.85, 0.47, 0.02, alpha=0.10))
        canvas.translate(letter[0] / 2, letter[1] / 2)
        canvas.rotate(35)
        canvas.drawCentredString(0, 0, watermark_text)
        canvas.restoreState()

    title_style = ParagraphStyle(
        "RecTitle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=20,
        leading=24,
        textColor=primary_color,
    )
    body_style = ParagraphStyle(
        "RecBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=dark_text,
    )
    meta_style = ParagraphStyle(
        "RecMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=11,
        textColor=muted_text,
    )

    elements = []

    # Header
    header_data = [
        [
            Paragraph("CareVoice Health", title_style),
            Paragraph(f"<b>{header_heading}</b>", ParagraphStyle("SubH", fontName="Helvetica-Bold", fontSize=13, textColor=header_color, alignment=2)),
        ],
        [
            Paragraph(f"{hospital_name or 'CareVoice Clinical Network'}<br/>{hospital_address or 'Authorized Healthcare Provider Facility'}", meta_style),
            Paragraph(
                f"<b>Receipt #: {receipt_number}</b><br/>"
                f"Payment Ref: <code>{transaction_id}</code><br/>"
                f"Paid: {_format_ist_datetime(payment_date)}",
                ParagraphStyle("SubM", fontName="Helvetica", fontSize=8, leading=11, alignment=2),
            ),
        ],
    ]
    h_table = Table(header_data, colWidths=[280, 250])
    elements.append(h_table)
    elements.append(Spacer(1, 8))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=primary_color, spaceAfter=8))

    # Non-live settlement banner
    if watermark_text:
        demo_banner = Table(
            [[Paragraph(
                f"<b>{watermark_text} — SIMULATED / TEST SETTLEMENT (NOT A REAL FINANCIAL CHARGE)</b>",
                ParagraphStyle("DemoB", fontName="Helvetica-Bold", fontSize=8.5, textColor=amber_color, alignment=1),
            )]],
            colWidths=[530],
        )
        demo_banner.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fef3c7")),
                ("PADDING", (0, 0), (-1, -1), 5),
                ("BOX", (0, 0), (-1, -1), 1, amber_color),
            ])
        )
        elements.append(demo_banner)
        elements.append(Spacer(1, 8))

    # Exact paise-to-INR breakdown
    total_paid_int = int(amount_minor or 0)
    refunded_int = max(0, min(total_paid_int, int(refunded_amount_minor or 0)))
    net_settled_int = total_paid_int - refunded_int

    rec_details = [
        [Paragraph("<b>Payer Name:</b>", body_style), Paragraph(f"<b>{patient_name}</b>", body_style)],
        [Paragraph("<b>Payer Email:</b>", body_style), Paragraph(patient_email, body_style)],
        [Paragraph("<b>Invoice Number:</b>", body_style), Paragraph(invoice_number, body_style)],
        [Paragraph("<b>Service Description:</b>", body_style), Paragraph(description, body_style)],
        [Paragraph("<b>Attending Clinician:</b>", body_style), Paragraph(doctor_name or "Clinical Consultation", body_style)],
    ]
    if appointment_reference:
        rec_details.append([Paragraph("<b>Appointment Reference:</b>", body_style), Paragraph(f"#{appointment_reference}", body_style)])
    rec_details.extend([
        [Paragraph("<b>Payment Gateway / Method:</b>", body_style), Paragraph(f"{payment_method}" + (f" ({watermark_text})" if watermark_text else " (Verified)"), body_style)],
        [Paragraph("<b>Receipt Status:</b>", body_style), Paragraph(f"<font color='{status_hex}'><b>{status_display}</b></font>", body_style)],
        [Paragraph("<b>Original Amount Paid:</b>", body_style), Paragraph(f"<b>{_format_inr_paise(total_paid_int, currency)} {currency}</b>", body_style)],
    ])
    if refunded_int > 0 or normalized_status in {"refunded", "partially_refunded"}:
        rec_details.append([
            Paragraph("<b>Total Refunded:</b>", body_style),
            Paragraph(f"<font color='#0369a1'><b>-{_format_inr_paise(refunded_int, currency)} {currency}</b></font>", body_style),
        ])
    rec_details.append([
        Paragraph("<b>Net Settled Amount:</b>", ParagraphStyle("AmtH", fontName="Helvetica-Bold", fontSize=11, textColor=dark_text)),
        Paragraph(f"<b>{_format_inr_paise(net_settled_int, currency)} {currency}</b>", ParagraphStyle("AmtVal", fontName="Helvetica-Bold", fontSize=13, textColor=primary_color)),
    ])

    r_table = Table(rec_details, colWidths=[165, 365])
    r_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
            ("PADDING", (0, 0), (-1, -1), 5),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ])
    )
    elements.append(r_table)
    elements.append(Spacer(1, 12))

    # Refund history section when any refunds exist
    if refunds:
        elements.append(Paragraph("<b>Refund Details & Reconciliation</b>", body_style))
        elements.append(Spacer(1, 4))
        rf_rows = [[
            Paragraph("<b>Refund Ref</b>", body_style),
            Paragraph("<b>Status</b>", body_style),
            Paragraph("<b>Amount</b>", body_style),
            Paragraph("<b>Updated (IST)</b>", body_style),
            Paragraph("<b>Reason</b>", body_style),
        ]]
        for rf in refunds:
            rf_rows.append([
                Paragraph(str(rf.get("reference") or "N/A"), meta_style),
                Paragraph(str(rf.get("status") or "pending").upper(), meta_style),
                Paragraph(_format_inr_paise(int(rf.get("amount_minor") or 0), currency), meta_style),
                Paragraph(_format_ist_datetime(rf.get("updated_at")), meta_style),
                Paragraph(str(rf.get("reason") or "Billing refund")[:120], meta_style),
            ])
        rf_table = Table(rf_rows, colWidths=[115, 70, 75, 120, 150])
        rf_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0f2fe")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#bae6fd")),
                ("PADDING", (0, 0), (-1, -1), 4),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ])
        )
        elements.append(rf_table)
        elements.append(Spacer(1, 12))

    # Seal & Signature representation
    seal_data = [
        [
            Paragraph(f"Generated: {_format_ist_datetime(datetime.now(timezone.utc))}", meta_style),
            Paragraph("<b>CareVoice Verification Authority</b><br/>Digitally stamped and generated from live billing records.", meta_style),
        ]
    ]
    seal_table = Table(seal_data, colWidths=[270, 260])
    elements.append(seal_table)
    elements.append(Spacer(1, 10))

    # Footer
    elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cbd5e1"), spaceAfter=6))
    elements.append(
        Paragraph(
            "This payment receipt is issued electronically by CareVoice Health pursuant to confirmed server-side payment and refund reconciliation. Retain this receipt for your personal tax and insurance records.",
            meta_style,
        )
    )

    doc.build(elements, onFirstPage=_draw_watermark, onLaterPages=_draw_watermark)
    return buffer.getvalue()


# Generates a diagnostic lab report metadata summary PDF with pathologist notes.
def generate_diagnostic_report_summary_pdf(
    document_title: str,
    document_type: str,
    created_at: datetime,
    patient_name: str,
    patient_email: str,
    file_name: str,
    file_size_bytes: int,
    mime_type: str,
    hospital_name: str | None = None,
    verified_by: str | None = None,
    summary_notes: str | None = None,
    document_id: int | str | None = None,
) -> bytes:
    buffer = io.BytesIO()
    diag_title = (
        _pdf_meta_text(f"CareVoice Diagnostic Summary - DOC-{document_id}", "CareVoice Diagnostic Summary")
        if document_id is not None
        else "CareVoice Diagnostic Summary"
    )
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40,
        title=diag_title,
        author=_PDF_AUTHOR,
        subject="Diagnostic Report Summary",
        creator=_PDF_CREATOR,
    )
    styles = getSampleStyleSheet()

    primary_color = colors.HexColor("#0d9488")
    dark_text = colors.HexColor("#0f172a")
    muted_text = colors.HexColor("#475569")

    title_style = ParagraphStyle(
        "DiagTitle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=primary_color,
    )
    body_style = ParagraphStyle(
        "DiagBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=dark_text,
    )
    meta_style = ParagraphStyle(
        "DiagMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=11,
        textColor=muted_text,
    )

    elements = []

    # Header
    header_data = [
        [
            Paragraph("CareVoice Health", title_style),
            Paragraph("<b>DIAGNOSTIC / LAB REPORT METADATA</b>", ParagraphStyle("SubH", fontName="Helvetica-Bold", fontSize=11, textColor=dark_text, alignment=2)),
        ],
        [
            Paragraph(hospital_name or "CareVoice Laboratory & Diagnostics Services", meta_style),
            Paragraph(f"Uploaded: {_format_datetime(created_at)}", ParagraphStyle("SubM", fontName="Helvetica", fontSize=8, alignment=2)),
        ],
    ]
    h_table = Table(header_data, colWidths=[270, 260])
    elements.append(h_table)
    elements.append(Spacer(1, 8))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=primary_color, spaceAfter=8))

    size_kb = round(file_size_bytes / 1024, 1)
    doc_details = [
        [Paragraph("<b>Document Title:</b>", body_style), Paragraph(f"<b>{document_title}</b>", body_style)],
        [Paragraph("<b>Document Type:</b>", body_style), Paragraph(document_type.replace("_", " ").title(), body_style)],
        [Paragraph("<b>Patient Name:</b>", body_style), Paragraph(patient_name, body_style)],
        [Paragraph("<b>Patient Email:</b>", body_style), Paragraph(patient_email, body_style)],
        [Paragraph("<b>Source File Name:</b>", body_style), Paragraph(file_name, body_style)],
        [Paragraph("<b>File Size & MIME:</b>", body_style), Paragraph(f"{size_kb} KB ({mime_type})", body_style)],
        [Paragraph("<b>Clinical Verification:</b>", body_style), Paragraph(verified_by or "Verified within CareVoice Patient Records", body_style)],
    ]
    if summary_notes:
        doc_details.append([Paragraph("<b>Summary Observations:</b>", body_style), Paragraph(summary_notes, body_style)])

    d_table = Table(doc_details, colWidths=[150, 380])
    d_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
            ("PADDING", (0, 0), (-1, -1), 5),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ])
    )
    elements.append(d_table)
    elements.append(Spacer(1, 14))

    # Clinical Note
    elements.append(Paragraph("<b>Notice regarding Diagnostic Documents:</b>", body_style))
    elements.append(Paragraph("Laboratory results and diagnostic findings must be interpreted in clinical context by a licensed physician or specialist. Do not make diagnostic or therapeutic changes independently.", body_style))
    elements.append(Spacer(1, 10))

    # Footer
    elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cbd5e1"), spaceAfter=6))
    elements.append(
        Paragraph("CareVoice Diagnostic Records. Protected under medical record confidentiality standards.", meta_style)
    )

    doc.build(elements)
    return buffer.getvalue()



# Generates a bilingual patient follow-up care plan PDF with red-flag warning signs.
def generate_followup_plan_pdf(
    patient_name: str,
    patient_email: str,
    doctor_name: str,
    doctor_specialty: str,
    hospital_name: str | None,
    created_at: datetime,
    review_date: datetime | str | None,
    follow_up_instructions: str,
    care_plan: str | None,
    warning_signs: list[str] | None = None,
    note_id: int | str | None = None,
) -> bytes:
    buffer = io.BytesIO()
    if note_id is not None:
        note_ref = f"NOTE-{int(note_id):06d}" if str(note_id).isdigit() else _pdf_meta_text(str(note_id), "plan")
        followup_title = _pdf_meta_text(f"CareVoice Follow-Up Care Plan - {note_ref}", "CareVoice Follow-Up Care Plan")
    else:
        followup_title = "CareVoice Follow-Up Care Plan"
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40,
        title=followup_title,
        author=_PDF_AUTHOR,
        subject="Follow-Up Care Plan",
        creator=_PDF_CREATOR,
    )
    styles = getSampleStyleSheet()

    primary_color = colors.HexColor("#0d9488")
    dark_text = colors.HexColor("#0f172a")
    muted_text = colors.HexColor("#475569")
    danger_color = colors.HexColor("#dc2626")

    title_style = ParagraphStyle(
        "FollTitle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=primary_color,
    )
    body_style = ParagraphStyle(
        "FollBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=dark_text,
    )
    meta_style = ParagraphStyle(
        "FollMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=11,
        textColor=muted_text,
    )

    elements = []

    # Header
    header_data = [
        [
            Paragraph("CareVoice Health", title_style),
            Paragraph("<b>PATIENT FOLLOW-UP & CARE PLAN</b>", ParagraphStyle("SubH", fontName="Helvetica-Bold", fontSize=11, textColor=dark_text, alignment=2)),
        ],
        [
            Paragraph(hospital_name or "CareVoice Clinical Network", meta_style),
            Paragraph(f"Created: {_format_datetime(created_at)}", ParagraphStyle("SubM", fontName="Helvetica", fontSize=8, alignment=2)),
        ],
    ]
    h_table = Table(header_data, colWidths=[270, 260])
    elements.append(h_table)
    elements.append(Spacer(1, 8))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=primary_color, spaceAfter=8))

    review_str = review_date if isinstance(review_date, str) else _format_datetime(review_date) if review_date else "As instructed by clinician"
    foll_details = [
        [Paragraph("<b>Patient Name:</b>", body_style), Paragraph(patient_name, body_style)],
        [Paragraph("<b>Patient Email:</b>", body_style), Paragraph(patient_email, body_style)],
        [Paragraph("<b>Attending Doctor:</b>", body_style), Paragraph(f"<b>{doctor_name}</b> ({doctor_specialty})", body_style)],
        [Paragraph("<b>Recommended Review Date:</b>", body_style), Paragraph(f"<b>{review_str}</b>", body_style)],
    ]
    f_table = Table(foll_details, colWidths=[170, 360])
    f_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
            ("PADDING", (0, 0), (-1, -1), 5),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ])
    )
    elements.append(f_table)
    elements.append(Spacer(1, 10))

    # Follow-up Instructions
    elements.append(Paragraph("<b>Follow-Up Instructions:</b>", body_style))
    elements.append(Paragraph(follow_up_instructions, body_style))
    elements.append(Spacer(1, 8))

    # Care Plan
    if care_plan:
        elements.append(Paragraph("<b>Ongoing Care Plan:</b>", body_style))
        elements.append(Paragraph(care_plan, body_style))
        elements.append(Spacer(1, 8))

    # Red Flag Warning Signs
    if warning_signs:
        elements.append(Paragraph(f"<font color='{danger_color}'><b>Red-Flag Warning Signs (Seek Immediate Medical Care):</b></font>", body_style))
        for sign in warning_signs:
            elements.append(Paragraph(f"• {sign}", body_style))
        elements.append(Spacer(1, 8))

    # Footer
    elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cbd5e1"), spaceAfter=6))
    elements.append(
        Paragraph("CareVoice Clinical Follow-Up Plan. Emergency contacts: 112 / 108.", meta_style)
    )

    doc.build(elements)
    return buffer.getvalue()


# Generates a crisp pocket-sized CareVoice Emergency Health Card PDF with embedded vector QR code.
def generate_emergency_health_card_pdf(
    *,
    full_name: str,
    age: int | None,
    gender: str | None,
    blood_group: str | None,
    abha_id: str | None,
    emergency_contact_name: str | None,
    emergency_contact_relation: str | None,
    emergency_contact_phone: str | None,
    allergies: list[dict[str, Any]],
    medications: list[dict[str, str]],
    chronic_conditions: list[str],
    qr_payload_text: str,
    include_medications_in_qr: bool = False,
    generated_at: datetime | None = None,
) -> bytes:
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib.utils import simpleSplit

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=36,
        leftMargin=36,
        topMargin=36,
        bottomMargin=36,
        title="CareVoice Emergency Health Card",
        author=_PDF_AUTHOR,
        subject="Emergency ICE Health Card",
        creator=_PDF_CREATOR,
    )
    styles = getSampleStyleSheet()

    emerald = colors.HexColor("#047857")
    emerald_dark = colors.HexColor("#064e3b")
    danger = colors.HexColor("#b91c1c")
    danger_bg = colors.HexColor("#fef2f2")
    danger_border = colors.HexColor("#fca5a5")
    dark_text = colors.HexColor("#0f172a")
    muted = colors.HexColor("#475569")
    soft_bg = colors.HexColor("#f0fdf4")

    card_title = ParagraphStyle(
        "ECardTitle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=13,
        leading=16,
        textColor=colors.white,
    )
    card_sub = ParagraphStyle(
        "ECardSub",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#d1fae5"),
    )
    blood_style = ParagraphStyle(
        "ECardBlood",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=15,
        leading=18,
        textColor=colors.white,
        alignment=2,
    )
    section_style = ParagraphStyle(
        "ECardSection",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8.5,
        leading=11,
        textColor=emerald_dark,
        spaceBefore=6,
        spaceAfter=2,
    )
    body_style = ParagraphStyle(
        "ECardBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=12,
        textColor=dark_text,
    )
    muted_style = ParagraphStyle(
        "ECardMuted",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=7.5,
        leading=10,
        textColor=muted,
    )
    sos_style = ParagraphStyle(
        "ECardSos",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8.5,
        leading=11,
        textColor=danger,
    )

    def esc(val: Any) -> str:
        return (
            str(val or "")
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

    qr_size = 92
    qr_widget = QrCodeWidget(qr_payload_text or "EMERGENCY 112 / 108")
    bounds = qr_widget.getBounds()
    w = max(bounds[2] - bounds[0], 1)
    h = max(bounds[3] - bounds[1], 1)
    qr_drawing = Drawing(qr_size, qr_size, transform=[qr_size / w, 0, 0, qr_size / h, 0, 0])
    qr_drawing.add(qr_widget)

    blood_display = esc(blood_group) if blood_group else "N/A"
    age_gender = " · ".join(
        part
        for part in [
            f"Age {age}" if age is not None else "",
            str(gender).replace("_", " ").title() if gender else "",
        ]
        if part
    ) or "Not specified"

    header_tbl = Table(
        [
            [
                Paragraph(
                    f"<b>CAREVOICE EMERGENCY HEALTH CARD</b><br/>"
                    f"<font size='7.5'>IN CASE OF EMERGENCY (ICE) · KEEP IN WALLET / FOLD ON DOTTED LINE</font>",
                    card_title,
                ),
                Paragraph(f"BLOOD<br/>{blood_display}", blood_style),
            ]
        ],
        colWidths=[415, 115],
    )
    header_tbl.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), emerald),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("PADDING", (0, 0), (-1, -1), 10),
            ("ROUNDEDCORNERS", [6, 6, 0, 0]),
        ])
    )

    ice_line = "Not configured"
    if emergency_contact_phone or emergency_contact_name:
        parts = [esc(emergency_contact_name) if emergency_contact_name else "ICE Contact"]
        if emergency_contact_relation:
            parts.append(f"({esc(emergency_contact_relation)})")
        if emergency_contact_phone:
            parts.append(f"— <b>{esc(emergency_contact_phone)}</b>")
        ice_line = " ".join(parts)

    allergy_lines = []
    for item in allergies[:12]:
        sev = str(item.get("severity") or "mild").replace("_", " ").upper()
        name = esc(item.get("allergen_or_condition") or "Allergy")
        rxn = esc(item.get("reaction")) if item.get("reaction") else ""
        line = f"• <b>[{sev}] {name}</b>" + (f" — {rxn}" if rxn else "")
        allergy_lines.append(line)
    allergy_html = "<br/>".join(allergy_lines) if allergy_lines else "No active allergies recorded."

    med_lines = []
    for m in medications[:12]:
        m_name = esc(m.get("medication_name") or "")
        m_str = esc(m.get("strength") or "")
        m_freq = esc(m.get("frequency") or "")
        med_lines.append(f"• <b>{m_name}</b>" + (f" {m_str}" if m_str else "") + (f" ({m_freq})" if m_freq else ""))
    med_html = "<br/>".join(med_lines) if med_lines else "No finalized prescriptions on file."

    cond_html = (
        ", ".join(esc(c) for c in chronic_conditions[:10])
        if chronic_conditions
        else "None listed"
    )

    left_col = [
        Paragraph(f"<b>Name:</b> {esc(full_name)} &nbsp;·&nbsp; <b>Profile:</b> {esc(age_gender)}", body_style),
        Paragraph(f"<b>Emergency Contact (ICE):</b> {ice_line}", body_style),
        Paragraph(
            f"<b>ABHA ID:</b> {esc(abha_id)}" if abha_id else "<b>ABHA ID:</b> Not linked",
            muted_style,
        ),
        Spacer(1, 5),
        Paragraph("ACTIVE ALLERGIES &amp; ALERTS", section_style),
        Paragraph(allergy_html, body_style),
        Spacer(1, 5),
        Paragraph("CHRONIC CONDITIONS", section_style),
        Paragraph(cond_html, body_style),
        Spacer(1, 5),
        Paragraph("ACTIVE FINALIZED MEDICATIONS (CLINICIAN E-SIGNED ONLY)", section_style),
        Paragraph(med_html, body_style),
    ]

    qr_caption = (
        "Includes finalized medication names"
        if include_medications_in_qr
        else "Medications omitted from QR"
    )
    right_col = [
        qr_drawing,
        Spacer(1, 4),
        Paragraph(f"<b>Offline ICE QR</b><br/>{qr_caption}", muted_style),
    ]

    body_tbl = Table(
        [[left_col, right_col]],
        colWidths=[400, 130],
    )
    body_tbl.setStyle(
        TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("BACKGROUND", (0, 0), (-1, -1), colors.white),
            ("BOX", (0, 0), (-1, -1), 1, emerald),
            ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
            ("LEFTPADDING", (0, 0), (0, 0), 12),
            ("RIGHTPADDING", (0, 0), (0, 0), 10),
            ("LEFTPADDING", (1, 0), (1, 0), 12),
            ("RIGHTPADDING", (1, 0), (1, 0), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 10),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
            ("ALIGN", (1, 0), (1, 0), "CENTER"),
        ])
    )

    helpline_tbl = Table(
        [
            [
                Paragraph(
                    "INDIA EMERGENCY HELPLINES: &nbsp;<b>112</b> (National) &nbsp;|&nbsp; "
                    "<b>108</b> (Ambulance) &nbsp;|&nbsp; <b>14416</b> (Tele-MANAS 24×7)",
                    sos_style,
                )
            ]
        ],
        colWidths=[530],
    )
    helpline_tbl.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), danger_bg),
            ("BOX", (0, 0), (-1, -1), 0.75, danger_border),
            ("PADDING", (0, 0), (-1, -1), 7),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ])
    )

    gen_str = _format_ist_datetime(generated_at or datetime.now(timezone.utc))
    elements = [
        Paragraph("CareVoice Health — Pocket Emergency Health Card", ParagraphStyle("TopLabel", fontName="Helvetica-Bold", fontSize=11, textColor=emerald_dark, spaceAfter=6)),
        Paragraph(
            "Carry a printed copy in your wallet or keep this PDF on your phone. "
            "Only clinician E-signed (finalized) prescriptions are included — never unverified AI drafts.",
            muted_style,
        ),
        Spacer(1, 10),
        header_tbl,
        body_tbl,
        Spacer(1, 6),
        helpline_tbl,
        Spacer(1, 10),
        HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#94a3b8"), dash=(3, 3), spaceAfter=6),
        Paragraph(
            f"Generated {esc(gen_str)} · Patient-controlled emergency summary (not a medical diagnosis). "
            "Scan the QR code offline with any phone camera to view basic emergency details.",
            muted_style,
        ),
    ]
    doc.build(elements)
    return buffer.getvalue()
