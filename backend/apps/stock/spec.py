"""
«همان کالا» — when are two rolls the same thing?

The catalogue cannot say: «240 - 79», «79 - 240» and «79-240 ساده» are three
codes for one roll, and none of them knows its grammage or its paper. So every
road into the store — an order row, a production job, a form, an Excel row —
is read into a `Spec`, and only specs are compared.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from apps.orders.models import PLAIN, Item

_FOLD = str.maketrans({
    "ي": "ی", "ك": "ک", "ة": "ه", "ۀ": "ه", "أ": "ا", "إ": "ا", "\u200c": " ", "\u200f": "", "\u200e": "",
    **{d: str(i) for i, d in enumerate("۰۱۲۳۴۵۶۷۸۹")}, **{d: str(i) for i, d in enumerate("٠١٢٣٤٥٦٧٨٩")},
})
#: One name typed several ways.
_ALIAS = (("سورمه", "سرمه"), ("هانسول", "هانسو"), ("هانسل", "هانسو"))
#: Says what every roll is, not which paper.
_GENERIC_PAPER = {"", "حرارتی", "کاغذحرارتی", "معمولی", "ساده"}
#: Not thermal at all: never the same as, nor like, a thermal roll.
_OTHER_PAPER = {"تحریر", "کاربنلس"}
_MODELS = (("بنکیت", "بنکیت"), ("وینکور", "وینکور"), ("ان سی آر", "NCR"), ("ncr", "NCR"),
           ("جی آر جی", "GRG"), ("grg", "GRG"), ("هیوسانگ", "هیوسانگ"), ("دیبولد", "دیبولد"))
_PLAIN = {"", PLAIN, "بدون چاپ", "ندارد", "-"}


def norm(text) -> str:
    """Letters, digits and spaces folded, for reading."""
    return re.sub(r"\s+", " ", str(text or "").translate(_FOLD)).strip()


def squash(text) -> str:
    """Folded down to letters and digits, for comparing."""
    s = re.sub(r"[^\w]+", "", norm(text).lower())
    for a, b in _ALIAS:
        s = s.replace(a, b)
    return s


def design_key(text) -> str:
    """«داروخانه -رنگ آبی» is «طرح داروخانه آبی»: the words, not their order."""
    if norm(text) in _PLAIN:
        return ""
    words = {squash(w) for w in re.split(r"[^\w]+", norm(text))} - {"", "رنگ", "طرح", "چاپی", "چاپ"}
    return " ".join(sorted(words)) or squash(text)


def paper_parts(text) -> tuple[str, str]:
    """(brand, code): «کانارکس 04n» → («کانارکس», «04n»)."""
    s = squash(text)
    if s in _GENERIC_PAPER:
        return "", ""
    m = re.match(r"(\D+)(.*)", s)
    return (m.group(1), m.group(2)) if m else ("", s)


@dataclass(frozen=True)
class Spec:
    kind: str = Item.ROLL
    width_mm: int | None = None
    length_m: int | None = None
    height_mm: int | None = None
    label_rows: int | None = None
    labels_per_roll: int | None = None
    grammage: int | None = None
    paper: str = ""
    design: str = ""
    model: str = ""
    core_mm: int | None = None
    name: str = ""
    #: Printed, and nobody wrote what: cannot be told to be the same as anything.
    unnamed_print: bool = False

    @property
    def sized(self) -> bool:
        return bool(self.width_mm and (self.height_mm if self.kind == Item.LABEL else self.length_m))

    @property
    def key(self) -> str:
        paper = squash(self.paper) if self.kind != Item.ROLL else "".join(paper_parts(self.paper))
        bits = [self.kind, self.width_mm, self.length_m, self.height_mm,
                (self.label_rows or 1) if self.kind == Item.LABEL else None, self.labels_per_roll, self.grammage,
                paper, design_key(self.design), squash(self.model), self.core_mm,
                "" if self.sized else squash(self.name)]
        return "|".join("" if b is None else str(b) for b in bits)[:300]


FIELDS = ("kind", "width_mm", "length_m", "height_mm", "label_rows", "labels_per_roll", "grammage",
          "paper", "design", "model", "core_mm", "name")


def of_item(item) -> Spec:
    return Spec(**{f: getattr(item, f) for f in FIELDS})


def from_name(name: str) -> dict:
    """What only the product's name says: its machine and its core."""
    s = norm(name).lower()
    core = re.search(r"لوله\s*(\d+)", s)
    return {"model": next((v for k, v in _MODELS if k in s), ""), "core_mm": int(core.group(1)) if core else None}


def _named_design(name: str) -> str:
    """«79 - 35 چاپی زرد» → «زرد». A machine's name or a core is not a design."""
    s = norm(name)
    if "چاپی" not in s:
        return ""
    tail = re.sub(r"لوله\s*\d+", " ", s.split("چاپی", 1)[1])
    for k, _ in _MODELS:
        tail = re.sub(re.escape(k), " ", tail, flags=re.I)
    return re.sub(r"\s+", " ", re.sub(r"[-_/*]+", " ", tail)).strip()


def of_order(data) -> Spec:
    """An order row — an `OrderLine`, or the same fields as the form has them."""
    get = data.get if isinstance(data, dict) else lambda f, d=None: getattr(data, f, d)

    def num(f):
        try:
            return int(get(f) or 0) or None
        except (TypeError, ValueError):
            return None

    label = norm(get("product_label"))
    kind = get("item") or Item.ROLL
    size = {f: num(f) for f in ("width_mm", "length_m", "height_mm", "label_rows", "labels_per_roll")}
    paper = norm(get("paper_type"))
    # Labels typed on the roll form, before there was «فرم لیبل».
    if kind == Item.ROLL and ("لیبل" in label or "ریبون" in label):
        from apps.orders.views import _parse_label

        got = _parse_label(label)
        kind = str(got["item"])
        size = {f: size[f] or got[f] for f in size}
        paper = got["paper_type"] or paper
    text = norm(get("print_text"))
    design = "" if text in _PLAIN else text
    printed = "چاپ" in norm(get("print_type")) or "بلک" in norm(get("print_type")) or "چاپی" in label
    if not design and printed:
        design = "بلک" if "بلک" in norm(get("print_type")) else _named_design(label)
    size["length_m"] = None if kind == Item.LABEL else size["length_m"]
    spec = Spec(
        kind=str(kind), grammage=num("grammage") if kind == Item.ROLL else None, paper=paper, design=design,
        **size, **(from_name(label) if kind == Item.ROLL else {}),
        unnamed_print=printed and not design,
    )
    return spec if spec.sized else Spec(**{**spec.__dict__, "name": label or Item(spec.kind).label})


def of_line(line) -> Spec:
    """The row as made or stocked for it: a print nobody named is that order's own."""
    spec = of_order(line)
    if spec.unnamed_print:
        return Spec(**{**spec.__dict__, "design": f"چاپی {line.sheet.number or line.sheet_id}-{line.row}",
                       "unnamed_print": False})
    return spec


def of_title(title: str, paper: str = "", design: str = "") -> Spec:
    """A job no order asked for says «79×36», and little else."""
    from apps.orders.views import _parse_size

    w, length = _parse_size(title)
    return Spec(width_mm=w, length_m=length, paper=paper, design=design or _named_design(title),
                name="" if w and length else norm(title) or Item.ROLL.label, **from_name(title))


# -- comparing ----------------------------------------------------------------

SAME, SIMILAR = "same", "similar"
_NEAR = 0.15  # متراژ or count per roll this close is worth showing


def match(want: Spec, have: Spec) -> tuple[str, list[str]]:
    """
    (level, differences). «same» may be promised to the customer; «similar» is
    only shown, with what differs said, for a person to decide; "" is another
    item. Someone's print is never offered to another, nor plain for printed.
    """
    if want.key == have.key:
        return SAME, []
    if want.kind != have.kind or not want.sized or not have.sized:
        return "", []
    if want.width_mm != have.width_mm or want.unnamed_print or design_key(want.design) != design_key(have.design):
        return "", []
    diff: list[str] = []

    def near(label, a, b) -> bool:
        if a == b:
            return True
        if a and b and abs(a - b) > a * _NEAR:
            return False
        diff.append(f"{label} {b or 'نامعلوم'} به‌جای {a}" if a else f"{label} {b}؛ در سفارش نیامده")
        return True

    if want.kind == Item.LABEL:
        if (want.height_mm, want.label_rows or 1) != (have.height_mm, have.label_rows or 1):
            return "", []
        if want.paper and have.paper and squash(want.paper) != squash(have.paper):
            return "", []
        if squash(want.paper) != squash(have.paper):
            diff.append(f"جنس {have.paper or 'نامعلوم'}")
        if not near("تعداد در رول", want.labels_per_roll, have.labels_per_roll):
            return "", []
        return (SIMILAR if diff else SAME), diff

    if not near("متراژ", want.length_m, have.length_m):
        return "", []
    if want.kind == Item.RIBBON:
        if want.paper and have.paper and squash(want.paper) != squash(have.paper):
            return "", []
        if squash(want.paper) != squash(have.paper):
            diff.append(f"جنس {have.paper or 'نامعلوم'}")
        return (SIMILAR if diff else SAME), diff

    for label, a, b in (("دستگاه", want.model, have.model), ("لوله", want.core_mm, have.core_mm)):
        if a and b and squash(a) != squash(b):
            return "", []
        if (a or b) and not (a and b):
            diff.append(f"{label} {b or 'نامعلوم'}" + (f" به‌جای {a}" if a else "؛ در سفارش نیامده"))
    if want.grammage != have.grammage:
        diff.append(f"گرماژ {have.grammage or 'نامعلوم'} به‌جای {want.grammage}" if want.grammage
                    else f"گرماژ {have.grammage}؛ در سفارش نیامده")
    (wb, wc), (hb, hc) = paper_parts(want.paper), paper_parts(have.paper)
    if (wb in _OTHER_PAPER) != (hb in _OTHER_PAPER) or (wb in _OTHER_PAPER and wb != hb):
        return "", []
    # «حرارتی» names no brand, so any brand answers it; «کانارکس» no code.
    if (wb or wc) and (wb != hb or (wc and wc != hc)):
        diff.append(f"کاغذ {have.paper or 'نامعلوم'} به‌جای {want.paper}")
    return (SIMILAR if diff else SAME), diff


def title(s) -> str:
    """How an item reads on every screen. Digits stay Latin; the page turns them."""
    if not Spec(**{f: getattr(s, f) for f in FIELDS}).sized:
        head = s.name or Item(s.kind).label
    else:
        head = f"{Item(s.kind).label} {s.width_mm}×{s.height_mm if s.kind == Item.LABEL else s.length_m}"
    parts = [head]
    if s.kind == Item.LABEL:
        parts.append(f"{s.label_rows or 1} ردیفه")
        if s.labels_per_roll:
            parts.append(f"{s.labels_per_roll} تایی")
    if s.grammage:
        parts.append(f"{s.grammage} گرم")
    if s.paper and squash(s.paper) not in (_GENERIC_PAPER if s.kind == Item.ROLL else ()):
        parts.append(s.paper)
    if s.model:
        parts.append(s.model)
    if s.core_mm:
        parts.append(f"لوله {s.core_mm}")
    if s.design:
        parts.append(s.design)
    return " · ".join(parts)
