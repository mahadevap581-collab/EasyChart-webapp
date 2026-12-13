import json
from pathlib import Path

GLOSSARY_PATH = Path(__file__).resolve().parent.parent / "data" / "lab_glossary.json"

NON_DIAGNOSTIC_REMINDER = (
    "For informational purposes only—this does not diagnose any condition or replace advice from a qualified healthcare professional."
)


def _load_glossary() -> dict:
    if not GLOSSARY_PATH.exists():
        return {}
    try:
        with GLOSSARY_PATH.open("r", encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def explain_test_item(test_row: dict, glossary: dict | None = None) -> dict:
    glossary = glossary if glossary is not None else _load_glossary()
    canonical = (test_row.get("canonical_test") or "").strip().lower()
    entry = glossary.get(canonical, {}) if isinstance(glossary, dict) else {}

    display_name = entry.get("display_name") or test_row.get("test_name") or "Lab Test"
    what_it_measures = entry.get(
        "what_it_measures",
        "A laboratory measurement recorded on your uploaded report.",
    )
    status = (test_row.get("range_status") or "unknown").strip().lower()

    if status == "low":
        range_note = entry.get(
            "low_note",
            "This value is below the reference range printed on the report.",
        )
    elif status == "high":
        range_note = entry.get(
            "high_note",
            "This value is above the reference range printed on the report.",
        )
    elif status == "normal":
        range_note = entry.get(
            "normal_note",
            "This value is within the reference interval printed on your report.",
        )
    else:
        range_note = (
            "Reference comparison could not be completed automatically; please verify the printed value and range on your report."
        )

    return {
        "display_name": display_name,
        "what_it_measures": what_it_measures,
        "range_note": range_note,
        "disclaimer": NON_DIAGNOSTIC_REMINDER,
    }


def build_report_summary(test_items: list[dict]) -> dict:
    total = len(test_items)
    out_of_range = sum(
        1 for t in test_items if (t.get("range_status") or "").strip().lower() in {"low", "high"}
    )
    needs_review = sum(1 for t in test_items if int(t.get("needs_review") or 0) == 1)

    if total == 0:
        overview = (
            "No supported lab test rows were automatically extracted from this file. You can check the extracted text and try a clearer scan or PDF if needed."
        )
    else:
        overview = (
            f"Extracted {total} recognized test item(s): {out_of_range} marked outside the printed reference interval and {needs_review} flagged for manual review."
        )

    return {
        "total_tests": total,
        "out_of_range_count": out_of_range,
        "needs_review_count": needs_review,
        "overview": overview,
        "disclaimer": NON_DIAGNOSTIC_REMINDER,
    }