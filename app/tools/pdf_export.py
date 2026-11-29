"""Pure-Python PDF generator for day-by-day tabular travel itineraries."""

from __future__ import annotations

import re
from typing import Any

from fpdf import FPDF


def _ascii_safe(text: Any) -> str:
    """Normalize Unicode punctuation/symbols so built-in Helvetica renders cleanly."""
    s = str(text or "")
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "*",
        "\u2192": "->",
        "\u00b7": "|",
        "\u2026": "...",
    }
    for src, dst in replacements.items():
        s = s.replace(src, dst)
    return s.encode("latin-1", "replace").decode("latin-1")


def build_itinerary_pdf_filename(
    destination: str, start_date: str, end_date: str
) -> str:
    """Format PDF filename as `cityname-fromdate-todate.pdf`."""
    city_part = (destination or "trip").split(",")[0].strip().lower()
    city_slug = re.sub(r"[^a-z0-9]+", "-", city_part).strip("-") or "trip"
    s_date = re.sub(r"[^0-9\-]", "", str(start_date or "").strip()) or "start"
    e_date = re.sub(r"[^0-9\-]", "", str(end_date or "").strip()) or "end"
    return f"{city_slug}-{s_date}-{e_date}.pdf"


def generate_itinerary_pdf_bytes(
    *,
    trip_title: str,
    rows: list[dict[str, Any]],
    trip_profile: dict[str, Any] | None = None,
) -> bytes:
    """Render a landscape A4 PDF with grouped day-by-day itinerary tables."""
    profile = trip_profile or {}
    currency = _ascii_safe(profile.get("currency", "USD"))
    destination = _ascii_safe(profile.get("destination", ""))
    stay_location = _ascii_safe(profile.get("stay_location", ""))
    start_date = _ascii_safe(profile.get("start_date", ""))
    end_date = _ascii_safe(profile.get("end_date", ""))
    total_budget = float(profile.get("total_budget", 0) or 0)
    total_spent = sum(float(r.get("estimated_cost", 0) or 0) for r in rows)

    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    # Header banner
    pdf.set_fill_color(15, 118, 110)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(
        0,
        12,
        f"  {_ascii_safe(trip_title or 'Travel Itinerary')}",
        new_x="LMARGIN",
        new_y="NEXT",
        fill=True,
    )
    pdf.ln(3)

    # Trip summary metadata
    pdf.set_text_color(40, 50, 65)
    pdf.set_font("Helvetica", "", 10)
    meta_parts: list[str] = []
    if destination:
        meta_parts.append(f"Destination: {destination}")
    if stay_location:
        meta_parts.append(f"Staying at: {stay_location}")
    if start_date and end_date:
        meta_parts.append(f"Dates: {start_date} to {end_date}")
    if total_budget > 0:
        meta_parts.append(
            f"Budget: {total_spent:.2f} / {total_budget:.2f} {currency} "
            f"(Remaining: {max(0.0, total_budget - total_spent):.2f} {currency})"
        )
    if meta_parts:
        pdf.multi_cell(0, 6, "  |  ".join(meta_parts))
        pdf.ln(3)

    # Group rows by day_number
    by_day: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        day_num = int(row.get("day_number", 1))
        by_day.setdefault(day_num, []).append(row)

    headers = [
        "Time Slot",
        "Place / Restaurant",
        "Category",
        "Opening Hours & Days",
        "Distance & Transit",
        f"Cost ({currency})",
        f"Left ({currency})",
        "Group & Dietary Notes",
    ]
    col_widths = [26, 44, 22, 42, 36, 20, 20, 67]  # Total = 277mm (A4 landscape usable)

    for day_num in sorted(by_day):
        day_rows = by_day[day_num]
        first = day_rows[0]
        day_heading = (
            f"Day {day_num} - {_ascii_safe(first.get('weekday', ''))} "
            f"({_ascii_safe(first.get('date_str', ''))})"
        )

        pdf.set_text_color(15, 118, 110)
        pdf.set_font("Helvetica", "B", 12)
        pdf.cell(0, 8, day_heading, new_x="LMARGIN", new_y="NEXT")

        pdf.set_text_color(30, 41, 59)
        pdf.set_font("Helvetica", "", 8)
        with pdf.table(
            col_widths=col_widths,
            line_height=5,
            borders_layout="HORIZONTAL_LINES",
            cell_fill_color=(248, 246, 242),
            cell_fill_mode="ROWS",
        ) as table:
            hdr_row = table.row()
            pdf.set_font("Helvetica", "B", 8)
            for h in headers:
                hdr_row.cell(_ascii_safe(h))
            pdf.set_font("Helvetica", "", 8)
            for r in day_rows:
                row_obj = table.row()
                hours = f"{r.get('opening_hours', '')} ({r.get('open_days', '')})"
                dist = f"{r.get('distance_from_previous', '')} (~{r.get('travel_time_minutes', 0)}m)"
                row_obj.cell(_ascii_safe(r.get("time_slot", "")))
                row_obj.cell(_ascii_safe(r.get("place_name", "")))
                row_obj.cell(_ascii_safe(r.get("category", "")))
                row_obj.cell(_ascii_safe(hours))
                row_obj.cell(_ascii_safe(dist))
                row_obj.cell(f"{float(r.get('estimated_cost', 0) or 0):.2f}")
                row_obj.cell(f"{float(r.get('running_budget_remaining', 0) or 0):.2f}")
                row_obj.cell(_ascii_safe(r.get("group_and_dietary_notes", "-")))
        pdf.ln(4)

    pdf.set_text_color(100, 116, 139)
    pdf.set_font("Helvetica", "I", 8)
    pdf.cell(
        0,
        6,
        "Note: Informational itinerary only - no bookings, ticket holds, or reservations were made.",
    )
    return bytes(pdf.output())
