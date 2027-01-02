"""Parse pasted supplier offers without assigning unsupported meanings or changing catalogue data."""
from dataclasses import dataclass, replace
import re
import unicodedata

from morv.core import brand_catalog, countries, dot, validate
from morv.core.money import MoneyError, parse_money, to_latin
from morv.core.text import ltr, scanner_fix, norm_ar, strip_marks

MAX_TEXT = 80_000
MAX_LINES = 500
MAX_LINE = 2_000

# Only complete marking tokens are considered; the catalogue validator remains authoritative.
_SIZE = re.compile(
    r"(?<![\w/.,+−–—-])(?<!\d[:×·∙⋅*÷])(?:\d{2}[X×]\d{1,2}\.\d{2}R\d{2}(?:\.5)?(?:LT)?|"
    r"\d{2,3}\s*/\s*\d{2,3}\s*(?:Z?R|B|-|/)\s*\d{2,3}(?:\.5)?(?:\s?C|\s?LT)?|\d{3}-\d{2}-\d{2}|"
    r"\d{1,3}(?:\.\d{2})?\s*[R-]\s*\d{2}(?:\.5)?(?:\s?C|\s?LT)?)(?![\w/])", re.I)
_NUMBER = re.compile(r"(?<![\w.,+−–—-])(?:[-+−–—]\s*)?\d[\d,.]*(?![\w.,])")
_NUMERIC_SPEC = r"[+−–—-]?\s*\d[\d,.]*(?:\s*(?:[-−–—/]|إلى|الى|أو|او|و)\s*[+−–—-]?\s*\d[\d,.]*)?"
_BATTERY = re.compile(rf"(?<![\w.,/+−–—-])(?<!\d[:×·∙⋅*÷])({_NUMERIC_SPEC})\s*(?:AH|(?<=\d)A|أمبير|امبير|امپر)(?!\w)", re.I)      # «70A» only attached
_QTY_UNIT = r"(?:قطع(?:ة|ه)?|وحد[ةه]|pcs|pieces?)"
_QTY_LABEL = r"(?:ال)?كمي[ةه]|عدد|qty"
_QTY = re.compile(
    rf"(?<![\w.,+−–—/-])(?:(?:{_QTY_LABEL})\s*[:=]?\s*(?P<prefix>{_NUMERIC_SPEC})"
    rf"(?![\w.,])(?:\s*{_QTY_UNIT})?|(?P<suffix>{_NUMERIC_SPEC})\s*{_QTY_UNIT})(?!\w)", re.I)
_PR = re.compile(rf"(?<![\w.,+−–—/-])({_NUMERIC_SPEC})\s*PR(?!\w)", re.I)
_CURRENCY = re.compile(r"(?<!\w)(?:(?:بال|ال)?جنيه(?:ا|ات)?(?:\s+مصر[يى](?:[ةه])?)?|ج\s*\.?\s*م\.?|ج|EGP|LE)(?!\w)", re.I)
_FOREIGN_CURRENCY = re.compile(
    r"(?<!\w)(?:و|ف)?(?:USD|EUR|GBP|SAR|AED|KWD|QAR|BHD|OMR|JOD|JPY|CNY|TRY|CAD|AUD|CHF|"
    r"INR|RUB|IQD|LYD|TND|DZD|MAD|SDG|SYP|LBP|YER|"
    r"(?:بال|ال|ب)?(?:دولار(?:ات)?|يورو|ريال(?:ات)?|درهم|دراهم|دينار|دنانير|"
    r"استرليني(?:ه)?|ليره|ليرات|روبل|رنمينبي|يوان|ين|روبيه|باوند|"
    r"جنيه(?:ا|ات)?\s+(?:ال)?(?:استرليني|بريطاني|سوداني|فلسطيني|جبل طارق)|اورو|عمله (?:ال)?سعوديه)|"
    r"(?:us|american|canadian|australian)\s+dollars?|dollars?|euros?|british\s+pounds?|pounds?\s+sterling)(?!\w)", re.I)
_CONDITIONAL = re.compile(
    r"(?<!\w)(?:اجل|آجل|نقد[يى](?:[ةه])?|نقدا|كاش|(?:لل|بال|ال)?تقسيط|مع القديم|بدون القديم|بالقديم|"
    r"سعر الجمل[ةه]|سعر القطاع[يى]|للجمل[ةه]|للقطاع[يى]|بدل القديم|cash|credit)(?!\w)", re.I)
# Country names come from one table; a demonym or spelling in the line is explicit, not deduced from the brand.
_ORIGINS = countries.detectable()
_ORIGIN = re.compile(
    r"(?<!\w)(" + "|".join(re.escape(k) for k in sorted(_ORIGINS, key=len, reverse=True)) + r")(?!\w)")
_METADATA = re.compile(
    r"^(?:عرض|عروض|اسعار|الاسعار|السعر|التاريخ|الشحن|التوصيل|التسليم|الضريبه|"
    r"المورد|صلاحية العرض|صلاحيه العرض|ملاحظات|للتواصل|تليفون|واتساب|صباح الخير|مساء الخير)(?:\s|:|$)")
_GLOBAL_TERM = re.compile(
    r"^(?:شامل[ةه]?|غير شامل[ةه]?|بدون|مع|لا يشمل|لا تشمل|يتم|متاح|خالص|"
    r"cash|credit|including|excluding|valid|صالح حت[ىي])(?:\s|:|$)", re.I)
_NON_PRICE_LABEL = re.compile(
    r"(?<!\w)(?:سنه|سنة|تاريخ|انتاج|إنتاج|تصنيع|ضمان|warranty|model|موديل|خصم|نسبه|نسبة|"
    r"شحن|توصيل|تليفون|موبايل|واتساب|مده|مدة|شهر|اشهر|أشهر|عدد|كميه|qty|tel)(?!\w)", re.I)
_COMMERCIAL = re.compile(
    r"(?<!\w)(?:و|ف)?(?:الضريب[ةه]|ضريب[ةه]|القيم[ةه] المضاف[ةه]|VAT|خصم|الخصم|شحن|الشحن|توصيل|التوصيل|تسليم|التسليم|"
    r"ضمان|الضمان|warranty|صلاحية العرض|صلاحيه العرض|صالح حت[ىي]|valid until|valid today|الدفع|دفع|مدة العرض|مده العرض|"
    r"العرض صالح|العرض حت[ىي]|العرض ينتهي|العرض قابل للتغيير|العرض سار(?:ي)?|هذا السعر اليوم فقط|أجرة الشحن|اجره الشحن|"
    r"freight|shipping|delivery|tax|insurance|discount|payment|validity|valid for|المصاريف|مصاريف|المصروفات|مصروفات|"
    r"التامين|تامين|مده السداد|صلاحيه الاسعار|التوريد|توريد|مده التوريد|lead time|يسلم)(?!\w)", re.I)
_GLOBAL_LABEL = re.compile(
    r"^(?:عرض(?: الاسعار)?|العرض|عروض|اسعار|الاسعار|شروط|شروط العرض|الفاتوره|التعامل|هذا السعر|"
    r"كل الاسعار|جميع الاسعار|الاسعار جميعها|السعر|سعر|العمله|عمله|currency|all prices|(?P<english>prices?|quotations?|offers?))(?:\s|:|$)", re.I)
_ALL_PRICE_LABEL = re.compile(r"^(?:كل الاسعار|جميع الاسعار|الاسعار جميعها|all prices)(?:\s|:|$)", re.I)
_CURRENCY_HEADING = re.compile(r"(?<!\w)(?:(?:بال|ال|ب)?عمله|currency)(?!\w)", re.I)
_INCLUSION = re.compile(
    r"(?<!\w)(?:شامل[ةه]?|غير شامل[ةه]?|including|excluding|inclusive|exclusive|included|excluded|incl\.?|excl\.?)(?!\w)")
_PERCENT = re.compile(
    r"(?<![\w.,])(?:\d[\d.,]*\s*(?:[%٪]|(?:percent|per\s+cent|بالميه|بالمايه|في\s+الميه|في\s+المايه)(?!\w))|"
    r"[%٪]\s*\d[\d.,]*(?![\w.,]))")
_UNIT_PRICE_WORDS = r"(?:سعر (?:الوحد[ةه]|القطع[ةه])|للقطع[ةه]|unit price|per piece)"
_PRICE_WORDS = r"(?:ال)?سعر"
_TOTAL_WORDS = r"(?:(?:ال)?[إا]جمال[يى]|total)"
_TOTAL_LABEL = re.compile(rf"(?<!\w){_TOTAL_WORDS}(?!\w)", re.I)
_PRICE_LABEL = re.compile(
    rf"(?<!\w)(?:{_UNIT_PRICE_WORDS}(?!\w)|"
    rf"{_PRICE_WORDS}(?!\w)\s*[:=]?\s*(?=[+−–—-]?\s*\d))", re.I)
_DOT_LABEL = r"\bDOT\s*[:=]?\s*"
_SPACED_DOT = r"\d{2} +\d{2}"
_RAW_SPACED_DOT = re.compile(rf"{_DOT_LABEL}({_SPACED_DOT})(?![\w.,])", re.I)
_DOT = re.compile(
    rf"{_DOT_LABEL}({_SPACED_DOT}(?=\s+(?:{_PRICE_LABEL.pattern}))|{_NUMERIC_SPEC})(?![\w.,])", re.I)
_UNIT_TOTAL = re.compile(
    rf"(?<!\w){_UNIT_PRICE_WORDS}(?!\w)\s*[:=]?\s*(?P<unit>[0-9][0-9,.]*)"
    rf"(?:\s+{_CURRENCY.pattern})?\s+{_TOTAL_WORDS}(?!\w)\s*[:=]?\s*(?P<total>[0-9][0-9,.]*)"
    rf"(?:\s+{_CURRENCY.pattern})?\s*$", re.I)
# The heading of the offer itself, before any size: a company quotation title is not a product line.
_TITLE = re.compile(
    r"^(?:عرض|عروض|قائمه|كشف|اسعار|الاسعار|quotation|offer|price list)(?!\w)|"
    r"(?<!\w)(?:شركه|مؤسسه|مصنع|معرض|company|co|ltd|trading|للتجاره|للاستيراد)(?!\w)", re.I)
_TITLE_SUBJECT = re.compile(
    r"(?<!\w)(?:اطارات|كفرات|كاوتش|بطاريات|الاطارات|الكفرات|البطاريات|tires|tyres|batteries)(?!\w)", re.I)
# A spaced dash between fields ("Thai - 10 pcs - 4500 EGP") only separates them when a unit or currency marks the
# neighbouring field and the dash follows a finished field. After a price or quantity label ("price - 4500") or
# after another sign ("- - 4500") it is a minus sign and stays in the text for the value checks to reject.
_FIELD_DASH_BEFORE = re.compile(
    rf"\s+[-–—−]\s+(?=\d[\d.,]*\s*(?:{_QTY_UNIT}|{_CURRENCY.pattern})(?!\w))", re.I)
_FIELD_DASH_AFTER = re.compile(rf"(?<!\w)({_QTY_UNIT}|{_CURRENCY.pattern})\s+[-–—−]\s+(?![-–—−])", re.I)
_LABEL_BEFORE_SIGN = re.compile(
    rf"(?<!\w)(?:{_UNIT_PRICE_WORDS}|{_PRICE_WORDS}|{_TOTAL_WORDS}|{_QTY_LABEL}|price|quantity)"
    r"(?!\w)\s*[:=]?\s*$", re.I)


def _strip_field_dashes(line: str) -> str:
    """Drop a spaced dash that only separates two fields; every dash that can be a sign is kept."""
    def finished_field(before):
        before = before.rstrip()
        return bool(before) and before[-1] not in "-–—−" and not _LABEL_BEFORE_SIGN.search(norm_ar(before))

    def drop_before(match):
        return " " if finished_field(line[:match.start()]) else match.group()

    line = _FIELD_DASH_BEFORE.sub(drop_before, line)
    def drop_after(match):
        return match.group(1) + " " if finished_field(line[:match.end(1)]) else match.group()

    return _FIELD_DASH_AFTER.sub(drop_after, line)
_BARCODE = re.compile(r"(?<!\w)(?:بار\s*كود|barcode)\s*[:=#]?\s*(\d{8,14})(?!\w)", re.I)
_CODE = re.compile(r"(?<!\w)(?:كود(?:\s+الصنف)?|code|sku)\s*[:=#]?\s*([A-Za-z0-9][A-Za-z0-9._-]{2,30})(?!\w)", re.I)
_BRAND_ORIGIN = re.compile(r"(?<!\w)(?:بلد الماركه|ماركه|ماركة|بلد العلامه|brand)(?!\w)", re.I)
_SECTION_HEADING = re.compile(
    r"^(?:مقاس|مقاسات|نوع جديد|الدفعه التاليه|بطاريات|اطارات|كفرات|غير المقاس)(?:\s|:|$)")
_BATTERY_LIKE = re.compile(r"\d[\d.,]*\s*(?:A|AH|أمبير|امبير|امپر)(?!\w)", re.I)
_SIZE_LIKE = re.compile(
    r"\d\s*/|(?<![\w\d])(?:\d{2,3}\s+\d{2,3}(?!\d)|"
    r"\d{1,3}(?:\.\d+)?\s*(?:ZR|R|B)(?!\w)|"
    r"\d+\s*[:×·∙⋅*÷]\s*\d+\s*(?:ZR|R|B)(?=\s*\d|\b))", re.I)
_MARK_SPLIT = re.compile(r"\d\s*[:×·∙⋅*÷]\s*$")
_MADE_IN = re.compile(r"(?<!\w)(?:صنع في|صناعه|انتاج|made in)(?!\w)")
_MADE_BEFORE = re.compile(r"(?<!\w)(?:صنع في|صناع[هة]|[إا]نتاج)\s+(?=(\S+))")
_ACRONYM = re.compile(r"(?<![a-z.])(?:[a-z]\.){2,}[a-z]?(?![a-z])", re.I)
_PHONE_DIGITS = re.compile(r"20?1[0125]\d{8}")
_GRADE = {"سوبر", "بلس", "جولد", "مستعمل", "مستعمله", "مجدد", "استعمال", "كسر", "زيرو", "الزيرو",
          "super", "plus", "gold", "used"}      # before a brand these name another product or condition
# Money talk between trader and shop that is never a product line
_ACCOUNT_NOISE = re.compile(
    r"(?<!\w)(?:نولون|تحويل|حواله|ايصال|حساب|الحساب|باقي|الباقي|متبقي|المتبقي|دفعه|رصيد|رصيدك|مديونيه|مشاوير|عربون|مندوب|فلوس|المطلوب|مطلوب|استلام)(?!\w)")
_SET_PRICE = re.compile(r"(?<!\w)(?:طقم|الطقم|جوز|الجوز|زوج|الزوج|دسته|الدسته)(?!\w)")
_LONG_DIGITS = re.compile(r"(?<![\w.,/+-])(\d{12,14})(?![\w.,/-])")        # EAN/UPC lengths: never a price
_TOKEN = re.compile(r"(?<![^\s:=#،,])[^\s:=#،,]{3,31}(?![^\s:=#،,])")
YEARS = range(1990, 2036)          # A bare number here reads as a production year, not a price
MIN_BARE_PRICE = 100               # Pounds: below it a bare number is a size, a count or an index
MAX_BARE_DIGITS = 7
_LOAD_INDEX = re.compile(r"(?<![\w./])(\d{2,3}(?:/\d{2,3})?)\s?([HTVWYRSQ])(?![\w./])", re.I)
_REFUSED_NUMBER = re.compile(r"(?<!\S)[-+−–—]?\d[\d,.]*(?:[-–—]\d+)?(?!\S)")
NOT_A_PRODUCT = "يبدو حسابًا أو مصروفًا وليس صنفًا"
_BULLET = re.compile(r"^[\s*•●◼▪➖:|]+|[\s*•●◼▪➖:|]+$")


@dataclass(frozen=True)
class ParsedLine:
    line_no: int
    source: str
    status: str
    kind: str | None = None
    size: str | None = None
    ah: int | None = None
    brand: str | None = None
    origin: str | None = None
    price: int | None = None
    qty: int | None = None
    dot: str | None = None
    notes: str = ""
    issues: tuple[str, ...] = ()
    pr: str | None = None
    model: str | None = None
    unresolved_specs: bool = False
    conditions: tuple[str, ...] = ()
    code: str | None = None
    barcode: str | None = None
    variants: tuple[str, ...] = ()


_EDGES = "()[]{}<>*.-–—؛;،,=#:«»\"'"
_LABEL_TAIL = re.compile(r"(?<!\w)(?:(?:ال)?(?:كود(?:\s+الصنف)?|رمز|باركود|بار\s*كود)|code|sku|barcode)?[\s:=#(\[*]*$", re.I)
_SEPARATOR_HEAD = re.compile(r"^[\s)\]*.]*(?:[-–—=:؛،,](?=\s|$))?")


def _known_identity(line, identities):
    """(line without the card codes written bare in it, code, barcode, kinds those cards have)."""
    code = barcode = None
    kinds = set()
    for match in reversed(tuple(_TOKEN.finditer(line))):
        token = match.group().strip(_EDGES)
        entry = identities.get(scanner_fix(token))
        # A short plain number or a size may mean itself even if some card uses it as its code
        if not entry or (token.isdigit() and len(token) < 8) or _SIZE.fullmatch(token) or _BATTERY.fullmatch(token):
            continue
        field, kind = entry
        if field == "code" and code is None:
            code = token
        elif field == "barcode" and barcode is None:
            barcode = token
        else:
            continue
        kinds.add(kind)
        head, tail = line[:match.start()], line[match.end():]
        line = _LABEL_TAIL.sub("", head) + " " + _SEPARATOR_HEAD.sub("", tail)
    return line.strip(), code, barcode, kinds


def _load_index(text):
    match = _LOAD_INDEX.search(text or "")
    return (match[1] + match[2]).upper() if match else ""


def _bare_price_doubt(token):
    digits = token.replace(",", "").replace(".", "")
    if len(digits) > MAX_BARE_DIGITS:
        return "رقم طويل ليس سعرًا؛ حدد السعر"
    if token.isdigit() and int(token) in YEARS and int(token) % 500:      # 2000 is a round price
        return "الرقم قد يكون سنة إنتاج؛ حدد السعر"
    return ""


# What chat apps and decorated lists add around a line; none of it describes a product
_CHAT_STAMP = re.compile(
    r"^\[?\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}[،,]?\s+\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AaPp][Mm]|ص|م)?\]?"
    r"\s*(?:[-–]\s*)?(?:[^:\d]{1,40}:\s*)?")
_BOLD = re.compile(r"(?<!\d)[*_]+|[*_]+(?!\d)")     # Tildes stay: WhatsApp strikes a price with them
_STRIKE_PAIR = re.compile("~[^~]+~")
_STRUCK = re.compile("~[^~]+~|[❌❎✖✘✕✗☓╳🗙🗴🚫⛔]")
STRUCK_LINE = "السطر معلّم بأنه مشطوب أو غير متاح؛ راجعه"
_MARKING_LABEL = re.compile(r"^(?:ال)?مقاس(?:ات)?\s*[:=-]?\s*(?=\d)")
_SPACED_SIZE = re.compile(r"(?<![\d.,/-])([1-3]\d5) ([2-9][05]) (1[2-9]|2[0-4])(?![\d.,/-])")
_DATE_LINE = re.compile(r"^(?:(?:ال)?تاريخ\s*[:=]?\s*)?\d{1,2}([/.-])\d{1,2}\1(?:20)?\d{2}$")
_KIND_HEADING = re.compile(r"^(?:ال)(?:بطاريات|اطارات|إطارات|كفرات|كاوتش)\s*:?$")


def _normal_source(text):
    text = to_latin(strip_marks(unicodedata.normalize("NFKC", text))).strip()
    text = "".join(" " if unicodedata.category(c) == "So" else c for c in text if unicodedata.category(c) != "Cf"
                   and c != "\ufe0f")
    text = _BOLD.sub(" ", _CHAT_STAMP.sub("", text.strip())).strip()
    if not _STRIKE_PAIR.search(text):
        text = text.replace("~", " ").strip()       # A lone tilde strikes nothing
    text = _MARKING_LABEL.sub("", text)
    return _SPACED_SIZE.sub(r"\1-\2-\3", text)      # The order of a spaced size is marked as assumed


def _size(text):
    compact = re.sub(r"\s+", "", text).upper()
    if re.fullmatch(r"\d{3}-\d{2}-\d{2}", compact):         # 235-65-16 is read like 235/65/16: order assumed
        compact = compact.replace("-", "/")
    inferred = False
    split = compact.split("/")
    if len(split) == 3 and all(p.isdigit() for p in split):
        left, middle, right = split
        if len(left) == 2 and len(middle) == 3 and len(right) == 2:
            width, aspect, rim = middle, right, left
        elif len(left) == 3 and len(middle) == 2 and len(right) == 2:
            width, aspect, rim = left, middle, right
        else:
            raise validate.ValidationError("ترتيب المقاس غير واضح")
        if not (100 <= int(width) <= 500 and 20 <= int(aspect) <= 99 and 10 <= int(rim) <= 30):
            raise validate.ValidationError("ترتيب المقاس غير واضح")
        compact = f"{width}/{aspect}R{rim}"
        inferred = True
    result = validate.tire_size(compact)["size"]
    return result, inferred


def _take_single(pattern, text, label, issues, convert=lambda s: s):
    matches = tuple(pattern.finditer(text))
    if not matches:
        return None, text
    value = None
    if len(matches) != 1:
        issues.append(f"{label}: أكثر من قيمة")
    else:
        try:
            value = convert(matches[0].group(1))
        except (ValueError, TypeError):
            issues.append(f"{label}: قيمة غير صالحة")
    return value, pattern.sub(" ", text)


def _quantity(line, issues):
    matches = tuple(_QTY.finditer(line))
    if not matches:
        if re.search(rf"(?<!\w)(?:{_QTY_LABEL}|{_QTY_UNIT})(?!\w)", line, re.I):
            issues.append("الكمية: راجع الصيغة غير الواضحة")
        return None, line
    remaining = _QTY.sub(" ", line)
    if len(matches) != 1 or re.search(rf"(?<!\w)(?:{_QTY_LABEL}|{_QTY_UNIT})(?!\w)", remaining, re.I):
        issues.append("الكمية: أكثر من قيمة أو صيغة غير واضحة")
        return None, remaining
    token = (matches[0].group("prefix") or matches[0].group("suffix")).strip()
    if not re.fullmatch(r"[0-9]+", token):
        issues.append("الكمية: قيمة سالبة أو غير صحيحة أو ملتبسة")
        return None, remaining
    qty = int(token)
    if qty > 1_000_000:
        issues.append("الكمية: قيمة كبيرة غير معتادة")
        return None, remaining
    return qty, remaining


def _positive_spec(value):
    value = value.strip()
    if not re.fullmatch(r"[0-9]+", value) or int(value) <= 0:
        raise ValueError("not a positive integer")
    return int(value)


def _unlisted_brand(text):
    tokens = text.strip().split()
    if tokens and any(ch.isalpha() for ch in tokens[0]):
        return tokens[0], " ".join(tokens[1:])
    return None, text


def _currency_flags(text):
    return bool(_FOREIGN_CURRENCY.search(norm_ar(text)) or
                any(unicodedata.category(ch) == "Sc" for ch in text)), bool(_CURRENCY.search(text))


def _global_label(line, normalized):
    label = _GLOBAL_LABEL.match(normalized)
    if not label or not label.group("english"):
        return label, True
    if _SIZE.search(line) or _BATTERY.search(line):
        return None, False
    # A new English pricing prefix is a heading only with clear commercial wording.
    body = normalized[label.end():].lstrip(" :")
    body = re.sub(r"^(?:(?:are|is|in|quoted)\s+)+", "", body)
    seen = False
    while body:
        if _COMMERCIAL.match(body) or (seen and body in ("only", "فقط")):
            return label, True
        separator = re.match(r"^(?:(?:and|or|و|او)\s+|[/&]\s*)", body) if seen else None
        if separator:
            rest = body[separator.end():]
            if _FOREIGN_CURRENCY.match(rest) or _CURRENCY.match(rest) or (
                    rest and unicodedata.category(rest[0]) == "Sc"):
                body = rest
            else:
                return None, False
        currency_heading = _CURRENCY_HEADING.match(body)
        if currency_heading:
            body = body[currency_heading.end():].lstrip(" :،,;؛")
            if body.isalpha():
                return label, True  # An explicit but unknown currency still needs review.
        match = next((match for pattern in (_INCLUSION, _CONDITIONAL, _FOREIGN_CURRENCY, _CURRENCY, _PERCENT)
                      if (match := pattern.match(body))), None)
        if match:
            body = body[match.end():].lstrip(" :،,;؛")
        elif body and unicodedata.category(body[0]) == "Sc":
            body = body[1:].lstrip()
        else:
            return None, False
        seen = True
    return (label, True) if seen else (None, False)


def _price_currency(line, normalized, foreign, local):
    label, heading = _global_label(line, normalized)
    if not heading:
        return None
    unknown = bool(label and _CURRENCY_HEADING.search(normalized))
    if not (foreign or local or unknown) or _SIZE.search(line) or _BATTERY.search(line):
        return None
    boundaries = [match.start() for pattern in (_COMMERCIAL, _INCLUSION)
                  if (match := pattern.search(normalized))]
    if label:
        # Money in a shipping, payment or discount term is not the quotation currency.
        scope = normalized[:min(boundaries, default=len(normalized))]
        price_foreign, price_local = _currency_flags(scope)
        if price_foreign or price_local or _CURRENCY_HEADING.search(scope):
            return price_foreign or not price_local
        if foreign and _INCLUSION.search(normalized) and not _NUMBER.search(_PERCENT.sub(" ", normalized)):
            return True  # An inclusive price with unspecified currency placement is ambiguous.
    elif (foreign or local) and not _NUMBER.search(line) and not (boundaries or _CONDITIONAL.search(normalized)):
        return foreign
    return None


def _commercial(text):
    normalized = norm_ar(text)
    percent_inclusion = _PERCENT.search(normalized) and _INCLUSION.search(normalized)
    return bool(_COMMERCIAL.search(normalized) or _CONDITIONAL.search(normalized) or percent_inclusion)


def _supplier_dot(token, source):
    # Removing quantity or size labels must not create a new manufacturing date.
    if re.fullmatch(_SPACED_DOT, token) and token not in _RAW_SPACED_DOT.findall(_normal_source(source)):
        raise dot.DotError("رمز DOT غير مكتمل أو متداخل مع حقل آخر")
    return dot.parse_dot(token)


def _supplier_price(token, source, explicit_price):
    # Only an explicitly local or labelled pasted price may use a two-digit decimal comma.
    if explicit_price and "," in source and "٬" not in source and re.fullmatch(r"[0-9]+,[0-9]{2}", token):
        token = token.replace(",", ".")
    return parse_money(token)


def _remove_verified_total(rest, qty, source):
    match = _UNIT_TOTAL.search(rest)
    if not qty or not match or len(tuple(_NUMBER.finditer(rest))) != 2:
        return rest
    try:
        unit, total = (_supplier_price(match.group(key), source, True) for key in ("unit", "total"))
    except MoneyError:
        return rest
    if unit <= 0 or total != unit * qty:
        return rest
    return rest[:match.start()] + " " + match.group("unit")


_CARD_QUALIFIERS = re.compile(r"(?<!\w)(?:كسر زيرو|وش عالي|يمين|شمال|يسار|خط)(?!\w)")
_SAME_QUALIFIER = {"يسار": "شمال", "كسر الزيرو": "كسر زيرو"}
_VARIANT = re.compile(r"(?<!\w)و?(?:ال)?(كسر (?:ال)?زيرو|وش عالي|يمين|شمال|يسار)(?!\w)")     # the line word stays a brand note


def _variants(text):
    """Side, grade and similar words wherever they stand, each once and in one spelling."""
    return tuple(sorted({_SAME_QUALIFIER.get(m[1], m[1]) for m in _VARIANT.finditer(text or "")}))


def _card_brand(kind, value):
    """Separate a known brand or a saved compound name from explicit country and variant text."""
    raw = norm_ar(value or "")
    if entry := brand_catalog.find(kind, raw):
        return entry.display, "", ()
    origins = tuple(dict.fromkeys(_ORIGINS[m.group()] for m in _ORIGIN.finditer(raw)))
    text = " ".join(_ORIGIN.sub(" ", raw).split())
    mentions = brand_catalog.mentions(kind, text)
    if len(mentions) == 1:
        start, end, entry = mentions[0]
        return entry.display, " ".join((text[:start] + " " + text[end:]).split()), origins
    if mentions:
        return text, "", origins
    qualifiers = tuple(m.group() for m in _CARD_QUALIFIERS.finditer(text))
    base = " ".join(_CARD_QUALIFIERS.sub(" ", text).split())
    return base, " ".join(qualifiers), origins


def _local_brand_names(brands):
    return {kind: tuple(sorted({norm_ar(base) for raw in values
                                if (base := _card_brand(kind, raw)[0]) and not brand_catalog.find(kind, base)},
                               key=lambda name: (-len(name), name)))
            for kind, values in brands.items()}


def _brand_mentions(kind, text, local):
    found = [(start, end, entry.display) for start, end, entry in brand_catalog.mentions(kind, text)]
    for name in local.get(kind, ()):
        for match in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", text):
            if not any(start < match.end() and match.start() < end for start, end, _ in found):
                found.append((match.start(), match.end(), name))
    return sorted(found, key=lambda hit: hit[0])


def _parse_line(line_no, source, context, foreign_context=False, local_brands=None, identities=None):
    local_brands, identities = local_brands or {}, identities or {}
    line = _normal_source(source)
    line = _BULLET.sub("", line)
    line = _strip_field_dashes(line)
    # A separated typographic dash is a list marker only before a complete tire marking.
    bullet = re.match(r"^[–—]\s+", line)
    if bullet and _SIZE.match(line, bullet.end()):
        line = line[bullet.end():]
    if not line:
        return ParsedLine(line_no, source, "blank"), context
    if _DATE_LINE.match(line):
        return ParsedLine(line_no, source, "title"), context
    if _KIND_HEADING.match(line):
        return ParsedLine(line_no, source, "title"), None
    foreign, local = _currency_flags(line)
    commercial = _commercial(line)
    normalized = norm_ar(line)
    # A global term is not a product and must not be discarded as a size heading.
    label, heading = _global_label(line, normalized)
    if heading and ((label and (foreign or local or commercial))
                    or _COMMERCIAL.match(normalized) or _CONDITIONAL.match(normalized)
                    or (_GLOBAL_TERM.match(normalized) and (commercial or foreign or local))
                    or ((foreign or local) and not _NUMBER.search(line)
                        and not (_SIZE.search(line) or _BATTERY.search(line)))
                    or _price_currency(line, normalized, foreign, local) is not None):
        return ParsedLine(line_no, source, "condition", issues=("راجع شرط العرض",),
                          conditions=(source,)), None
    issues = []
    barcode, line = _take_single(_BARCODE, line, "الباركود", issues)
    code, line = _take_single(_CODE, line, "الكود", issues)
    line, known_code, known_barcode, known_kinds = _known_identity(line, identities)
    code, barcode = code or known_code, barcode or known_barcode
    if barcode is None and not any(_PHONE_DIGITS.fullmatch(m[1]) for m in _LONG_DIGITS.finditer(line)):
        barcode, line = _take_single(_LONG_DIGITS, line, "الباركود", issues)
    for value in (code, barcode):
        if value and (entry := identities.get(scanner_fix(value))):
            known_kinds.add(entry[1])
    qty, line = _quantity(line, issues)
    sizes, batteries = tuple(_SIZE.finditer(line)), tuple(_BATTERY.finditer(line))
    if len(sizes) + len(batteries) > 1:
        return ParsedLine(line_no, source, "unparsed", issues=("أكثر من مقاس أو أمبير",)), None
    inferred = False
    if sizes:
        mark = sizes[0]
        # A short numeric fragment immediately before a size is not an independent valid marking.
        if (_MARK_SPLIT.search(line[:mark.start()]) or
                re.search(r"(?<!\d)\d{2,3}[.,]?\s*$", line[:mark.start()])):
            return ParsedLine(line_no, source, "unparsed", issues=("مقاس غير مكتمل أو ملتبس",)), None
        try:
            size, inferred = _size(mark.group())
        except validate.ValidationError as error:
            return ParsedLine(line_no, source, "unparsed", issues=(str(error),)), None
        current = ("tire", size, None, inferred)
        line = line[:mark.start()] + " " + line[mark.end():]
    elif batteries:
        mark = batteries[0]
        token = mark.group(1).strip()
        if _MARK_SPLIT.search(line[:mark.start()]):
            return ParsedLine(line_no, source, "unparsed", issues=("سعة البطارية غير واضحة",)), None
        whole = re.fullmatch(r"([0-9]{1,3})(?:[.,]0+)?", token)       # 70, 70.0 and 070 are the same capacity
        if not whole or not int(whole.group(1)):
            return ParsedLine(line_no, source, "unparsed", issues=("سعة البطارية غير صالحة",)), None
        current = ("battery", None, int(whole.group(1)), False)
        line = line[:mark.start()] + " " + line[mark.end():]
    elif len(known_kinds) == 1 and (not context or context[0] not in known_kinds):
        current = (next(iter(known_kinds)), None, None, False)     # A heading of another kind is not borrowed
    else:
        current = context
    identity_only = bool(known_kinds) and not sizes and not batteries
    line = _BULLET.sub("", line)
    if not sizes and not batteries and not identity_only:
        # A genuine labelled spaced DOT is not an incomplete inherited size.
        raw_dots = set(_RAW_SPACED_DOT.findall(_normal_source(source)))
        marks = _DOT.sub(lambda m: " " if m.group(1) in raw_dots else m.group(), line)
        if _BATTERY_LIKE.search(marks) or _SIZE_LIKE.search(marks):
            return ParsedLine(line_no, source, "unparsed", issues=("مقاس أو سعة غير واضحة",)), None
    new_marker = bool(sizes or batteries)
    if (not new_marker and not any(ch.isdigit() for ch in normalized) and _TITLE.search(normalized)
            and (current is None or _TITLE_SUBJECT.search(normalized))):
        # A heading that names its subject starts a new offer wherever it appears: no size carries over.
        return ParsedLine(line_no, source, "title"), None
    if not new_marker and _SECTION_HEADING.match(normalized):
        return ParsedLine(line_no, source, "unparsed", issues=("عنوان مقاس أو سعة غير محدد",)), None
    if current is None and (code or barcode):
        return ParsedLine(line_no, source, "unparsed", code=code, barcode=barcode,
                          issues=("الكود أو الباركود غير مسجل على صنف؛ أضف المقاس أو سجله على بطاقته",)), None
    if current is None:
        return ParsedLine(line_no, source, "unparsed",
                          issues=("حدد المقاس أو سعة البطارية",)), context
    kind, size, ah, inferred = current
    if inferred:
        issues.append("ترتيب المقاس مفترض، راجع علامة R")
    labels = {"tire": {"اطار", "اطارات", "كاوتش", "كوتش", "كفر", "كفرات", "tire", "tyre", "tires", "tyres"},
              "battery": {"بطاريه", "بطاريات", "battery", "batteries"}}
    # A heading carrying quantity, DOT or PR cannot safely describe every following product.
    if new_marker and (not line or norm_ar(line) in labels[kind]):
        if qty is not None or any("الكمية" in issue for issue in issues):
            return ParsedLine(line_no, source, "unparsed", qty=qty,
                              issues=(*issues, "حدد كمية كل صنف على حدة")), None
        return ParsedLine(line_no, source, "context", kind, size, ah, issues=tuple(issues)), current
    if _METADATA.match(norm_ar(line)) and not (code or barcode):
        return ParsedLine(line_no, source, "unparsed", issues=("عنوان معلومات، راجعه",)), None
    # A malformed size heading must never let its following lines inherit the previous size.
    if not new_marker and re.search(r"\d\s*/\s*\d", line):
        return ParsedLine(line_no, source, "unparsed", issues=("مقاس أو سعر ملتبس",)), None
    if not new_marker and not any(ch.isalpha() for ch in line) and not (code or barcode):
        return ParsedLine(line_no, source, "unparsed", issues=("عنوان أو قيمة غير واضحة",)), None

    date_code, rest = _take_single(_DOT, line, "DOT", issues, lambda token: _supplier_dot(token, source))
    pr, rest = _take_single(_PR, rest, "PR", issues, lambda s: f"{_positive_spec(s)}PR")
    identified = bool(code or barcode)
    if (not rest.strip() or norm_ar(rest) in labels[kind]) and not identified:
        return ParsedLine(line_no, source, "unparsed", kind, size, ah, qty=qty, dot=date_code, pr=pr,
                          issues=(*issues, "حدد مواصفات كل صنف على حدة")), None
    if re.search(r"\b(?:DOT|PR)\b", rest, re.I):
        issues.append("مواصفة غير مكتملة")
    if not new_marker and not identified and _ACCOUNT_NOISE.search(norm_ar(rest)):
        return (ParsedLine(line_no, source, "unparsed", issues=(NOT_A_PRODUCT,)),
                None if _SIZE_LIKE.search(rest) else context)
    rest = _MADE_BEFORE.sub(lambda m: " " if norm_ar(m[1]) in _ORIGINS else m.group(), rest)
    explicit_price = local or bool(_PRICE_LABEL.search(rest))
    foreign_currency = foreign or (foreign_context and not local)
    conditional = bool(commercial or _NON_PRICE_LABEL.search(norm_ar(rest)) or _SET_PRICE.search(norm_ar(rest)))
    if not (foreign_currency or conditional):
        rest = _remove_verified_total(rest, qty, source)
    rest = _PRICE_LABEL.sub(" ", rest)
    unresolved_total = bool(_TOTAL_LABEL.search(norm_ar(rest)))
    conditional = conditional or unresolved_total
    strike = tuple(re.finditer(r"(?<!\S)(?:[0-9]\u0336){1,12}(?!\S)", rest))
    suggested = False
    if (len(strike) == 1 and rest.count("\u0336") == len(strike[0].group()) // 2
            and qty is not None and qty > 0 and local
            and not (issues or foreign_currency or foreign_context or conditional)):
        old = strike[0]
        tail = rest[old.end():].strip()
        active = _NUMBER.match(tail)
        if (active and re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", active.group())
                and _CURRENCY.fullmatch(tail[active.end():].strip())):
            rest = rest[:old.start()] + " " + rest[old.end():]
            suggested = True
    prices = tuple(_NUMBER.finditer(rest))
    price = None
    if foreign_currency:
        issues.append("عملة غير الجنيه المصري أو غير محددة، حدّد السعر بالجنيه المصري")
    elif conditional or len(prices) > 1:
        issues.append("السعر متعدد أو مشروط، حدده يدويًا")
    elif len(prices) == 1:
        token = prices[0].group()
        # Only an isolated number at the end (optionally followed by a currency) is a bare price.
        suffix = _CURRENCY.sub("", rest[prices[0].end():]).strip()
        trailing = not _CARD_QUALIFIERS.sub("", _ORIGIN.sub("", norm_ar(suffix))).strip(" :،,.-")
        doubt = "" if explicit_price else _bare_price_doubt(token)
        if (suffix and not trailing) or re.fullmatch(r"01\d{9}", token) or doubt:
            issues.append(doubt or "رقم يحتاج إلى تحديد السعر")
        else:
            try:
                price = _supplier_price(token, source, explicit_price)
                if price <= 0:
                    raise MoneyError("price must be positive")
                if not explicit_price and price < MIN_BARE_PRICE * 100:
                    price = None
                    issues.append("رقم صغير دون جنيه أو «السعر»؛ حدد السعر")
            except MoneyError:
                price = None
                issues.append("سعر غير صالح")
    else:
        issues.append("السعر غير محدد")

    if price is not None:
        price_match = prices[0]
        rest = rest[:price_match.start()] + " " + rest[price_match.end():]
    rest = _CURRENCY.sub(" ", rest)
    # Match normalized words only for country labels; preserve the exact source separately.
    normalized = norm_ar(_ACRONYM.sub(lambda m: m.group().replace(".", ""), rest))
    # The marking determines the kind; a standalone product label is not a brand.
    prefix = re.match(r"^(\w+)(?:\s*[:=]\s*|\s+)", normalized)
    if prefix and any(prefix[1] in words for words in labels.values()):
        if prefix[1] not in labels[kind]:
            return ParsedLine(line_no, source, "unparsed", kind, size, ah, issues=("نوع الصنف لا يطابق المقاس أو السعة",)), None
        normalized = normalized[prefix.end():]
    label = re.match(r"^(?:ماركه|ماركة|brand)(?:\s*[:=]\s*|\s+)", normalized, re.I)
    if label:
        candidate = normalized[label.end():]
        mentions = _brand_mentions(kind, candidate, local_brands)
        if mentions and mentions[0][0] == 0:
            normalized = candidate
    variants = _variants(normalized)
    normalized = _VARIANT.sub(" ", normalized)
    origins = tuple(dict.fromkeys(_ORIGINS[m.group()] for m in _ORIGIN.finditer(normalized)))
    origin = None
    if len(origins) == 1:
        if _BRAND_ORIGIN.search(normalized):
            issues.append("بلد الماركة ليس بلد التصنيع")
        else:
            origin = origins[0]
            normalized = _MADE_IN.sub(" ", _ORIGIN.sub(" ", normalized))
    elif len(origins) > 1:
        issues.append("بلد التصنيع غير محدد")
    normalized = " ".join(normalized.split())
    mentions = _brand_mentions(kind, normalized, local_brands)
    if len({_brand_key(kind, name) for _, _, name in mentions}) > 1:
        return ParsedLine(line_no, source, "unparsed", kind, size, ah, price=price, qty=qty, dot=date_code,
                          issues=(*issues, "أكثر من ماركة في الصنف؛ حدد المقصودة"), notes=normalized,
                          pr=pr, code=code, barcode=barcode, variants=variants), None
    leading = ""
    if mentions:
        start, end, brand = mentions[0]
        leading = normalized[:start].strip(" :;،,-=")
        remaining = normalized[end:].strip(" :;،,-=")
        if leading:
            if any(word in words for word in leading.split() for other, words in labels.items() if other != kind):
                return ParsedLine(line_no, source, "unparsed", kind, size, ah, issues=("نوع الصنف لا يطابق المقاس أو السعة",)), None
            if leading in labels[kind]:
                leading = ""
    elif code or barcode:
        brand, remaining = None, normalized       # The card is already named: leftover words are not a brand
    else:
        brand, remaining = _unlisted_brand(normalized)
    if normalized in labels[kind]:
        brand, remaining = None, normalized
    # Match full catalogue brands first (e.g. JK Tyre); only an isolated trailing kind label is removable.
    product_label = remaining.strip(" :=")
    if any(product_label in words for words in labels.values()):
        if product_label not in labels[kind]:
            return ParsedLine(line_no, source, "unparsed", kind, size, ah, issues=("نوع الصنف لا يطابق المقاس أو السعة",)), None
        if mentions:
            remaining = ""
    remaining = " ".join(word for word in remaining.split() if word not in labels[kind])
    if not brand and not identified and not variants:
        issues.append("الماركة غير محددة")
    remaining = _BULLET.sub("", remaining)
    # Preserve extra wording without assigning a technical meaning.
    described = _GRADE.intersection(leading.split())
    # A tyre's load and speed index is a known fact, checked against the card, not an unexplained description
    index = _LOAD_INDEX.search(remaining) if kind == "tire" else None
    extra = " ".join(_LOAD_INDEX.sub(" ", remaining, count=1).split()) if index else remaining
    if price is None:
        extra = " ".join(_REFUSED_NUMBER.sub(" ", extra).split())
    unresolved = bool(described or extra and extra != "خط")
    if index:
        issues.append(f"راجع مؤشر الحمل والسرعة «{index.group().upper()}»")
    model = extra if extra and unresolved and not conditional and price is not None else None
    if leading or remaining:
        issues.append("راجع الوصف الإضافي")
    if variants:
        issues.append(f"راجع الوصف «{' '.join(variants)}»")
    notes = " ".join(filter(None, (leading, remaining, *variants)))
    if date_code is None and _DOT.search(line) and "DOT: قيمة غير صالحة" not in issues:
        unresolved = True
    if pr is None and _PR.search(line):
        unresolved, model = True, None
    if len(origins) > 1 or _BRAND_ORIGIN.search(normalized):
        unresolved = True
    if suggested:
        if issues or price is None:
            price, model = None, None
        else:
            issues.append("سعر مقترح من الرقم غير المشطوب؛ راجعه واعتمده صراحة")
    conditions = (source,) if commercial or foreign_currency or unresolved_total else ()
    # An unknown name beside a bare number is not proven a product and may be another heading
    if not (new_marker or mentions or variants or identified or origins or explicit_price) and brand:
        return ParsedLine(line_no, source, "unparsed", kind, size, ah, qty=qty, dot=date_code, pr=pr, notes=normalized,
                          issues=(*issues, "ماركة غير معروفة؛ تأكد أن السطر صنف"), conditions=conditions), None
    if (not brand and not identified and not variants) or (new_marker and price is None and not brand_catalog.find(kind, brand)
                     and (qty is not None or date_code or pr or issues)):
        return ParsedLine(line_no, source, "unparsed", kind, size, ah, price=price, qty=qty,
                          dot=date_code, issues=tuple(issues), notes=notes, pr=pr,
                          conditions=conditions), None
    # Unknown descriptive headings must not leak the preceding product context into following rows.
    next_context = current
    if price is None and not brand_catalog.find(kind, brand):
        next_context = None
    if identity_only:
        next_context = context          # A card's own kind never becomes the heading of the lines below it
    # A size written inside a product line is that product's own: it is no heading for the lines below it.
    if new_marker:
        next_context = None
    return ParsedLine(line_no, source, "item", kind, size, ah, brand, origin, price, qty, date_code,
                      notes, tuple(issues), pr, model, unresolved, conditions, code, barcode, variants), next_context


def parse_offer_text(text: str, *, brands=None, identities=None) -> tuple[ParsedLine, ...]:
    """`identities` maps a card code or barcode (scanner spelling) to its ("code"|"barcode", kind)."""
    if len(text) > MAX_TEXT:
        raise ValueError("النص أكبر من الحد المسموح")
    sources = text.split("\n")
    if len(sources) > MAX_LINES or any(len(source) > MAX_LINE for source in sources):
        raise ValueError("عدد الأصناف والعناوين أو طول أحدها أكبر من الحد المسموح")
    local = _local_brand_names(brands or {})
    result, declarations = _parse_sources(sources, local=local, identities=identities)
    last_item = max((row.line_no for row in result if row.status == "item"), default=0)
    foreign_before = max((line_no for line_no, foreign, all_prices in declarations
                          if foreign and (all_prices or line_no > last_item)), default=0)
    if len({foreign for _, foreign, all_prices in declarations if all_prices}) > 1:
        foreign_before = len(sources) + 1  # Conflicting message-wide declarations cannot resolve bare prices.
    if last_item and foreign_before:
        result, _ = _parse_sources(sources, foreign_before=foreign_before, local=local, identities=identities)
    return tuple(result)


_PRICE_ALONE = re.compile(
    rf"^(?:(?:ال)?سعر\s*[:=]?\s*(?P<a>\d[\d,]*)(?:\s*(?:{_CURRENCY.pattern}))?|"
    rf"(?P<b>\d[\d,]*)\s*(?:{_CURRENCY.pattern}))$", re.I)


def _price_below(line_no, source, rows):
    """(the product row above given this line's labelled price, its index), or None."""
    match = _PRICE_ALONE.match(_normal_source(source))
    index = len(rows) - 1
    while index >= 0 and rows[index].status == "blank":
        index -= 1
    if not match or index < 0:
        return None
    row = rows[index]
    if row.status != "item" or row.price is not None or row.issues.count("السعر غير محدد") != 1:
        return None
    try:
        price = parse_money((match["a"] or match["b"]).replace(",", ""))
    except MoneyError:
        return None
    if price <= 0:
        return None
    issues = tuple(issue for issue in row.issues if issue != "السعر غير محدد")
    return replace(row, price=price, issues=(*issues, "السعر مأخوذ من السطر التالي؛ راجعه")), index


def _parse_sources(sources, foreign_before=0, local=None, identities=None):
    result, declarations, context, foreign_context = [], [], None, False
    struck_heading = False
    for line_no, source in enumerate(sources, 1):
        if not (foreign_context or line_no < foreign_before) and (found := _price_below(line_no, source, result)):
            result[found[1]] = found[0]
            result.append(ParsedLine(line_no, source, "title"))
            continue
        parsed, context = _parse_line(line_no, source, context, foreign_context or line_no < foreign_before, local,
                                      identities)
        struck = bool(_STRUCK.search(source))
        if parsed.status == "context":
            struck_heading = struck
        elif struck and parsed.status != "item" and (_SIZE.search(source) or _BATTERY.search(source)):
            struck_heading = True       # A crossed-out heading taints the lines it was meant to head
        inherits = struck_heading and not (_SIZE.search(source) or _BATTERY.search(source))
        if parsed.status == "item" and "~" in source and not struck:
            parsed = replace(parsed, issues=(*parsed.issues, "رمز ~ في السطر قد يعني سعرًا تقريبيًا؛ راجعه"))
        if parsed.status == "item" and (struck or inherits):
            parsed = replace(parsed, issues=(*parsed.issues, STRUCK_LINE))
        if parsed.status == "condition":
            line = _BULLET.sub("", _normal_source(source))
            declaration = _price_currency(line, norm_ar(line), *_currency_flags(line))
            if declaration is not None:
                foreign_context = declaration
                declarations.append((line_no, declaration, bool(_ALL_PRICE_LABEL.match(norm_ar(line)))))
        result.append(parsed)
    return result, declarations


def _brand_key(kind, brand):
    entry = brand_catalog.find(kind, brand)
    return norm_ar(entry.brand if entry else brand)


def _listed(kind, brand):
    return bool(brand and brand_catalog.find(kind, brand))


ORIGIN_MISSING = "origin_missing"
ORIGIN_DIFFERS = "origin_differs"
IDENTITY_CONFLICT = "identity_conflict"
BRAND_UNLISTED = "brand_unlisted"
BRAND_DETAIL = "brand_detail"
CODE_UNKNOWN = "code_unknown"


@dataclass(frozen=True)
class Near:
    """An item that matches the offer line except for one fact the card cannot confirm."""
    item_id: int
    reason: str            # one of the module's reason constants
    card_origin: str = ""
    detail: str = ""       # what contradicts, for an identity conflict

    def text(self, offered: str) -> str:
        if self.reason == ORIGIN_MISSING:
            return "بلد الصنع غير مسجل في بطاقة الصنف"
        if self.reason == IDENTITY_CONFLICT:
            return f"الكود أو الباركود يطابق هذا الصنف لكن {self.detail or 'الآخر لا يطابقه'}؛ احسم التعارض"
        if self.reason == CODE_UNKNOWN:
            return "الكود أو الباركود المكتوب في العرض غير موجود في بطاقات الأصناف؛ تحقق أنه الصنف المقصود"
        if self.reason == BRAND_DETAIL:
            return "راجع الوصف الإضافي في بطاقة الصنف قبل المطابقة"
        if self.reason == BRAND_UNLISTED:
            return "الماركة غير مدرجة في الكتالوج وتهجئتها تختلف عن العرض؛ تأكد أنها الماركة نفسها"
        return f"بلد الصنع في بطاقة الصنف {self.card_origin} والعرض {offered}"


def _owned(value, item) -> bool:
    return bool(value) and scanner_fix(value) in {scanner_fix(getattr(item, name, "") or "")
                                                  for name in ("code", "barcode") if getattr(item, name, "")}


def _has_identity(line, item) -> bool:
    """The item owns at least one of the code or barcode the offer line states."""
    return _owned(line.code, item) or _owned(line.barcode, item)


def _identity_agrees(line, item) -> bool:
    """Every stated identifier must match its named field, never the other field."""
    return all(scanner_fix(value) == scanner_fix(getattr(item, field, "") or "")
               for field, value in (("code", line.code), ("barcode", line.barcode)) if value)


def identity_difference(line: ParsedLine, item) -> str:
    """The code or barcode stated by the line that the card does not carry; empty when they agree."""
    for field, label in (("code", "الكود"), ("barcode", "الباركود")):
        value = getattr(line, field)
        card = str(getattr(item, field, "") or "")
        if value and scanner_fix(value).casefold() != scanner_fix(card).casefold():
            return f"{label} في السطر {ltr(value)} وفي البطاقة {ltr(card) if card else 'غير محدد'}"
    return ""


def spec_mismatch(line: ParsedLine, item, *, identity: bool = False, brand: bool = True) -> str:
    """Why the card contradicts the line on kind, brand, marking, PR or model; empty when they agree.

    An identified item (by code or barcode) needs no brand in the line, and its descriptive text is not a model.
    """
    if not item.active:
        return "الصنف غير نشط"
    if line.kind and item.kind != line.kind:
        return "نوع الصنف يختلف"
    card_brand, detail, _ = _card_brand(item.kind, item.brand)
    card_variants = _variants(detail)
    if brand and (line.brand or not identity):
        if not card_brand and (not card_variants or not line.brand and not identity):
            return f"الماركة في البطاقة {item.brand or 'غير محددة'} والعرض {line.brand or 'غير محدد'}"
        if (card_brand or line.brand) and _brand_key(item.kind, card_brand) != _brand_key(line.kind, line.brand):
            return f"الماركة في البطاقة {item.brand or 'غير محددة'} والعرض {line.brand or 'غير محدد'}"
    if brand and line.variants != card_variants and (line.variants or not identity):
        return (f"وصف الصنف في البطاقة «{' '.join(card_variants) or 'بلا وصف'}» "
                f"والعرض «{' '.join(line.variants) or 'بلا وصف'}»")
    if brand and "خط" in detail.split() and (not identity or line.notes) and "خط" not in line.notes.split():
        return f"وصف الماركة في البطاقة {detail} يحتاج مراجعة"
    attrs = item.attrs
    offered = _load_index(line.notes) if line.kind == "tire" else ""
    stored = _load_index(f"{attrs.get('li') or ''}{attrs.get('si') or ''}") or _load_index(getattr(item, "name", ""))
    if offered and stored and offered != stored:
        return f"مؤشر الحمل والسرعة في البطاقة {stored} والعرض {offered}"
    if line.size:
        try:
            if validate.tire_size(attrs.get("size", ""))["size"] != line.size:
                return f"المقاس في البطاقة {attrs.get('size') or 'غير محدد'} والعرض {line.size}"
        except validate.ValidationError:
            return f"مقاس البطاقة غير مقروء: {attrs.get('size') or 'غير محدد'}"
    if line.ah is not None and not validate.same_amp_hours(attrs.get("ah", ""), line.ah):
        return f"السعة في البطاقة {attrs.get('ah') or 'غير محددة'} والعرض {line.ah}"
    if line.pr and norm_ar(attrs.get("pr", "")).replace(" ", "") != norm_ar(line.pr):
        return f"PR في البطاقة {attrs.get('pr') or 'غير محدد'} والعرض {line.pr}"
    model_matches = bool(line.model and norm_ar(item.model) == norm_ar(line.model))
    if identity:
        words = set(norm_ar(" ".join(str(getattr(item, k, "") or "") for k in ("name", "brand", "model"))).split())
        extra = [w for w in _VARIANT.sub(" ", _CARD_QUALIFIERS.sub(" ", line.notes)).split()
                 if w not in words and any(map(str.isalnum, w))]
        if extra and not model_matches:
            return f"وصف «{' '.join(extra)}» غير موجود في البطاقة (الموديل {item.model or 'غير محدد'})"
    if not identity and line.unresolved_specs and not model_matches:
        return f"الموديل في البطاقة {item.model or 'غير محدد'} والعرض {line.model or 'وصف غير محسوم'}"
    return ""


def _same_item_spec(line: ParsedLine, item, *, identity: bool = False, brand: bool = True) -> bool:
    return not spec_mismatch(line, item, identity=identity, brand=brand)


def _origin_ok(line, item) -> bool:
    _, _, embedded = _card_brand(item.kind, item.brand)
    actual = item.attrs.get("origin", "")
    if embedded and (len(embedded) != 1 or actual and not countries.same(actual, embedded[0])):
        return False
    return not line.origin or countries.same(actual, line.origin)


def match_candidates(line: ParsedLine, items) -> tuple[int, ...]:
    """Items confirmed by every stated fact, the manufacturing country included (spelling-insensitive).

    A code or barcode that belongs to an item in `items` decides which item is meant: only that item can match,
    and only when the rest of the line does not contradict it.
    """
    if line.status != "item" or not line.kind or not (line.brand or line.variants or line.code or line.barcode):
        return ()
    identified = [item for item in items if _has_identity(line, item)]
    if identified:
        return tuple(dict.fromkeys(item.id for item in identified if _identity_agrees(line, item)
                                   and _same_item_spec(line, item, identity=True) and _origin_ok(line, item)))
    if line.code or line.barcode:
        return ()       # a code nobody owns is never a reason to fall back to the brand: it is only reviewed
    return tuple(dict.fromkeys(item.id for item in items if _same_item_spec(line, item) and _origin_ok(line, item)))


def _origin_near(line, item):
    card = str(item.attrs.get("origin") or "").strip()
    _, _, embedded = _card_brand(item.kind, item.brand)
    if embedded and (len(embedded) != 1 or card and not countries.same(card, embedded[0])):
        return Near(item.id, BRAND_DETAIL)
    if not card:
        return Near(item.id, ORIGIN_MISSING)
    return None if countries.same(card, line.origin) else Near(item.id, ORIGIN_DIFFERS, card)


def near_matches(line: ParsedLine, items) -> tuple[Near, ...]:
    """Items that fit the line except for one fact, for review: never confirmed, never chosen silently.

    A card with no manufacturing country cannot confirm the offer's country and a card with another one
    contradicts it (the brand's own country is a different fact and is never consulted). An item that owns the
    stated code or barcode but contradicts the line is reported as a conflict. An unlisted brand written
    differently from the card's unlisted brand cannot be proven the same, so those cards are only suggested.
    """
    if line.status != "item" or not line.kind or not (line.brand or line.variants or line.code or line.barcode):
        return ()
    found = {}
    identified = [item for item in items if _has_identity(line, item)]
    for item in identified:
        if not item.active:
            continue
        reason = spec_mismatch(line, item, identity=True)
        if not _identity_agrees(line, item) or reason:
            found[item.id] = Near(item.id, IDENTITY_CONFLICT, detail=reason)
        elif not _origin_ok(line, item) and (near := _origin_near(line, item)):
            found[item.id] = near
    if identified:
        return tuple(found.values())
    if not (line.brand or line.variants):
        return ()
    unowned = bool(line.code or line.barcode)
    for item in items:
        card_brand, detail, _ = _card_brand(item.kind, item.brand)
        if (line.variants and not line.brand and not card_brand and _variants(detail) == line.variants
                and _same_item_spec(line, item, brand=False) and _origin_compatible_or_blank(line, item)):
            found[item.id] = Near(item.id, BRAND_DETAIL)     # Same grade words, but neither names a maker
        elif (detail and not line.variants and not line.notes and _brand_key(item.kind, card_brand) == _brand_key(line.kind, line.brand)
                and _same_item_spec(line, item, brand=False) and _origin_compatible_or_blank(line, item)):
            found[item.id] = Near(item.id, BRAND_DETAIL)
        elif _same_item_spec(line, item) and unowned:
            found[item.id] = Near(item.id, CODE_UNKNOWN)
        elif _same_item_spec(line, item):
            if not _origin_ok(line, item) and (near := _origin_near(line, item)):
                found[item.id] = near
        elif (not _listed(line.kind, line.brand) and not _listed(item.kind, card_brand) and card_brand
              and _same_item_spec(line, item, brand=False) and _origin_compatible_or_blank(line, item)):
            found[item.id] = Near(item.id, BRAND_UNLISTED)
    return tuple(found.values())


def _origin_compatible_or_blank(line, item) -> bool:
    card = str(item.attrs.get("origin") or "").strip()
    return not (line.origin and card) or countries.same(card, line.origin)
