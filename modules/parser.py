import re

TEST_PATTERNS = {
    "hemoglobin": [r"\bhemoglobin\b", r"\bhaemoglobin\b", r"\bhb\b", r"\bhgb\b"],
    "wbc": [r"\bwbc\b", r"\bwhite blood cell(?:s)?\b", r"\btotal leucocyte count\b", r"\btlc\b"],
    "rbc": [r"\brbc\b", r"\bred blood cell(?:s)?\b"],
    "platelets": [r"\bplatelet(?:s)?(?:\s+count)?\b", r"\bplt\b"],
    "fasting_glucose": [r"\bfasting\s+(?:blood\s+)?glucose\b", r"\bfbs\b", r"\bfasting\s+sugar\b"],
    "hba1c": [r"\bhba1c\b", r"\bglycated\s+haemoglobin\b", r"\bglycated\s+hemoglobin\b"],
    "total_cholesterol": [r"\btotal\s+cholesterol\b", r"\bcholesterol\s+total\b"],
    "creatinine": [r"\bserum\s+creatinine\b", r"\bcreatinine\b"],
}

UNIT_PATTERN = re.compile(
    r"\b(g/dL|gm/dL|mg/dL|mmol/L|%|10\^3/uL|10\^6/uL|x10\^3/uL|cells/uL|U/L|IU/L)\b",
    re.IGNORECASE,
)


def _find_test(line: str) -> tuple[str | None, str | None]:
    lower = line.lower()
    for canonical, patterns in TEST_PATTERNS.items():
        for pat in patterns:
            match = re.search(pat, lower)
            if match:
                return canonical, line[match.start() : match.end()].strip()
    return None, None


def _extract_reference_range(text: str) -> tuple[float | None, float | None, str | None]:
    rng = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)", text)
    if rng:
        low, high = float(rng.group(1)), float(rng.group(2))
        if low <= high:
            return low, high, f"{low} - {high}"

    ineq = re.search(r"([<>]=?)\s*(\d+(?:\.\d+)?)", text)
    if ineq:
        op, num = ineq.group(1), float(ineq.group(2))
        if "<" in op:
            return None, num, f"{op} {num}"
        if ">" in op:
            return num, None, f"{op} {num}"

    return None, None, None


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
    parsed = []
    lines = [re.sub(r"\s+", " ", line).strip() for line in raw_text.splitlines() if line.strip()]

    for line in lines:
        canonical, label = _find_test(line)
        if not canonical:
            continue

        remainder = re.sub(re.escape(label or ""), "", line, count=1, flags=re.IGNORECASE).strip()
        ref_min, ref_max, ref_raw = _extract_reference_range(remainder)

        cleaned_for_value = remainder.replace(ref_raw, "") if ref_raw else remainder
        val_match = re.search(r"\b(\d+(?:\.\d+)?)\b", cleaned_for_value)
        measured_value = float(val_match.group(1)) if val_match else None
        raw_value = val_match.group(1) if val_match else None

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