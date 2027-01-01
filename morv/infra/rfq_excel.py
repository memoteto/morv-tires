"""Supplier quote workbook: export a blank template for a request and read a filled one for review."""
import uuid
import zipfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from morv.core.money import MoneyError, parse_money
from morv.core.rfq import QuoteLine, RfqError
from morv.infra import rfq
from morv.infra.users import has_permission

MARK = "morv-rfq-quote-v1"
MAX_BYTES = 2_000_000
HEAD, FIRST = 13, 14
PRICE_MODES = {"دون ضريبة": "none", "الأسعار غير شاملة": "exclusive", "الأسعار شاملة": "inclusive",
               "غير محدد": "unknown"}
_FIELDS = (("reference", "مرجع عرض المورد"), ("price_mode", "أساس الأسعار"), ("freight", "الشحن (جنيه)"),
           ("payment_days", "أيام الائتمان"), ("lead_days", "أيام التوريد"), ("warranty", "الضمان"))
_COLUMNS = ("#", "الصنف", "الكمية المطلوبة", "أقل سنة تصنيع", "الكمية المتاحة", "سعر الوحدة (جنيه)", "DOT",
            "ملاحظات", "مفتاح السطر")


@dataclass(frozen=True)
class ImportedQuote:
    request_id: int
    revision_id: int
    header: dict
    lines: tuple[QuoteLine, ...]
    skipped: int


def _require(con, by, perm):
    if by is None or not has_permission(con, by, perm):
        raise RfqError("لا تملك صلاحية طلبات عروض الأسعار المطلوبة")


def _put(sheet, row, col, value):
    """Write a cell; text starting with = is stored as a string so Excel never runs it as a formula."""
    cell = sheet.cell(row, col, value)
    if isinstance(value, str) and value.startswith("="):
        cell.data_type = "s"
    return cell


def export_template(con, by, request_id, path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, Protection
    from openpyxl.worksheet.datavalidation import DataValidation
    _require(con, by, "purchases.rfq.view")
    request = rfq.get_request(con, by, request_id)
    if request["state"] != "open":
        raise RfqError("الطلب ملغى؛ لا يصدَّر له قالب")
    book = Workbook()
    sheet = book.active
    sheet.title = "عرض السعر"
    sheet.sheet_view.rightToLeft = True
    sheet["A1"] = f"طلب عرض أسعار {request['number']}"
    sheet["A1"].font = Font(bold=True, size=14)
    for row, (label, value) in enumerate((("تاريخ الطلب", request["issued"]), ("صالح حتى", request["expires"])), 3):
        _put(sheet, row, 1, label)
        _put(sheet, row, 2, value)
    for row, (_, label) in enumerate(_FIELDS, 5):
        sheet.cell(row, 1, label)
        sheet.cell(row, 2).protection = Protection(locked=False)
    sheet["A11"] = "املأ الخلايا المظللة فقط: ما يُترك فارغًا يُعدّ غير مقدم. لا تغيّر الأعمدة ولا مفتاح السطر."
    modes = DataValidation(type="list", formula1='"' + ",".join(PRICE_MODES) + '"', allow_blank=True)
    sheet.add_data_validation(modes)
    modes.add("B6")
    for col, name in enumerate(_COLUMNS, 1):
        sheet.cell(HEAD, col, name).font = Font(bold=True)
    for no, line in enumerate(request["lines"], 1):
        row = FIRST + no - 1
        for col, value in enumerate((no, line["item_snapshot"]["name"], line["qty"], line["minimum_year"],
                                     None, None, None, None, line["id"]), 1):
            _put(sheet, row, col, value)
        for col in (5, 6, 7, 8):
            sheet.cell(row, col).protection = Protection(locked=False)
        sheet.cell(row, 7).number_format = "@"
        sheet.cell(row, 6).number_format = "0.00"
    sheet.column_dimensions["B"].width = 36
    sheet.column_dimensions["I"].hidden = True
    meta = book.create_sheet("meta")
    meta["A1"], meta["B1"], meta["B2"] = MARK, request["request_id"], request["revision_id"]
    meta.sheet_state = "hidden"
    book.save(path)


def _money(value, label):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise RfqError(f"{label}: قيمة غير صالحة")
    try:
        text = format(Decimal(repr(value)), "f") if isinstance(value, (int, float)) else str(value)
        return parse_money(text)
    except (MoneyError, InvalidOperation) as error:
        raise RfqError(f"{label}: {error}") from error


def _count(value, label):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation as error:
        raise RfqError(f"{label}: ليس عددًا صحيحًا") from error
    if number != number.to_integral_value() or number < 0:
        raise RfqError(f"{label}: ليس عددًا صحيحًا موجبًا")
    return int(number)


def _text(value, label):
    if value is None:
        return ""
    text = str(value).strip()
    if text.startswith("="):
        raise RfqError(f"{label}: الصيغ غير مسموحة في الملف")
    return text


def read_quote(con, by, request_id, path) -> ImportedQuote:
    """Reads values only; the caller reviews the lines and saves through the normal quote path."""
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException
    _require(con, by, "purchases.rfq.quotes")
    request = rfq.get_request(con, by, request_id)
    path = Path(path)
    if request["state"] != "open":
        raise RfqError("الطلب ملغى؛ لا يستورد له عرض")
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise RfqError("الملف غير موجود أو أكبر من الحد المسموح (2 ميجابايت)")
    try:
        book = load_workbook(path, read_only=True, data_only=False)
    except (zipfile.BadZipFile, OSError, KeyError, ValueError, InvalidFileException, SyntaxError) as error:
        raise RfqError("الملف ليس مصنف Excel (xlsx) صالحًا") from error
    try:
        if "meta" not in book.sheetnames or "عرض السعر" not in book.sheetnames:
            raise RfqError("الملف ليس قالب عرض سعر من البرنامج")
        meta = list(book["meta"].iter_rows(min_row=1, max_row=2, max_col=2, values_only=True))
        if len(meta) < 2 or meta[0][0] != MARK or (meta[0][1], meta[1][1]) != (request["request_id"],
                                                                              request["revision_id"]):
            raise RfqError("القالب لا يخص هذا الطلب أو إصداره الحالي؛ صدّر قالبًا جديدًا")
        rows = list(book["عرض السعر"].iter_rows(min_row=1, max_row=FIRST + len(request["lines"]) + 5,
                                                max_col=len(_COLUMNS), values_only=True))
    finally:
        book.close()
    rows += [()] * (FIRST + len(request["lines"]) + 6 - len(rows))

    def cell(row, col):
        return rows[row - 1][col - 1] if len(rows[row - 1]) >= col else None

    header = {name: cell(row, 2) for row, (name, _) in enumerate(_FIELDS, 5)}
    header["reference"] = _text(header["reference"], "مرجع العرض")
    header["warranty"] = _text(header["warranty"], "الضمان")
    mode = _text(header["price_mode"], "أساس الأسعار")
    if mode and mode not in PRICE_MODES:
        raise RfqError("أساس الأسعار غير معروف؛ اختره من القائمة")
    header["price_mode"] = PRICE_MODES.get(mode)
    header["freight"] = _money(header["freight"], "الشحن")
    for name, label in (("payment_days", "أيام الائتمان"), ("lead_days", "أيام التوريد")):
        header[name] = _count(header[name], label)
    known = {line["id"]: line for line in request["lines"]}
    seen, lines, skipped = set(), [], 0
    for row in range(FIRST, FIRST + len(known) + 1):
        key = cell(row, 9)
        if key is None:
            continue
        label = f"السطر {row - FIRST + 1}"
        if type(key) is float and key.is_integer():
            key = int(key)
        if key not in known or key in seen:
            raise RfqError(f"{label}: مفتاح سطر غير معروف أو مكرر")
        seen.add(key)
        qty, price = _count(cell(row, 5), f"{label} الكمية"), _money(cell(row, 6), f"{label} السعر")
        dot = _text(cell(row, 7), f"{label} DOT")
        if isinstance(cell(row, 7), (int, float)) and not isinstance(cell(row, 7), bool):
            dot = str(int(cell(row, 7))).zfill(4)
        if qty is None:
            if price is not None or dot:
                raise RfqError(f"{label}: أدخل الكمية المتاحة مع السعر")
            skipped += 1
            continue
        line = QuoteLine(key, uuid.uuid4().hex, qty, price, dot=dot or None,
                         notes=_text(cell(row, 8), f"{label} الملاحظات"))
        line.validate()
        lines.append(line)
    if not lines:
        raise RfqError("لا توجد أسطر معبأة في الملف")
    return ImportedQuote(request["request_id"], request["revision_id"], header, tuple(lines), skipped)

