"""
فهم سؤال — turning what a manager actually types into what «بپرس» can read.

People do not type «فروش به تفکیک استان در شهریور ۱۴۰۵». They type «فروشمون
تو شهریور چقد بود»، «کدوم استانا بیشتر خریدن»، «فروس همگار»، «سلام اوضاع
چطوره». This module sits in front of :mod:`apps.dashboards.ask` and rewrites
the question into the vocabulary the parser knows, in four steps:

1. **clean** — Arabic letters, digits, half-spaces, diacritics, stretched
   letters («فروووش»), stray punctuation;
2. **rephrase** — colloquial and spoken forms to the written ones («چقد»,
   «فروختیم», «کدوم», «تهرون», «پول اومد»), and a few English words;
3. **spell** — a word one or two keystrokes from a word the parser knows is
   read as that word («فروس» → «فروش», «همگار» → «همکار»), unless it is a name
   in the database; each correction is reported so the answer can say what it
   assumed;
4. **intent** — greetings, thanks, «چه کاری از دستت برمیاد»، «گزارش بده»،
   «چیکار کنیم» are recognised as conversation, not as figures.

Nothing is sent anywhere: it is rules and an edit distance, run on the server.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_ARABIC = str.maketrans({"ي": "ی", "ى": "ی", "ئ": "ی", "ك": "ک", "ة": "ه", "ۀ": "ه",
                         "أ": "ا", "إ": "ا", "ٱ": "ا", "ؤ": "و", "‌": " ", "ـ": ""})
_MARKS = re.compile(r"[ً-ٰٟ]")          # اعراب
_STRETCH = re.compile(r"(\w)\1{2,}")                   # «فروووش» → «فروش»
_PUNCT = re.compile(r"[!؟?،,.:;«»\"'()\[\]{}…\-_/\\]+")


def clean(text: str) -> str:
    text = (text or "").translate(_DIGITS).translate(_ARABIC).lower()
    text = _MARKS.sub("", text)
    text = _STRETCH.sub(r"\1", text)
    text = _PUNCT.sub(lambda m: " " if m.group(0) not in "؟?" else " ؟ ", text)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------
# 2. Rephrasing — spoken Persian to the words the parser reads
# ---------------------------------------------------------------------------

#: (pattern, replacement), applied in order on whole words. Spoken endings
#: first («فروشمون» → «فروش»), then verbs and phrases.
REPHRASE: list[tuple[str, str]] = [
    # possessive / plural endings on the measures and breakdowns
    (r"\b(فروش|سود|تولید|ضایعات|هزینه|خرید|وصولی|مطالبات|پرداخت|دریافت|تارگت)(مون|تون|شون|امون|هامون|ها|های|هاش|ای|ش)\b", r"\1"),
    (r"\b(استان|کارشناس|فروشنده|خط|دستگاه|تیم|کانال|بانک|سرفصل|مشتری|محصول|تامین ?کننده|کالا)(ها|های|ا|هامون|امون|ای)\b", r"\1"),
    # spoken verbs → the measure
    (r"\b(فروختیم|فروختن|فروختند|فروخته ?شده|فروش ?رفته|فروش ?رفت)\b", "فروش"),
    (r"\b(تولید ?کردیم|تولید ?شده|ساختیم)\b", "تولید"),
    (r"\b(خریدیم|خرید ?کردیم|خریداری ?شده|سفارش ?خرید)\b", "خرید"),
    (r"\b(سود ?کردیم|درآمد ?خالص|سوددهی)\b", "سود"),
    (r"\b(پول ?(اومد|آمد|گرفتیم|دستمون ?رسید)|وصول ?شد(ه)?|وصولی ?ها|نقد ?شد)\b", "وصولی"),
    (r"\b(طلب(ها|امون|مون)?|بدهی ?مشتری(ها|ا)?|بدهکاری|بدهی ?ها)\b", "مطالبات"),
    (r"\b(معوق(ه|ات)?|سررسید ?گذشته|دیرکرد|عقب ?افتاده)\b", "معوق"),
    (r"\b(خرج(ها|امون|مون)?|مخارج)\b", "پرداخت"),
    (r"\b(دور ?ریز|ضایعاتی|پرت|هدر ?رفت)\b", "ضایعات"),
    (r"\b(توقف(ات)?|خوابیدگی|خوابیده|خراب ?بود|از ?کار ?افتاد(ه|ن)?|بیکار ?بود|خواب ?ها)\b", "خواب"),
    (r"\b(هدف|سهمیه|برنامه ?فروش)\b", "تارگت"),
    (r"\b(درامد|درآمد ?فروش)\b", "فروش"),
    # question words
    (r"\b(چقد(ر|ه)?|چند ?تا|چنده|چه ?قدر|چه ?مقدار|میزان)\b", "چقدر"),
    (r"\b(کدوم(ها|ا|یکی)?|کدومش|کدومشون|کدام(ها|یک)?)\b", "کدام"),
    (r"\b(واسه ?چی|برا ?چی|برای ?چی|چرا ?اینطوری|چطور ?شد ?که|علتش|دلیلش)\b", "چرا"),
    (r"\b(کی ?از ?همه ?بیشتر|از ?همه ?بیشتر|بیشتر ?از ?همه|بیشترین(ها|ا)?|بیشتری(ن)?|بهترین(ها|ا)?|برترین(ها|ا)?|ماکسیمم|تاپ)\b", "بیشترین"),
    (r"\b(کی ?از ?همه ?کمتر|از ?همه ?کمتر|کمتر ?از ?همه|کمترین(ها|ا)?|بدترین(ها|ا)?|ضعیف ?ترین(ها|ا)?|مینیمم)\b", "کمترین"),
    (r"\b(بزرگ ?ترین|درشت ?ترین|عمده)\b", "بیشترین"),
    # time
    (r"\b(ماه ?پیش|ماه ?قبلی|ماه ?گذشته ?ش|قبلی ?ش)\b", "ماه قبل"),
    (r"\b(ماه ?بعدی|ماه ?بعدش|بعدیش|بعدش)\b", "ماه بعد"),
    (r"\b(سال ?پیش|سال ?قبلی|پارسالی|پارسال ?همین ?موقع)\b", "پارسال"),
    (r"\b(امسالی|سال ?جاری|از ?اول ?سال ?تا ?حالا|تا ?حالا ?امسال)\b", "امسال"),
    (r"\b(این ?ماهی|ماه ?جاری|همین ?ماه ?جاری|الان)\b", "این ماه"),
    (r"\b(چند ?ماه ?(اخیر|گذشته)|این ?چند ?ماه|ماه ?های ?اخیر)\b", "روند 6 ماه اخیر"),
    (r"\b(روند ?ش|ترند|نمودار|سیر)\b", "روند"),
    (r"\b(مقایسه ?کن|مقایسش ?کن|در ?مقابل|vs|ورسوس)\b", "مقایسه"),
    (r"\b(تفکیکی|جدا ?جدا|به ?تفکیکِ|بر ?اساس|بر ?حسب|بر ?پایه)\b", "به تفکیک"),
    # common spoken forms of names the database writes formally
    (r"\bتهرون\b", "تهران"), (r"\bاصفون\b", "اصفهان"), (r"\bاصفان\b", "اصفهان"),
    (r"\bمشهد\b", "خراسان رضوی"), (r"\bشیراز\b", "فارس"), (r"\bتبریز\b", "آذربایجان شرقی"),
    (r"\bکرج\b", "البرز"), (r"\bاهواز\b", "خوزستان"), (r"\bرشت\b", "گیلان"),
    (r"\bبچه ?ها(ی ?فروش)?\b", "کارشناس"), (r"\bفروشنده ?ها\b", "کارشناس"),
    (r"\bشهر(ها|ا)?\b", "استان"),
    (r"\b(دستگاه|ماشین) ?(ها|ا)\b", "خط"),
    # English
    (r"\bsales?\b", "فروش"), (r"\brevenue\b", "فروش"), (r"\bprofit\b", "سود"),
    (r"\bproduction\b", "تولید"), (r"\boutput\b", "تولید"), (r"\bwaste\b", "ضایعات"),
    (r"\btarget\b", "تارگت"), (r"\bcosts?\b", "هزینه"), (r"\bdowntime\b", "خواب"),
    (r"\bpurchases?\b", "خرید"), (r"\bcustomers?\b", "مشتری"), (r"\breport\b", "گزارش"),
    (r"\btrend\b", "روند"), (r"\bwhy\b", "چرا"), (r"\bby\b", "به تفکیک"),
    (r"\bprovinces?\b", "استان"), (r"\b(employees?|sales ?people|reps?)\b", "کارشناس"),
    (r"\b(lines?|machines?)\b", "خط"), (r"\bsuppliers?\b", "تامین کننده"),
    (r"\blast month\b", "ماه قبل"), (r"\bthis month\b", "این ماه"), (r"\blast year\b", "پارسال"),
]
_REPHRASE = [(re.compile(p), r) for p, r in REPHRASE]


def rephrase(text: str) -> str:
    for pattern, repl in _REPHRASE:
        text = pattern.sub(repl, text)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------
# 3. Spelling — keystroke slips in the words the parser reads
# ---------------------------------------------------------------------------

#: Words worth correcting *towards*. Built from the parser's own vocabulary
#: plus the question words; a word is only ever corrected into one of these.
KEYWORDS = {
    "فروش", "سود", "حاشیه", "تولید", "ضایعات", "هزینه", "دریافت", "پرداخت", "نقدینگی",
    "وصولی", "مطالبات", "تارگت", "تحقق", "تناژ", "خرید", "تامین", "کننده", "کالا",
    "مشتری", "محصول", "فاکتور", "پیش فاکتور", "معوق", "خواب", "شاخص", "معادل", "وزنی",
    "استان", "کارشناس", "فروشنده", "تیم", "کانال", "دستگاه", "سرفصل", "بانک", "همکار",
    "بانکی", "سازمانی",
    "بیشترین", "کمترین", "کدام", "چقدر", "چرا", "روند", "مقایسه", "تفکیک", "نسبت",
    "پارسال", "امسال", "فصل", "بهار", "تابستان", "پاییز", "زمستان", "اخیر", "گذشته",
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر",
    "دی", "بهمن", "اسفند", "گزارش", "خلاصه", "وضعیت", "پیشنهاد", "جدید",
    "سفارش", "برنامه", "بدهکار", "ظرفیت", "ارسال", "نوبت", "شیفت", "بازاریاب",
}
#: Ordinary words that sit one keystroke from a keyword and must stay as typed.
LEAVE = {
    "فروشی", "سودی", "تیری", "مهری", "دیگه", "دیگر", "خریدن", "خریدند", "خریدار", "بانکها",
    "کرد", "کردن", "بود", "بودن", "شد", "شده", "داشت", "دارد", "داره", "ماه", "سال", "روز",
    "هفته", "این", "اون", "آن", "همه", "کل", "چند", "چطور", "چی", "چه", "کی", "بده", "بگو",
    "نشون", "نشان", "لطفا", "ممنون", "مرسی", "سلام", "خوبی", "تهران", "فارس", "کرمان",
    "مقدار", "تعداد", "مبلغ", "قیمت", "قبل", "بعد", "تا", "از", "به", "با", "در", "برای",
    "روی", "زیر", "بالا", "پایین", "اول", "آخر", "خط", "تن", "نفر", "هر", "کدوم",
}


def _lev(a: str, b: str, cap: int = 2) -> int:
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > cap:
            return cap + 1
        prev = cur
    return prev[-1]


def _allowed_slips(word: str) -> int:
    return 0 if len(word) < 4 else 1 if len(word) < 7 else 2


def spell(text: str, names: set[str] | frozenset = frozenset()) -> tuple[str, list[tuple[str, str]]]:
    """
    Correct words that are a slip away from a keyword. A word that is itself a
    keyword, a name in the database, or an ordinary word in `LEAVE` is never
    touched. Returns the text and the (typed, read as) pairs.
    """
    out, fixes = [], []
    single = {k for k in KEYWORDS if " " not in k}
    for word in text.split(" "):
        if (not word or word in single or word in LEAVE or word in names
                or any(ch.isdigit() for ch in word) or _allowed_slips(word) == 0):
            out.append(word)
            continue
        # A keyword with an ending on it («فروشش») is already readable.
        if any(word.startswith(k) and len(word) - len(k) <= 3 for k in single if len(k) >= 4):
            out.append(word)
            continue
        best, best_d, tie = None, 9, False
        for k in single:
            if len(k) < 4:
                continue
            d = _lev(word, k, _allowed_slips(k))
            if d < best_d:
                best, best_d, tie = k, d, False
            elif d == best_d:
                tie = True
        if best and best_d <= min(_allowed_slips(word), _allowed_slips(best)) and not tie:
            out.append(best)
            fixes.append((word, best))
        else:
            out.append(word)
    return " ".join(out), fixes


# ---------------------------------------------------------------------------
# 4. Conversation — what is not a question about a figure
# ---------------------------------------------------------------------------

INTENTS: list[tuple[str, str]] = [
    ("thanks", r"(مرسی|ممنون|متشکرم|سپاس|دمت ?گرم|دستت ?درد ?نکنه|thanks|thank you|عالی ?بود|ایول)"),
    ("help", r"(چه ?کار(ی|ا|ایی|هایی)? ?(می ?تونی|بلدی|ازت ?برمیاد|می ?کنی)|چیکار ?(می ?کنی|بلدی|می ?تونی)"
             r"|کمک|راهنما|چی ?(بپرسم|می ?تونم ?بپرسم)|help|توانایی|قابلیت)"),
    ("whoami", r"(تو ?کی ?هستی|اسمت ?چیه|کی ?هستی|چی ?هستی|ربات|هوش ?مصنوعی|chatgpt|gpt)"),
    ("actions", r"(چیکار ?کنیم|چه ?کار ?کنیم|چه ?کنیم|پیشنهاد|توصیه|اقدام|راهکار|راه ?حل|باید ?چیکار)"),
    ("summary", r"(گزارش ?(بده|مدیریتی|کلی|ماه)?|خلاصه|وضعیت ?(چطوره|کلی|شرکت)?|اوضاع|چه? ?خبر"
                r"|نکات ?مهم|مهم ?ترین|جمع ?بندی|تحلیل ?کن|بررسی ?کن|overview|summary)"),
    ("smalltalk", r"^(خوبی|چطوری|چه ?طوری|حالت ?چطوره|خسته ?نباشی|اه|اوف|ای ?بابا|هعی|باشه|اوکی|ok|خب)( |$|؟)"),
    ("greeting", r"^(سلام|درود|هی|hi|hello|hey|صبح ?بخیر|عصر ?بخیر|شب ?بخیر|وقت ?بخیر)( |$)"),
]
_INTENTS = [(name, re.compile(rx)) for name, rx in INTENTS]

#: Measure words — a question that has one is about a figure, whatever else it says.
MEASURES = ("فروش", "سود", "حاشیه", "تولید", "ضایعات", "هزینه", "دریافت", "پرداخت", "وصولی",
            "مطالبات", "تارگت", "تناژ", "خرید", "مشتری", "محصول", "معوق", "خواب", "معادل",
            "نقدینگی", "تامین", "کالا")


def intent(text: str) -> str | None:
    """A conversational intent, or None for a question about the figures."""
    has_measure = any(m in text for m in MEASURES)
    for name, rx in _INTENTS:
        if not rx.search(text):
            continue
        # «سلام، فروش مهر؟» is a question about فروش with a greeting in front.
        if name in ("greeting", "thanks", "smalltalk", "whoami") and has_measure:
            continue
        # «گزارش فروش» is فروش; «گزارش بده» on its own is the whole month.
        if name == "summary" and has_measure:
            continue
        # «پیشنهاد» about a measure («پیشنهاد برای فروش») still wants the actions.
        return name
    return None


@dataclass
class Reading:
    raw: str
    text: str
    intent: str | None = None
    fixes: list[tuple[str, str]] = field(default_factory=list)


def read(question: str, names: set[str] | frozenset = frozenset()) -> Reading:
    cleaned = clean(question)
    text = rephrase(cleaned)
    text, fixes = spell(text, names)
    # A correction may have produced a phrase rephrase knows («پارسل ماه» …).
    text = rephrase(text)
    return Reading(raw=question, text=text, intent=intent(text), fixes=fixes)


def known_names() -> set[str]:
    """Every word of every name in the dimension tables — never «corrected»."""
    from apps.production.models import DimMachine
    from apps.sales.models import DimBank, DimEmployee, DimProvince, DimTeam

    words: set[str] = set()
    for model, f in ((DimProvince, "name_fa"), (DimTeam, "name_fa"), (DimMachine, "name_fa"),
                     (DimBank, "name_fa"), (DimEmployee, "full_name_fa")):
        for name in model.objects.values_list(f, flat=True):
            words |= set(clean(name or "").split(" "))
    return {w for w in words if w}


def closest_examples(text: str, examples: list[str], n: int = 3) -> list[str]:
    """The example questions sharing most words with `text` — «منظورتان این بود؟»."""
    words = set(text.split(" ")) - {"؟", "?"}  # a question mark is nothing in common

    def score(q: str) -> float:
        other = set(rephrase(clean(q)).split(" "))
        return len(words & other) / (len(other) or 1)

    ranked = sorted(examples, key=score, reverse=True)
    return [q for q in ranked if score(q) > 0][:n]
