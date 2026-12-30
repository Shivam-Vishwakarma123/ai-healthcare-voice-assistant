"""Deterministic open-label drug safety (DDI, duplication, allergy) & NEWS2/AHA vitals screening.

Legal & licensing compliance:
- NEVER calls discontinued NLM RxNav Interaction API (discontinued Jan 2, 2024).
- NEVER bundles CC BY-NC non-commercial DDInter datasets.
- Rules are grounded strictly in FDA drug labeling / openFDA drug_interactions references and
  standard pharmacological classes, presented as assistive clinician decision support only.
- NEWS2 thresholds are validated for adults >= 16 (excludes pregnancy and pediatrics).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Pharmacological class dictionary (open-label FDA pharmacology classes)
PHARM_CLASSES: dict[str, tuple[str, ...]] = {
    "anticoagulant": ("warfarin", "apixaban", "rivaroxaban", "dabigatran", "edoxaban", "heparin", "enoxaparin"),
    "antiplatelet": ("clopidogrel", "ticagrelor", "prasugrel", "aspirin", "ecosprin"),
    "nsaid": ("ibuprofen", "naproxen", "diclofenac", "ketorolac", "mefenamic acid", "piroxicam", "indomethacin", "celecoxib", "etoricoxib", "aspirin"),
    "nitrate": ("nitroglycerin", "isosorbide", "glyceryl trinitrate", "mononitrate", "dinitrate"),
    "pde5_inhibitor": ("sildenafil", "tadalafil", "vardenafil", "avanafil"),
    "ace_inhibitor": ("enalapril", "ramipril", "lisinopril", "captopril", "perindopril"),
    "arb": ("losartan", "telmisartan", "valsartan", "olmesartan", "irbesartan"),
    "k_sparing_diuretic": ("spironolactone", "eplerenone", "amiloride", "triamterene"),
    "ssri": ("sertraline", "fluoxetine", "escitalopram", "citalopram", "paroxetine", "fluvoxamine"),
    "maoi": ("phenelzine", "tranylcypromine", "selegiline", "isocarboxazid", "rasagiline", "linezolid"),
    "tramadol": ("tramadol",),
    "opioid": ("tramadol", "morphine", "oxycodone", "codeine", "fentanyl", "tapentadol"),
    "beta_blocker": ("metoprolol", "atenolol", "bisoprolol", "propranolol", "carvedilol", "nebivolol"),
    "statin": ("atorvastatin", "rosuvastatin", "simvastatin", "pravastatin"),
    "ppi": ("omeprazole", "pantoprazole", "esomeprazole", "rabeprazole", "lansoprazole"),
    "penicillin": ("amoxicillin", "ampicillin", "augmentin", "piperacillin", "penicillin", "cloxacillin"),
    "cephalosporin": ("cephalexin", "cefixime", "ceftriaxone", "cefuroxime", "cefazolin"),
    "fluoroquinolone": ("ciprofloxacin", "levofloxacin", "moxifloxacin", "ofloxacin", "norfloxacin"),
    "macrolide": ("azithromycin", "clarithromycin", "erythromycin", "roxithromycin"),
    "qt_antiarrhythmic": ("amiodarone", "sotalol", "dofetilide", "quinidine", "procainamide"),
    "methotrexate": ("methotrexate",),
    "tmp_smx": ("trimethoprim", "sulfamethoxazole", "bactrim", "septra", "cotrimoxazole"),
    "sulfa": ("sulfamethoxazole", "sulfasalazine", "sulfadiazine", "bactrim", "septra"),
}


@dataclass(frozen=True)
class OpenLabelDDIRule:
    class_a: str
    class_b: str
    severity: str  # "high" | "moderate"
    title: str
    mechanism_note: str
    source_reference: str


HIGH_SEVERITY_DDI_RULES: tuple[OpenLabelDDIRule, ...] = (
    OpenLabelDDIRule(
        "anticoagulant",
        "nsaid",
        "high",
        "Anticoagulant + NSAID (major bleeding risk)",
        "Additive gastrointestinal mucosal injury and antiplatelet effects substantially increase hemorrhage risk.",
        "FDA open-label drug_interactions class labeling",
    ),
    OpenLabelDDIRule(
        "nitrate",
        "pde5_inhibitor",
        "high",
        "Nitrate + PDE5 inhibitor (severe hypotension)",
        "Concurrent cGMP elevation can cause precipitous, potentially life-threatening drop in blood pressure.",
        "FDA open-label drug_interactions class labeling",
    ),
    OpenLabelDDIRule(
        "ace_inhibitor",
        "k_sparing_diuretic",
        "high",
        "ACE inhibitor + Potassium-sparing diuretic (hyperkalemia)",
        "Dual aldosterone suppression increases risk of clinically significant hyperkalemia; monitor serum K+ and renal function.",
        "FDA open-label drug_interactions class labeling",
    ),
    OpenLabelDDIRule(
        "arb",
        "k_sparing_diuretic",
        "high",
        "ARB + Potassium-sparing diuretic (hyperkalemia)",
        "Additive potassium retention can trigger hyperkalemia and arrhythmia; monitor electrolytes closely.",
        "FDA open-label drug_interactions class labeling",
    ),
    OpenLabelDDIRule(
        "ssri",
        "maoi",
        "high",
        "SSRI + MAOI (serotonin syndrome risk)",
        "Severe risk of hyperthermia, autonomic instability, and neuromuscular excitation.",
        "FDA open-label drug_interactions boxed warning reference",
    ),
    OpenLabelDDIRule(
        "ssri",
        "tramadol",
        "high",
        "SSRI + Tramadol (serotonin syndrome / seizure risk)",
        "Additive serotonergic activity may elevate serotonin syndrome and seizure risk.",
        "FDA open-label drug_interactions class labeling",
    ),
    OpenLabelDDIRule(
        "macrolide",
        "qt_antiarrhythmic",
        "high",
        "Macrolide + QT-prolonging antiarrhythmic (torsades risk)",
        "Additive QT interval prolongation may predispose to ventricular arrhythmia.",
        "FDA open-label drug_interactions class labeling",
    ),
    OpenLabelDDIRule(
        "fluoroquinolone",
        "qt_antiarrhythmic",
        "high",
        "Fluoroquinolone + QT-prolonging antiarrhythmic (QT risk)",
        "Combined repolarization delay increases risk of torsades de pointes.",
        "FDA open-label drug_interactions class labeling",
    ),
    OpenLabelDDIRule(
        "methotrexate",
        "nsaid",
        "high",
        "Methotrexate + NSAID (elevated methotrexate toxicity)",
        "Reduced renal tubular secretion can raise systemic methotrexate levels.",
        "FDA open-label drug_interactions class labeling",
    ),
    OpenLabelDDIRule(
        "methotrexate",
        "tmp_smx",
        "high",
        "Methotrexate + TMP-SMX (severe myelosuppression)",
        "Synergistic folate antagonism increases risk of pancytopenia.",
        "FDA open-label drug_interactions class labeling",
    ),
    OpenLabelDDIRule(
        "ace_inhibitor",
        "arb",
        "high",
        "Dual RAAS blockade (ACE inhibitor + ARB)",
        "Dual blockade raises risk of hypotension, hyperkalemia, and renal impairment without clear benefit.",
        "FDA open-label drug_interactions class labeling",
    ),
)

_DUPLICATION_CLASSES = (
    "nsaid",
    "ace_inhibitor",
    "arb",
    "beta_blocker",
    "statin",
    "ppi",
    "ssri",
    "penicillin",
    "fluoroquinolone",
    "macrolide",
    "opioid",
    "anticoagulant",
)


def _classes_for_drug(name: str) -> set[str]:
    lower = (name or "").strip().lower()
    matched: set[str] = set()
    for cls_name, drugs in PHARM_CLASSES.items():
        if any(d in lower for d in drugs):
            matched.add(cls_name)
    return matched


def screen_medications_and_allergies(
    *,
    medication_names: list[str],
    allergies: list[dict[str, Any]],
) -> dict[str, Any]:
    """Runs deterministic allergy cross-reactivity, open-label DDI, and therapeutic duplication screening."""
    cleaned_meds = list(dict.fromkeys(m.strip() for m in medication_names if m and m.strip()))
    allergy_alerts: list[dict[str, str]] = []
    ddi_alerts: list[dict[str, str]] = []
    duplication_alerts: list[dict[str, str]] = []

    med_classes: dict[str, set[str]] = {m: _classes_for_drug(m) for m in cleaned_meds}

    # 1. Direct & class allergy conflicts
    for allergy in allergies:
        allergen = str(allergy.get("allergen_or_condition") or "").strip()
        if not allergen:
            continue
        allergen_lower = allergen.lower()
        severity = str(allergy.get("severity") or "moderate")
        for med in cleaned_meds:
            med_lower = med.lower()
            classes = med_classes[med]
            if allergen_lower in med_lower or med_lower in allergen_lower:
                allergy_alerts.append({
                    "severity": "high",
                    "medication": med,
                    "allergen": allergen,
                    "message": f"Direct allergy match: '{med}' vs recorded allergy '{allergen}' ({severity}).",
                })
            elif "penicillin" in allergen_lower and "penicillin" in classes:
                allergy_alerts.append({
                    "severity": "high",
                    "medication": med,
                    "allergen": allergen,
                    "message": f"Penicillin-class conflict: '{med}' vs recorded Penicillin allergy.",
                })
            elif "penicillin" in allergen_lower and "cephalosporin" in classes:
                allergy_alerts.append({
                    "severity": "moderate",
                    "medication": med,
                    "allergen": allergen,
                    "message": f"Beta-lactam cross-reactivity caution: '{med}' with Penicillin allergy.",
                })
            elif "sulfa" in allergen_lower and "sulfa" in classes:
                allergy_alerts.append({
                    "severity": "high",
                    "medication": med,
                    "allergen": allergen,
                    "message": f"Sulfonamide conflict: '{med}' vs recorded Sulfa allergy.",
                })
            elif "nsaid" in allergen_lower and "nsaid" in classes:
                allergy_alerts.append({
                    "severity": "high",
                    "medication": med,
                    "allergen": allergen,
                    "message": f"NSAID-class conflict: '{med}' vs recorded NSAID allergy.",
                })

    # 2. High-severity open-label DDI pairs across finalized active medications
    seen_ddi: set[tuple[str, str, str]] = set()
    for i, med_a in enumerate(cleaned_meds):
        for med_b in cleaned_meds[i + 1 :]:
            classes_a = med_classes[med_a]
            classes_b = med_classes[med_b]
            for rule in HIGH_SEVERITY_DDI_RULES:
                if (rule.class_a in classes_a and rule.class_b in classes_b) or (
                    rule.class_b in classes_a and rule.class_a in classes_b
                ):
                    key = (min(med_a.lower(), med_b.lower()), max(med_a.lower(), med_b.lower()), rule.title)
                    if key in seen_ddi:
                        continue
                    seen_ddi.add(key)
                    ddi_alerts.append({
                        "severity": rule.severity,
                        "medications": f"{med_a} + {med_b}",
                        "title": rule.title,
                        "message": f"{rule.mechanism_note} (Ref: {rule.source_reference})",
                    })

    # 3. Same-class therapeutic duplication
    for cls_name in _DUPLICATION_CLASSES:
        matched = [m for m in cleaned_meds if cls_name in med_classes[m]]
        if len(matched) >= 2:
            duplication_alerts.append({
                "severity": "moderate",
                "drug_class": cls_name,
                "medications": ", ".join(matched),
                "message": f"Potential same-class duplication ({cls_name}): {', '.join(matched)}.",
            })

    return {
        "allergy_alerts": allergy_alerts,
        "ddi_alerts": ddi_alerts,
        "duplication_alerts": duplication_alerts,
        "total_alerts": len(allergy_alerts) + len(ddi_alerts) + len(duplication_alerts),
        "reference_note": "Deterministic open-label pharmacological screening (FDA drug_interactions class labeling). Assistive clinician support only — never replaces clinical judgment.",
    }


def evaluate_news2_and_aha_vitals(vitals_rows: list[Any]) -> dict[str, Any]:
    """Evaluates vitals against NEWS2 single-parameter Score-3 red triggers, AHA >180/>120, and SpO2 <94%."""
    alerts: list[dict[str, Any]] = []
    for row in vitals_rows:
        reasons: list[str] = []
        severity = "normal"

        spo2 = getattr(row, "spo2", None)
        hr = getattr(row, "heart_rate", None)
        sbp = getattr(row, "bp_systolic", None)
        dbp = getattr(row, "bp_diastolic", None)
        temp_f = getattr(row, "temperature_f", None)
        rr = getattr(row, "respiratory_rate", None)
        recorded_at = getattr(row, "recorded_at", None)

        # NEWS2 single-parameter Score-3 triggers (adults >= 16; excludes pregnancy & pediatrics)
        if spo2 is not None:
            if spo2 <= 91:
                reasons.append(f"NEWS2 Score-3: SpO2 {spo2}% (<=91%)")
                severity = "critical"
            elif spo2 < 94:
                reasons.append(f"Caution: SpO2 {spo2}% (<94%)")
                if severity == "normal":
                    severity = "warning"
        if hr is not None and (hr <= 40 or hr >= 131):
            reasons.append(f"NEWS2 Score-3: HR {hr} bpm (<=40 or >=131)")
            severity = "critical"
        if sbp is not None and (sbp <= 90 or sbp >= 220):
            reasons.append(f"NEWS2 Score-3: Systolic BP {sbp} mmHg (<=90 or >=220)")
            severity = "critical"
        if (sbp is not None and sbp > 180) or (dbp is not None and dbp > 120):
            reasons.append(f"AHA 2025 Severe HTN threshold: BP {sbp or '—'}/{dbp or '—'} mmHg (>180/>120)")
            severity = "critical"
        if temp_f is not None:
            temp_c = (float(temp_f) - 32.0) * 5.0 / 9.0
            if temp_c <= 35.0:
                reasons.append(f"NEWS2 Score-3: Temp {temp_c:.1f} C (<=35.0 C)")
                severity = "critical"
        if rr is not None and (rr <= 8 or rr >= 25):
            reasons.append(f"NEWS2 Score-3: RR {rr}/min (<=8 or >=25)")
            severity = "critical"

        if reasons:
            alerts.append({
                "vital_id": getattr(row, "id", None),
                "recorded_at": recorded_at.isoformat() if recorded_at else None,
                "source": getattr(row, "source", "manual"),
                "severity": severity,
                "triggers": reasons,
            })

    return {
        "alerts": alerts,
        "critical_count": sum(1 for a in alerts if a["severity"] == "critical"),
        "warning_count": sum(1 for a in alerts if a["severity"] == "warning"),
        "scope_note": "NEWS2 triggers apply to adults >=16 (excludes pregnancy & pediatrics). AHA BP cutoffs are escalation conventions, not standalone diagnoses.",
    }
