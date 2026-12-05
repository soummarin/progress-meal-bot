from __future__ import annotations
from .models import MEAL_AR, Outcome, RunReport

NAMES = {"breakfast": "Breakfast", "lunch": "Lunch", "dinner": "Dinner"}


def format_report(rep: RunReport) -> str:
    groups = {o: [] for o in Outcome}
    for i in rep.items:
        groups[i.outcome].append(i)
    L = ["Progress Meal Bot — Daily Report", "",
         f"Date: {rep.run_date.isoformat()}", f"Execution: {rep.started.strftime('%H:%M')}",
         f"Mode: {'DRY RUN (nothing booked)' if rep.dry_run else 'LIVE'}",
         f"Restaurant: {rep.restaurant}", ""]

    def sec(title, outcome, with_detail=False):
        if groups[outcome]:
            L.append(title + ":")
            for i in groups[outcome]:
                d = f" — {i.detail}" if with_detail and i.detail else ""
                L.append(f"- {NAMES[i.key.meal.value]} — {i.key.date.isoformat()}{d}")
            L.append("")
    sec("Verified reservations", Outcome.VERIFIED)
    sec("Would book (dry run)", Outcome.WOULD_BOOK)
    sec("Already booked", Outcome.ALREADY_BOOKED)
    sec("Skipped (not eligible)", Outcome.NOT_ELIGIBLE, True)
    sec("Conflicts (other restaurant)", Outcome.CONFLICT, True)
    sec("Verification uncertain", Outcome.UNCERTAIN, True)
    sec("Failed", Outcome.FAILED, True)
    if rep.error:
        L += [f"Error: {rep.error}", ""]
    L.append(f"Status: {rep.status}")
    return "\n".join(L)
