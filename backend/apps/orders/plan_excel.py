"""
The factory's own Excel plan into برنامه تولید.

One sheet per Jalali month; days go down, five rows each; line 1..n across
under «روز» and again under «شب»; each block is ردیف | شماره سفارش | شرح | وضعیت.

The same order is written again on every day it runs, always with its whole
quantity. So number + size + quantity is one job, and each cell is one run.

The file says «OK», never how many were made. A job whose last day is OK
comes in as done **without a figure** (`unmeasured` in the ledger); nothing is
invented. Reading the same file again, or a newer one, adds only what is new.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, time

import openpyxl
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.core import audit, jalali
from apps.core.models import JALALI_MONTHS, AuditLog
from apps.orders import planning
from apps.orders.models import ProductionJob, ProductionRun
from apps.production.models import DimMachine, Shift

S = ProductionJob.Status
REASON = "ورود از اکسل برنامه تولید"
WEEKDAYS = ["دوشنبه", "سه شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]  # Monday first
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
#: «79-36 50400 عدد», with «جمبو» or a missing عدد now and then.
SPEC = re.compile(r"^(\d+)\s*[-*×]\s*(\d+)\s*(.*)$")
QTY = re.compile(r"(?:^|\s)(\d+)\s*(?:عدد|عذذ)?\s*$")


def _text(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = " ".join(str(v if v is not None else "").translate(DIGITS).replace("‌", " ").split())
    return "" if s.strip("-") == "" else s


def _describe(text: str) -> tuple[str, int]:
    """(title, quantity) — 0 when the cell names no quantity."""
    m = SPEC.match(text)
    if not m:
        return text, 0
    rest = m[3].strip()
    q = QTY.search(rest)
    qty = int(q[1]) if q else 0
    if q:
        rest = rest[:q.start()].strip()
    return f"{m[1]}×{m[2]}" + (f" {rest}" if rest else ""), qty


def _year(name: str) -> int:
    """From the file's name, else this year — checked against its weekdays."""
    m = re.search(r"1[34]\d\d", (name or "").translate(DIGITS))
    return int(m[0]) if m else jalali.from_gregorian(timezone.localdate())[0]


def read(file, name="") -> list[dict]:
    """Every filled cell of the file, in its order."""
    try:
        wb = openpyxl.load_workbook(file, data_only=True)
    except Exception:
        raise ValidationError("این فایل اکسل (xlsx) خوانده نشد.")
    year, months = _year(name), {str(m): i for i, m in enumerate(JALALI_MONTHS) if m}
    cells = []
    for ws in wb:
        month = months.get(_text(ws.title))
        if not month:
            continue
        rows = [[c.value for c in r] for r in ws.iter_rows(max_col=60)]
        head = next((i for i, r in enumerate(rows[:12]) if "شماره سفارش" in map(_text, r)), None)
        if head is None:
            raise ValidationError(f"برگه‌ی «{ws.title}» ستون «شماره سفارش» ندارد.")
        blocks, shift, line = [], Shift.DAY, None
        for c in range(len(rows[head])):
            for r in rows[:head]:
                v = _text(r[c])
                if v in ("روز", "شب"):
                    shift = Shift.DAY if v == "روز" else Shift.NIGHT
                elif v.isdigit():
                    line = int(v)
            if _text(rows[head][c]) == "شماره سفارش":
                blocks.append((c, shift, line))
        if any(b[2] is None for b in blocks):
            raise ValidationError(f"شماره‌ی دستگاه‌های برگه‌ی «{ws.title}» پیدا نشد.")

        day = None
        for i, r in enumerate(rows[head + 1:], head + 2):
            if _text(r[1]):
                where = f"برگه‌ی «{ws.title}»، ردیف {i}"
                try:
                    d = int(_text(r[1]))
                    day = jalali.to_gregorian(year, month, d)
                    if jalali.from_gregorian(day) != (year, month, d):
                        raise ValueError
                except ValueError:
                    raise ValidationError(f"{where}: تاریخ نامعتبر است.")
                said = _text(r[0])
                if said and said.replace(" ", "") != WEEKDAYS[day.weekday()].replace(" ", ""):
                    raise ValidationError(f"{where}: روز هفته با سال {year} نمی‌خواند. سال را در نام فایل بنویسید.")
            for c, shift, line in blocks:
                number, text, state = _text(r[c]), _text(r[c + 1]), _text(r[c + 2])
                if not (number or text or state):
                    continue
                title, qty = _describe(text or number)
                # «۴۷ گرم» or «تست رنگی» in the number column is a remark.
                if number and not number.isdigit():
                    if number not in title:
                        title = f"{title} · {number}"
                    number = ""
                cells.append({
                    "day": day, "shift": shift, "line": line, "sequence": int(_text(r[c - 1]) or 0) if _text(r[c - 1]).isdigit() else 0,
                    "number": number, "title": title[:150] or "بدون شرح", "qty": qty, "state": state,
                })
    if not cells:
        raise ValidationError("در این فایل برنامه‌ای پیدا نشد.")
    return cells


def _key(c: dict) -> str:
    return f"{c['number']}|{c['title']}|{c['qty']}"[:200]


@transaction.atomic
def load(file, user, name="", save=False) -> dict:
    """What the file would add; with `save`, add it."""
    planning.guard(user, "manage")
    cells = read(file, name)
    cutters = {m.code: m for m in DimMachine.objects.filter(kind=DimMachine.Kind.CUTTING)}
    lines = {n: cutters.get(f"cut-{n}") for n in {c["line"] for c in cells}}
    lost = [str(n) for n, m in lines.items() if m is None]
    if lost:
        raise ValidationError(f"دستگاه برش {'، '.join(lost)} در سامانه تعریف نشده است.")

    groups: dict[str, list[dict]] = {}
    for c in cells:
        groups.setdefault(_key(c), []).append(c)
    known = {j.excel_key: j for j in ProductionJob.objects.select_for_update().filter(excel_key__in=groups)}
    have = set(ProductionRun.objects.filter(job__in=known.values()).values_list("job_id", "date", "machine_id", "shift"))
    read_before = {j.pk: set(j.excel_cells) for j in known.values()}

    out = Counter(cells=len(cells), jobs=0, runs=0, updated=0, done=0, open=0, repeated=0, no_number=0, no_qty=0)
    for key, group in groups.items():
        last = max(c["day"] for c in group)
        ok = [c for c in group if c["state"].upper() == "OK"]
        done = any(c["day"] == last for c in ok)
        status = S.DONE if done else S.RUNNING if ok else S.SCHEDULED
        out["done" if done else "open"] += 1
        out["no_number"] += not group[0]["number"]
        out["no_qty"] += not group[0]["qty"]

        job = known.get(key)
        new = job is None
        if new:
            out["jobs"] += 1
            c = group[0]
            job = ProductionJob(excel_key=key, plan_no=c["number"][:24], title=c["title"], qty=c["qty"],
                                no_order_reason=REASON)
        # The file never overrules what was decided or recorded here.
        elif job.status in (status, S.CANCELLED) or job.finished_by_id or job.outputs.exists():
            status = job.status
        else:
            out["updated"] += 1
        slots: dict[tuple, list[dict]] = {}
        for c in group:
            slots.setdefault((c["day"], lines[c["line"]].pk, c["shift"]), []).append(c)
        names = {slot: f"{slot[0]}|{slot[1]}|{slot[2]}" for slot in slots}
        seen = read_before.get(job.pk, set())
        job.excel_cells = sorted(seen | set(names.values()))
        if save and not new and job.status == status and len(job.excel_cells) > len(seen):
            job.save(update_fields=["excel_cells", "updated_at"])
        if save and (new or job.status != status):
            job.status = status
            # Not done any more when a newer file goes on with it.
            job.finished_at = timezone.make_aware(datetime.combine(last, time(12))) if status == S.DONE else None
            job.save()
            audit.log(user, job, AuditLog.Action.CREATE if new else AuditLog.Action.UPDATE,
                      {"text": REASON, "status": str(status)})

        runs = []
        for (day, machine, shift), same in slots.items():
            if names[(day, machine, shift)] in seen or (job.pk, day, machine, shift) in have:
                continue
            out["runs"] += 1
            out["repeated"] += len(same) - 1
            note = [f"وضعیت در اکسل: {c['state']}" for c in same if c["state"] and c["state"].upper() != "OK"]
            if len(same) > 1:
                note.append(f"{len(same)} بار در اکسل")
            runs.append(ProductionRun(job=job, date=day, machine_id=machine, shift=shift,
                                      sequence=same[0]["sequence"], note=" · ".join(note), created_by=user))
        if save:
            ProductionRun.objects.bulk_create(runs)
    days = [c["day"] for c in cells]
    return {**out, "from": min(days).isoformat(), "to": max(days).isoformat(), "saved": save}
