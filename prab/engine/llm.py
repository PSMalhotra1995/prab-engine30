
import os, re
from openai import OpenAI

# ----------------- DEBUG -----------------
DEBUG = False
def _dbg(msg):
    if DEBUG:
        print(f"[PRAB v30 DEBUG] {msg}")

# ----------------- Helpers & Rules -----------------

def _read_rules() -> str:
    try:
        with open("prab/config/rules_aug2025.md", "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""

RULES_TEXT = _read_rules()

SYSTEM_PROMPT = f"""
You are PR.A.B — a registrar-grade neurosurgical triage assistant for CUH.
Follow the August 2025 locked rules EXACTLY. Use the structure:

- Age + Sex first line (e.g., 68M).
- Presenting complaint + duration
- PMH
- MH (neurosurgically relevant only)
- SH (functional baseline)
- O/e
- Imaging summary (≤2 lines: key finding + key negatives)

(Insert one blank line here.)

Then EITHER:
- **Missing Information Required** (ONLY if triggered by operative/infection/CES), OR
- **Triage Status – <icon>** and **Plan** (when information is complete).

Keep concise, neutral (no protocol names or operative directives).
Rules (for reference): {RULES_TEXT}
"""

# Keyword sets
INFECTION_KW = ["abscess","empyema","infection","infective","discitis","osteomyelitis","wound infection","purulent","fever","pyrexia","collection","ring-enhancing","enhancing lesion","sepsis","pcp","pseudomonas","staph","meropenem"]
SEVERE_CUES = ["midline shift","mass effect","herniation","hydrocephalus","decline in gcs","uncal","tonsillar","compressed basal cisterns","effaced","sulcal effacement"]
OPERATIVE_TERMS = ["evacuation","decompression","craniectomy","craniotomy","burr hole","drainage","clip","coil","theatre","operative","surgery","washout","source control"]
BENIGN_CUES = ["small","shallow","trace","minimal","no midline shift","no mass effect","no hydrocephalus","no significant mass effect"]
CES_KW = ["cauda equina","ces","saddle","perineal","urinary retention","incontinence","post-void","pvr","anal tone","pr exam"]

def _client(api_key: str) -> OpenAI:
    return OpenAI(api_key=api_key)

def _text(t: str) -> str:
    return (t or "").lower()

# --- Newline/section fixes ---
def _normalize_newlines(s: str) -> str:
    s = s.replace("\\\\n", "\n")
    s = s.replace("\\n", "\n")
    return s

# Hard filter to strip any model-added Missing Info unless engine-triggered
def _strip_model_missing_if_not_allowed(s: str, allowed: bool) -> str:
    if allowed:
        return s
    # Remove from the "Missing Information Required:" line until the next blank line or section header
    lines = s.splitlines()
    out = []
    skipping = False
    for ln in lines:
        if not skipping and ln.strip().lower().startswith("missing information required"):
            skipping = True
            continue
        if skipping:
            if ln.strip() == "" or ln.strip().lower().startswith(("triage status", "plan", "age", "presenting", "pmh", "mh", "sh", "o/e", "imaging summary")):
                skipping = False
                if ln.strip() != "":
                    out.append(ln)
            continue
        out.append(ln)
    return "\n".join(out).strip()

# --- Extractors ---
def _parse_age_sex(t: str):
    tl = _text(t)
    m = re.search(r'(?<!\d)(\d{1,3})\s*([mf])\b', tl)
    if m:
        age = m.group(1); sex = m.group(2).upper()
        return age, sex
    m = re.search(r'\b(age[:\s]+)?(\d{1,3})\b', tl)
    age = m.group(2) if m else None
    sex = None
    if re.search(r'\bmale\b', tl): sex = 'M'
    elif re.search(r'\bfemale\b', tl): sex = 'F'
    return age, sex

def _first_line_age_sex(ref_text: str) -> str:
    age, sex = _parse_age_sex(ref_text)
    if age and sex: return f"{age}{sex}"
    if age: return f"Age {age}"
    return "Age Not provided"

# --- Content checks ---
def _has_full_radiology_report(t: str) -> bool:
    tl = _text(t)
    if "imaging report" in tl or "report:" in tl: return True
    terms = ["midline shift","mass effect","ventricle","cistern","extra-axial","intra-axial","sulcal","oedema","edema","contrast","enhancement","fracture","restricted diffusion","dwi","adc","herniation"]
    return sum(k in tl for k in terms) >= 3 and len(tl) > 250

def _focal_neuro_documented(t: str) -> bool:
    tl = _text(t)
    if any(k in tl for k in ["no focal deficit","no focal neurology","nad","pns - nad","cerebellar exam - nad","no focal neurological deficit"]): return True
    if any(k in tl for k in ["hemiparesis","hemiplegia","aphasia","dysphasia","cranial nerve palsy","new weakness","new numbness","pronator drift"]): return True
    return False

def _infection_suspected(t: str) -> bool:
    tl = _text(t); return any(k in tl for k in INFECTION_KW)

def _ces_suspected(t: str) -> bool:
    tl = _text(t); return any(k in tl for k in CES_KW)

def _is_small_benign_sdh(t: str) -> bool:
    tl = _text(t)
    size_ok = any(s in tl for s in [" 5 mm", " 5mm", " up to 5 mm", " up to 5mm", " 6 mm", " 6mm", " ≤5", "<=5", " ≤6", "<=6"])
    benign = any(k in tl for k in ["no midline shift", "no mass effect", "no significant mass effect"])
    gcs_ok = ("gcs 15" in tl) or ("gcs 15/15" in tl) or ("gcs e4 v5 m6" in tl)
    mentions_sdh = ("sdh" in tl) or ("subdural" in tl)
    return mentions_sdh and size_ok and benign and gcs_ok

def _operative_considered(t: str) -> bool:
    tl = _text(t)
    if _is_small_benign_sdh(t): return False
    if any(k in tl for k in OPERATIVE_TERMS): return True
    if any(k in tl for k in SEVERE_CUES): return True
    if any(k in tl for k in BENIGN_CUES): return False
    return False

# --- Missing info builder (strict suppression unless triggered) ---
def build_missing_list(ref_text: str) -> list[str]:
    t = ref_text or ""
    missing = []

    need_neuro = not _focal_neuro_documented(t)
    need_full_report = not _has_full_radiology_report(t)

    inf = _infection_suspected(t)
    ces = _ces_suspected(t)
    op = _operative_considered(t)
    sdh_benign = _is_small_benign_sdh(t)

    _dbg({"infection_suspected": inf, "ces_suspected": ces, "operative_considered": op, "small_benign_sdh": sdh_benign})

    triggered = False

    if inf:
        triggered = True
        missing.extend([
            "CRP, WCC, temperature.",
            "Recent infections and blood cultures (if relevant).",
            "Wound status (if post-op): dehiscence, discharge, sinus to skin.",
            "Immunosuppression status and antibiotics already given (drug, dose, time).",
        ])

    if ces:
        triggered = True
        missing.extend([
            "Post-void residual bladder scan.",
            "Saddle anaesthesia, anal tone, and S2–S4 sensation.",
        ])

    if op:
        triggered = True
        missing.extend([
            "FBC (Hb, WCC, platelets).",
            "Coagulation (PT, APTT, INR).",
            "U&E (Na, K+, Creatinine/eGFR).",
            "Group & Save / Crossmatch.",
            "Last dose/time of any anticoagulant/antiplatelet.",
        ])

    if sdh_benign:
        triggered = False
        missing = []

    if triggered:
        if need_full_report:
            missing.insert(0, "Complete radiology report (not just a summary).")
        if need_neuro:
            missing.insert(0, "Presence/absence of focal neurological deficits.")

    # Deduplicate preserving order
    seen = set(); dedup = []
    for x in missing:
        if x not in seen:
            dedup.append(x); seen.add(x)

    _dbg({"triggered": triggered, "missing": dedup})
    return dedup

# --- Output post-processing ---
def _neutralise(text: str) -> str:
    reps = [
        (r"(?im)^\\s*Admit under.*$", "Requires urgent transfer to CUH for assessment +/- management"),
        (r"(?im)^\\s*Proceed to .*operat.*$", "Neurosurgical assessment +/- intervention as indicated"),
        (r"(?im)as per .*protocol", ""),
        (r"(?im)per CUH .*protocol", ""),
        (r"(?im)\\(.*protocol.*\\)", ""),
        (r"(?im)Initiate empiric .*antibiotics.*$", "Initiate empirical CNS-cover IV antibiotics after cultures"),
        (r"(?im)Start empiric .*antibiotics.*$", "Initiate empirical CNS-cover IV antibiotics after cultures"),
    ]
    out = text
    for pat, rep in reps:
        out = re.sub(pat, rep, out)
    out = out.replace("\\\\n", "\\n")
    return out

def _format_sections(text: str, ref_text: str) -> str:
    text = text.replace("\\r\\n", "\\n")
    text = text.replace("\\n\\n\\n", "\\n\\n")
    text = re.sub(r"(?i)imaging summary\\s*\\(.*?\\)", "Imaging summary", text)

    first = _first_line_age_sex(ref_text)
    raw_lines = text.split("\\n")
    while raw_lines and raw_lines[0].strip() == "":
        raw_lines.pop(0)
    if raw_lines:
        if re.match(r'(?i)^age', raw_lines[0]) or not re.match(r'^\\d{1,3}[MF]$', raw_lines[0]):
            raw_lines[0] = first
    else:
        raw_lines = [first]

    text = "\\n".join(raw_lines)

    text = re.sub(r"(?m)^(Imaging summary.*)$", r"\\1\\n", text)
    text = re.sub(r"\\n{3,}", "\\n\\n", text)
    return text

# ----------------- Phases -----------------

def initial_phase_llm(api_key: str, referral_text: str) -> str:
    client = _client(api_key)
    resp = client.responses.create(
        model="gpt-5",
        input=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content":
                f"Referral text:\\n{referral_text}\\n\\n"
                "Task: Produce the SUMMARY only.\\n"
                "- Do NOT include any 'Missing Information', 'Plan', or 'Triage' sections.\\n"
                "- Keep 'Imaging summary' ≤2 lines (key finding + key negatives). Keep concise."
            }
        ],
    )
    summary = _neutralise(resp.output_text)

    # Engine decision on missing-info trigger (computed from referral)
    gaps = build_missing_list(referral_text)
    triggered = len(gaps) > 0

    # Hard strip any model-added 'Missing Information' if not allowed
    summary = _strip_model_missing_if_not_allowed(summary, allowed=triggered)

    # Strip any leakage of Plan/Triage
    summary = re.sub(r"(?is)\\*\\*?\\s*plan.*", "", summary)
    summary = re.sub(r"(?is)triage.*", "", summary)

    summary = _format_sections(summary, referral_text)
    summary = _normalize_newlines(summary)

    if triggered:
        miss = "**Missing Information Required:**\\n" + "\\n".join(f"- {x}" for x in gaps)
        return summary.strip() + "\\n\\n" + miss + "\\n"
    else:
        return summary.strip() + "\\n\\n_Core information present. Ready to generate triage and plan._\\n"

def final_phase_llm(api_key: str, referral_text: str, referrer_update: str) -> str:
    combined = (referral_text or "") + "\\n" + (referrer_update or "")
    gaps = build_missing_list(combined)
    triggered = len(gaps) > 0
    if triggered:
        # Still missing critical info → show updated summary + missing list
        return initial_phase_llm(api_key, combined)

    client = _client(api_key)
    resp = client.responses.create(
        model="gpt-5",
        input=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content":
                f"Referral text (complete):\\n{combined}\\n\\n"
                "Task: Produce SUMMARY + 'Triage Status – <icon>' + concise PLAN (neutral template phrasing).\\n"
                "- Keep imaging ≤2 lines and insert a blank line before the triage line."
            }
        ],
    )
    out = _neutralise(resp.output_text)
    # Even though we're in final phase, still remove any model-added missing-info block
    out = _strip_model_missing_if_not_allowed(out, allowed=False)

    out = _format_sections(out, combined)
    out = _normalize_newlines(out)

    # Normalize triage line
    lines = out.splitlines()
    triage_icon = None
    new_lines = []
    for ln in lines:
        lnl = ln.lower()
        if "triage" in lnl and any(ic in ln for ic in ["🔴","🟠","🟢"]):
            triage_icon = "🔴" if "🔴" in ln else "🟠" if "🟠" in ln else "🟢"
            continue
        new_lines.append(ln)
    if triage_icon:
        new_lines.append("")
        new_lines.append(f"Triage Status – {triage_icon}")
    out = "\\n".join(new_lines)
    out = out.replace("\\\\n", "\\n")
    out = _normalize_newlines(out)
    return out
