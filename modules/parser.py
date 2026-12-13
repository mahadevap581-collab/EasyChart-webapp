import re

TEST_PATTERNS = {
    "hemoglobin": [r"\bhemoglobin\b", r"\bhaemoglobin\b", r"\bhb\b", r"\bhgb\b"],
    "wbc": [r"\bwhite blood cell(?:s)?\b", r"\btotal leucocyte count\b", r"\btotal leukocyte count\b", r"\bwbc\b", r"\btlc\b"],
    "rbc": [r"\bred blood cell(?:s)?\b", r"\brbc\b"],
    "platelets": [r"\bplatelet(?:s)?(?:\s+count)?\b", r"\bplt\b"],
    "hematocrit": [r"\bhematocrit\b", r"\bhaematocrit\b", r"\bpcv\b", r"\bhct\b"],
    "mcv": [r"\bmcv\b", r"\bmean corpuscular volume\b"],
    "mch": [r"\bmch\b", r"\bmean corpuscular hemoglobin\b"],
    "mchc": [r"\bmchc\b"],
    "fasting_glucose": [r"\bfasting\s+(?:blood\s+)?glucose\b", r"\bfbs\b", r"\bfasting\s+sugar\b", r"\bglucose\b"],
    "hba1c": [r"\bhba1c\b", r"\bglycated\s+haemoglobin\b", r"\bglycated\s+hemoglobin\b"],
    "total_cholesterol": [r"\btotal\s+cholesterol\b", r"\bcholesterol\s+total\b"],
    "ldl_cholesterol": [r"\bldl\s+cholesterol\b", r"\bldl-c\b", r"\bldl\b"],
    "hdl_cholesterol": [r"\bhdl\s+cholesterol\b", r"\bhdl-c\b", r"\bhdl\b"],
    "triglycerides": [r"\btriglycerides?\b"],
    "creatinine": [r"\bserum\s+creatinine\b", r"\bcreatinine\b"],
    "urea": [r"\bblood\s+urea(?:\s+nitrogen)?\b", r"\bbun\b", r"\burea\b"],
    "uric_acid": [r"\buric\s+acid\b"],
    "tsh": [r"\btsh\b", r"\bthyroid\s+stimulating\s+hormone\b"],
    "vitamin_d": [r"\bvitamin\s*d(?:\s*\(?25-oh\)?)?\b"],
    "alt": [r"\balt\b", r"\bsgpt\b"],
    "ast": [r"\bast\b", r"\bsgot\b"],
}

UNIT_PATTERN = re.compile(
    r"(?<![A-Za-z])(g/dL|gm/dL|mg/dL|mmol/L|ng/mL|pg/mL|mIU/L|uIU/mL|10\^3/uL|10\^6/uL|x10\^3/uL|×10³/μL|K/uL|M/uL|cells/uL|cells/cumm|U/L|IU/L|fL|pg|%)(?![A-Za-z])",
    re.IGNORECASE,
)

NUMBER_RE = r"\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?"


def _to_float(num_str: str) -> float | None:
    try:
        return float(num_str.replace(",", ""))
    except (TypeError, ValueError):
        return None


def _find_test(line: str) -> tuple[str | None, str | None]:
    lower = line.lower()
    for canonical, patterns in TEST_PATTERNS.items():
        for pat in patterns:
            match = re.search(pat, lower)
            if match:
                return canonical, line[match.start() : match.end()].strip()
    return None, None


def _extract_reference_range(text: str) -> tuple[float | None, float | None, str | None, str | None]:
    rng = re.search(rf"({NUMBER_RE})\s*(?:-|–|—|to)\s*({NUMBER_RE})", text, re.IGNORECASE)
    if rng:
        low, high = _to_float(rng.group(1)), _to_float(rng.group(2))
        if low is not None and high is not None and low <= high:
            return low, high, f"{rng.group(1)} - {rng.group(2)}", rng.group(0)

    ineq = re.search(rf"([<>]=?)\s*({NUMBER_RE})", text)
    if ineq:
        op, num = ineq.group(1), _to_float(ineq.group(2))
        if num is not None:
            if "<" in op:
                return None, num, f"{op} {ineq.group(2)}", ineq.group(0)
            if ">" in op:
                return num, None, f"{op} {ineq.group(2)}", ineq.group(0)

    return None, None, None, None


def _compare_range(val: float | None, low: float | None, high: float | None) -> str:
    if val is None:
        return "unknown"
    if low is not None and high is not None:
        if val < low:
            return "low"
        if val > high:
            return "high"
        return "normal"
    if high is not None:
        return "high" if val > high else "normal"
    if low is not None:
        return "low" if val < low else "normal"
    return "unknown"


def parse_report_text(raw_text: str) -> list[dict]:
    parsed: list[dict] = []
    lines = [re.sub(r"\s+", " ", line).strip() for line in (raw_text or "").splitlines() if line.strip()]

    for line in lines:
        canonical, label = _find_test(line)
        if not canonical:
            continue

        remainder = re.sub(re.escape(label or ""), "", line, count=1, flags=re.IGNORECASE).strip()
        ref_min, ref_max, ref_raw, ref_span = _extract_reference_range(remainder)

        cleaned_for_value = remainder.replace(ref_span, " ", 1) if ref_span else remainder
        val_match = re.search(rf"(?<![A-Za-z0-9.])({NUMBER_RE})(?![A-Za-z0-9]*-)", cleaned_for_value)
        raw_value = val_match.group(1) if val_match else None
        measured_value = _to_float(raw_value) if raw_value else None

        unit_match = UNIT_PATTERN.search(remainder)
        unit = unit_match.group(1) if unit_match else None

        range_status = _compare_range(measured_value, ref_min, ref_max)

        confidence = 0.0
        if measured_value is not None:
            confidence += 0.45
        if unit:
            confidence += 0.25
        if ref_raw:
            confidence += 0.30

        needs_review = measured_value is None or not unit or confidence < 0.70

        parsed.append(
            {
                "test_name": label,
                "canonical_test": canonical,
                "measured_value": measured_value,
                "raw_value": raw_value,
                "value_num": measured_value,
                "value_raw": raw_value,
                "unit": unit,
                "ref_min": ref_min,
                "ref_max": ref_max,
                "ref_low": ref_min,
                "ref_high": ref_max,
                "ref_raw": ref_raw,
                "range_status": range_status,
                "confidence": round(confidence, 2),
                "needs_review": 1 if needs_review else 0,
            }
        )

    return parsed


def parse_lab_report(raw_text: str) -> list[dict]:
    return parse_report_text(raw_text)
