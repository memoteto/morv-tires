"""Parse pasted supplier offers without assigning unsupported meanings or changing catalogue data."""
from dataclasses import dataclass
import re
import unicodedata

from morv.core import brand_catalog, dot, validate
from morv.core.money import MoneyError, parse_money, to_latin
from morv.core.text import norm_ar, strip_marks

MAX_TEXT = 80_000
MAX_LINES = 500
MAX_LINE = 2_000

# Only complete marking tokens are considered; the catalogue validator remains authoritative.
_SIZE = re.compile(
    r"(?<![\w/])(?:\d{2}X\d{1,2}\.\d{2}R\d{2}(?:\.5)?(?:LT)?|"
    r"\d{2,3}\s*/\s*\d{2,3}\s*(?:Z?R|B|-|/)\s*\d{2,3}(?:\.5)?(?:C|LT)?|"
    r"\d{1,3}(?:\.\d{2})?\s*[R-]\s*\d{2}(?:\.5)?(?:C|LT)?)(?![\w/])", re.I)
_BATTERY = re.compile(r"(?<!\w)(\d{1,3})\s*(?:AH|أمبير|امبير|امپر)(?!\w)", re.I)
_NUMBER = re.compile(r"(?<![\w.,+−–—-])(?:[-+−–—]\s*)?\d[\d,.]*(?![\w.,])")
_NUMERIC_SPEC = r"[+−-]?\s*\d[\d,.]*(?:\s*(?:[-−–—/]|إلى|الى|أو|او|و)\s*[+−-]?\s*\d[\d,.]*)?"
_QTY_UNIT = r"(?:قطع(?:ة|ه)?|وحد[ةه]|pcs|pieces?)"
_QTY_WORD = rf"(?:{_QTY_UNIT}|كمي[ةه]|عدد)"
_QTY = re.compile(
    rf"(?<![\w.,+−–—/-])(?:(?:الكمي[ةه]|عدد|qty)\s*[:=]?\s*(?P<prefix>{_NUMERIC_SPEC})"
    rf"(?![\w.,])(?:\s*{_QTY_UNIT})?|(?P<suffix>{_NUMERIC_SPEC})\s*{_QTY_WORD})(?!\w)", re.I)
_DOT = re.compile(rf"\bDOT\s*[:=]?\s*({_NUMERIC_SPEC})(?![\w.,])", re.I)
_PR = re.compile(rf"(?<![\w.,+−–—/-])({_NUMERIC_SPEC})\s*PR(?!\w)", re.I)
_CURRENCY = re.compile(r"(?<!\w)(?:جنيه(?:ا|ات)?|ج\s*\.?\s*م\.?|ج|EGP|LE)(?!\w)", re.I)
_FOREIGN_CURRENCY = re.compile(
    r"(?<!\w)(?:USD|EUR|GBP|SAR|AED|KWD|QAR|BHD|OMR|JOD|JPY|CNY|TRY|CAD|AUD|CHF|"
    r"INR|RUB|IQD|LYD|TND|DZD|MAD|SDG|SYP|LBP|YER|دولار|دولارات|يورو|ريال|ريالات|"
    r"درهم|دراهم|دينار|دنانير|استرليني|استرلينيه|ليره|روبل|رنمينبي)(?!\w)", re.I)
_CONDITIONAL = re.compile(
    r"(?<!\w)(?:اجل|آجل|نقد[يى]|كاش|تقسيط|مع القديم|بدون القديم|بالقديم|"
    r"سعر الجمل[ةه]|سعر القطاع[يى]|للجمل[ةه]|للقطاع[يى]|بدل القديم|cash|credit)(?!\w)", re.I)
# These are explicit demonyms in the source, not a deduction from the brand.
_ORIGINS = {
    "صيني": "الصين", "الصين": "الصين", "تايلندي": "تايلاند",
    "تايلاندي": "تايلاند", "تايلاند": "تايلاند", "تركي": "تركيا",
    "تركيا": "تركيا", "مصري": "مصر", "مصر": "مصر", "ياباني": "اليابان",
    "اليابان": "اليابان", "كوريا الجنوبية": "كوريا الجنوبية",
    "اندونيسي": "إندونيسيا", "اندونيسيا": "إندونيسيا", "فيتنامي": "فيتنام",
    "فيتنام": "فيتنام", "هندي": "الهند", "الهند": "الهند",
    "الماني": "ألمانيا", "المانيا": "ألمانيا", "فرنسي": "فرنسا", "فرنسا": "فرنسا",
    "ايطالي": "إيطاليا", "ايطاليا": "إيطاليا", "امريكي": "الولايات المتحدة",
    "الولايات المتحدة": "الولايات المتحدة", "ماليزي": "ماليزيا", "ماليزيا": "ماليزيا",
    "تايواني": "تايوان", "تايوان": "تايوان",
}
_ORIGINS = {norm_ar(k): v for k, v in _ORIGINS.items()}
_ORIGIN = re.compile(
    r"(?<!\w)(" + "|".join(re.escape(k) for k in sorted(_ORIGINS, key=len, reverse=True)) + r")(?!\w)")
_METADATA = re.compile(
    r"^(?:عرض|عروض|اسعار|الاسعار|السعر|التاريخ|الشحن|التوصيل|التسليم|الضريبه|"
    r"المورد|صلاحية العرض|صلاحيه العرض|ملاحظات|للتواصل|تليفون|واتساب|صباح الخير|مساء الخير)(?:\s|:|$)")
_NON_PRICE_LABEL = re.compile(
    r"(?<!\w)(?:سنه|سنة|تاريخ|انتاج|إنتاج|تصنيع|ضمان|warranty|model|موديل|خصم|نسبه|نسبة|"
    r"شحن|توصيل|تليفون|موبايل|واتساب|مده|مدة|شهر|اشهر|أشهر|عدد|كميه|qty|tel)(?!\w)", re.I)
_BULLET = re.compile(r"^[\s*•●◼▪➖–—:|]+|[\s*•●◼▪➖–—:|]+$")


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


def _normal_source(text):
    return to_latin(strip_marks(unicodedata.normalize("NFKC", text))).strip()


def _size(text):
    compact = re.sub(r"\s+", "", text).upper()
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
        return None, line
    remaining = _QTY.sub(" ", line)
    if len(matches) != 1:
        issues.append("الكمية: أكثر من قيمة")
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


def _brand(text, kind):
    tokens = text.strip().split()
    for count in range(len(tokens), 0, -1):
        prefix = " ".join(tokens[:count])
        entry = brand_catalog.find(kind, prefix)
        if entry:
            return entry.display, " ".join(tokens[count:])
    if tokens and any(ch.isalpha() for ch in tokens[0]):
        return tokens[0], " ".join(tokens[1:])
    return None, text


def _parse_line(line_no, source, context):
    line = _normal_source(source)
    line = _BULLET.sub("", line)
    if not line:
        return ParsedLine(line_no, source, "blank"), context
    issues = []
    qty, line = _quantity(line, issues)
    sizes, batteries = tuple(_SIZE.finditer(line)), tuple(_BATTERY.finditer(line))
    if len(sizes) + len(batteries) > 1:
        return ParsedLine(line_no, source, "unparsed", issues=("أكثر من مقاس أو أمبير",)), None
    inferred = False
    if sizes:
        mark = sizes[0]
        try:
            size, inferred = _size(mark.group())
        except validate.ValidationError as error:
            return ParsedLine(line_no, source, "unparsed", issues=(str(error),)), None
        current = ("tire", size, None, inferred)
        line = line[:mark.start()] + " " + line[mark.end():]
    elif batteries:
        mark = batteries[0]
        ah = int(mark.group(1))
        if not ah:
            return ParsedLine(line_no, source, "unparsed", issues=("سعة البطارية غير صالحة",)), None
        current = ("battery", None, ah, False)
        line = line[:mark.start()] + " " + line[mark.end():]
    else:
        current = context
    line = _BULLET.sub("", line)
    new_marker = bool(sizes or batteries)
    if current is None:
        return ParsedLine(line_no, source, "unparsed",
                          issues=("حدد المقاس أو سعة البطارية",)), context
    kind, size, ah, inferred = current
    if inferred:
        issues.append("ترتيب المقاس مفترض، راجع علامة R")
    labels = {"tire": {"اطار", "اطارات", "كاوتش", "tire", "tyre", "tires", "tyres"},
              "battery": {"بطاريه", "بطاريات", "battery", "batteries"}}
    if new_marker and (not line or norm_ar(line) in labels[kind]):
        return ParsedLine(line_no, source, "context", kind, size, ah, issues=tuple(issues)), current
    if _METADATA.match(norm_ar(line)):
        return ParsedLine(line_no, source, "unparsed", issues=("سطر معلومات، راجعه",)), None
    # A malformed size heading must never let its following lines inherit the previous size.
    if not new_marker and re.search(r"\d\s*/\s*\d", line):
        return ParsedLine(line_no, source, "unparsed", issues=("مقاس أو سعر ملتبس",)), None
    if not new_marker and not any(ch.isalpha() for ch in line):
        return ParsedLine(line_no, source, "unparsed", issues=("عنوان أو قيمة غير واضحة",)), None

    date_code, rest = _take_single(_DOT, line, "DOT", issues, dot.parse_dot)
    pr, rest = _take_single(_PR, rest, "PR", issues, lambda s: f"{_positive_spec(s)}PR")
    foreign_currency = bool(_FOREIGN_CURRENCY.search(norm_ar(rest)) or
                            any(unicodedata.category(ch) == "Sc" for ch in rest))
    conditional = bool(_CONDITIONAL.search(rest) or _NON_PRICE_LABEL.search(norm_ar(rest)))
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
        if suffix or re.fullmatch(r"01\d{9}", token):
            issues.append("رقم يحتاج إلى تحديد السعر")
        else:
            try:
                price = parse_money(token)
                if price <= 0:
                    raise MoneyError("price must be positive")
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
    normalized = norm_ar(rest)
    origins = tuple(_ORIGIN.finditer(normalized))
    origin = None
    if len(origins) == 1:
        origin = _ORIGINS[origins[0].group()]
        normalized = _ORIGIN.sub(" ", normalized)
    elif len(origins) > 1:
        issues.append("بلد التصنيع غير محدد")
    brand, remaining = _brand(" ".join(normalized.split()), kind)
    if not brand:
        issues.append("الماركة غير محددة")
    remaining = _BULLET.sub("", remaining)
    # Preserve extra wording without assigning a technical meaning.
    unresolved = bool(remaining and remaining != "خط")
    model = remaining if unresolved and not conditional and price is not None else None
    if remaining:
        issues.append("راجع الوصف الإضافي")
    if date_code is None and _DOT.search(line):
        unresolved = True
    if pr is None and _PR.search(line):
        unresolved, model = True, None
    if len(origins) > 1:
        unresolved = True
    if not brand:
        return ParsedLine(line_no, source, "unparsed", kind, size, ah, price=price, qty=qty,
                          dot=date_code, issues=tuple(issues), notes=remaining, pr=pr), current
    return ParsedLine(line_no, source, "item", kind, size, ah, brand, origin, price, qty, date_code,
                      remaining, tuple(issues), pr, model, unresolved), current


def parse_offer_text(text: str) -> tuple[ParsedLine, ...]:
    if len(text) > MAX_TEXT:
        raise ValueError("النص أكبر من الحد المسموح")
    sources = text.split("\n")
    if len(sources) > MAX_LINES or any(len(source) > MAX_LINE for source in sources):
        raise ValueError("عدد الأسطر أو طول أحدها أكبر من الحد المسموح")
    result, context = [], None
    for line_no, source in enumerate(sources, 1):
        parsed, context = _parse_line(line_no, source, context)
        result.append(parsed)
    return tuple(result)


def _brand_key(kind, brand):
    entry = brand_catalog.find(kind, brand)
    return norm_ar(entry.brand if entry else brand)


def match_candidates(line: ParsedLine, items) -> tuple[int, ...]:
    if line.status != "item" or not line.brand or not line.kind:
        return ()
    matches = []
    for item in items:
        if not item.active or item.kind != line.kind or _brand_key(item.kind, item.brand) != _brand_key(
                line.kind, line.brand):
            continue
        attrs = item.attrs
        if line.size:
            try:
                size = validate.tire_size(attrs.get("size", ""))["size"]
            except validate.ValidationError:
                continue
            if size != line.size:
                continue
        if line.ah is not None and norm_ar(str(attrs.get("ah", ""))) != str(line.ah):
            continue
        if line.origin and norm_ar(attrs.get("origin", "")) != norm_ar(line.origin):
            continue
        if line.pr and norm_ar(attrs.get("pr", "")).replace(" ", "") != norm_ar(line.pr):
            continue
        if line.unresolved_specs and (not line.model or norm_ar(item.model) != norm_ar(line.model)):
            continue
        matches.append(item.id)
    return tuple(dict.fromkeys(matches))
