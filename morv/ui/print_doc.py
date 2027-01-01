"""Builds every printed document from the approved design in design/Shop.dc.html, for sheet and roll."""
import math
import re
from dataclasses import dataclass, field, replace
from html import escape

from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt, QUrl
from PySide6.QtGui import QFont, QFontMetricsF, QImage, QPageLayout, QPageSize, QPainter, QTextDocument
from PySide6.QtPrintSupport import QPrinter

from morv.core.money import fmt
from morv.infra.shop import seller_fields
from morv.ui import icons, theme

BLUE = "#1F5FD6"
INK = "#1F2937"
MUTED = "#4B5563"
LINE = "#E1E6EE"
FILL = "#F3F5F9"
DASH = "#C9D2DF"
ICON_URL = "morv:icon/"       # a file:// image never loads in a QTextDocument
LOGO_URL = "morv:logo"
FOOT_ICONS = ("pin", "phone", "chat", "clock")
CLAUSE_FONT_SIZES = (11.0, 10.5, 10.0)


@dataclass(frozen=True)
class Shape:
    key: str
    label: str
    width_mm: float
    height_mm: float
    margin_mm: float
    scale: float                     # type size against the A4 sheet, which the design draws at 1.0
    roll: bool = False


SHAPES = {
    "a4": Shape("a4", "A4", 210, 297, 12, 1.0),
    "a5": Shape("a5", "A5", 148, 210, 10, 0.86),
    "r80": Shape("r80", "رول 80مم", 80, 297, 4, 0.78, roll=True),
    "r58": Shape("r58", "رول 58مم", 58, 297, 3, 0.68, roll=True),
}


@dataclass
class Line:
    name: str
    detail: str = ""                 # the design prints it next to the name after a middle dot
    qty: str = ""
    price: int = 0
    total: int = 0
    discount: int | None = None
    tax_amount: int | None = None


@dataclass(frozen=True)
class DocumentGrid:
    headers: tuple[str, ...]
    widths: tuple[int, ...]
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class Agreement:
    buyer: tuple[tuple[str, str], ...]
    guarantor: tuple[tuple[str, str], ...]
    heading: str
    clauses: tuple[str, ...] | None
    seller: dict | None = None
    legacy_seller: bool = False


@dataclass
class Document:
    title: str
    number: str
    date: str
    info: list[tuple[str, str]] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)
    totals: list[tuple[str, str]] = field(default_factory=list)
    note: str = ""                   # stands in for the items table on documents that have no lines
    remarks: str = ""                # invoice notes, independent of the item table
    payment_details: list[tuple[str, str]] = field(default_factory=list)
    contact_in_header: bool = False
    quantity_only: bool = False
    grid: DocumentGrid | None = None
    intro: str = ""
    appendix: "Document | None" = None
    agreement: Agreement | None = None


def a4_identity(branding, *, show_policy=False):
    return replace(branding, paper="a4", show_policy=show_policy)


def receipt_identity(branding):
    return replace(branding, show_policy=False)


def _pt(shape: Shape, size: float) -> str:
    return f"{round(size * shape.scale, 1)}pt"


def _ltr(text: str) -> str:
    """Isolates a Latin or numeric value so an RTL paragraph cannot reorder its digits."""
    return f"<span dir='ltr'>{escape(text)}</span>"


_ARABIC = re.compile(r"[\u0600-\u06FF]")
_LATIN = re.compile(r"[0-9A-Za-z]")


# A date or a code reverses segment by segment inside an Arabic line: 2027-11-22 prints as 22-11-2027
_GROUPED = re.compile(r"[0-9A-Za-z]+(?:[-/:.,][0-9A-Za-z]+)+")


def _hold_order(text: str) -> str:
    """Pins a grouped value left to right with the embedding marks themselves: Qt ignores dir on a span."""
    return _GROUPED.sub(lambda m: f"\u202a{m.group(0)}\u202c", text)


def _keep_spaces(text: str) -> str:
    """Printing on Windows swallows a space where Arabic meets Latin; a non-breaking one survives."""
    out = []
    for i, ch in enumerate(text):
        if ch == " " and 0 < i < len(text) - 1:
            before, after = text[i - 1], text[i + 1]
            if ((_ARABIC.match(before) and _LATIN.match(after))
                    or (_LATIN.match(before) and _ARABIC.match(after))):
                out.append("\u00a0")
                continue
        out.append(ch)
    return "".join(out)


def _shell(inner: str) -> str:
    # Only the text between tags is touched, never an attribute
    inner = re.sub(r">([^<]+)<", lambda m: ">" + _hold_order(_keep_spaces(m.group(1))) + "<", inner)
    return f"<html><body dir='rtl' bgcolor='#FFFFFF' style='color:{INK}'>{inner}</body></html>"


def _gap(height_pt: float, anchor: str = "") -> str:
    """Vertical space as an empty row: Qt's print engine ignores a margin on a block."""
    mark = f"<a name='{anchor}'>&nbsp;</a>" if anchor else "&nbsp;"
    return (f"<table width='100%' cellspacing='0' cellpadding='0'>"
            f"<tr><td style='font-size:{height_pt}pt'>{mark}</td></tr></table>")


def _band(color: str, height_pt: float = 0.8) -> str:
    """A filled one-cell table: Qt's print engine ignores a CSS border on a block, but paints this."""
    return (f"<table width='100%' cellspacing='0' cellpadding='0' bgcolor='{color}'>"
            f"<tr><td style='font-size:{height_pt}pt'>&nbsp;</td></tr></table>")


def _icon(name: str, size: int) -> str:
    return f"<img src='{ICON_URL}{name}' width='{size}' height='{size}'>"


def _logo_cell(shop, size: int) -> str:
    if shop.logo_path:
        return f"<img src='{LOGO_URL}' width='{size}' height='{size}'>"
    return (f"<table width='{size}' cellspacing='0' cellpadding='0' bgcolor='{BLUE}'><tr>"
            f"<td align='center' style='color:#FFFFFF;font-weight:bold;font-size:{size * 3 // 5}pt'>"
            f"{escape(shop.initial)}</td></tr></table>")


def _header_contact(shop, shape: Shape, align: str) -> str:
    size = max(10, round(12 * shape.scale))
    phones = list(dict.fromkeys(phone for phone in (shop.phone, shop.phone2) if phone))
    rows = []
    if phones:
        rows.append(f"{_icon('phone', size)}&nbsp;" + " &nbsp; / &nbsp; ".join(
            _ltr(phone) for phone in phones))
    if shop.address:
        rows.append(f"{_icon('pin', size)}&nbsp;{escape(shop.address)}")
    return "".join(f"<div align='{align}' dir='rtl' style='color:{INK};"
                   f"font-size:{_pt(shape, 9)}'>{row}</div>" for row in rows)


def _document_title(doc, shape, *, align="left"):
    return (f"<div align='{align}' style='color:{BLUE};font-weight:bold;font-size:{_pt(shape, 12)}'>"
            f"{escape(doc.title)}</div>")


def _sheet_head(shop, doc: Document, shape: Shape) -> str:
    tax = ""
    if shop.tax_registered and (shop.commercial_register or shop.tax_id):
        parts = []
        if shop.commercial_register:
            parts.append(f"س.ت: {_ltr(shop.commercial_register)}")
        if shop.tax_id:
            parts.append(f"رقم التسجيل الضريبي: {_ltr(shop.tax_id)}")
        tax = (f"<div align='right' style='color:{MUTED};font-size:{_pt(shape, 8)}'>"
               f"{'&nbsp;&nbsp;&nbsp;'.join(parts)}</div>")
    logo = ""
    if shop.show_logo:
        logo = f"<td width='42' valign='middle' align='left'>{_logo_cell(shop, 38)}</td>"
    name = (f"<td valign='middle' align='right' dir='rtl' style='padding-right:10px'>"
            f"<div align='right' style='font-size:{_pt(shape, 14)};font-weight:bold;color:{INK}'>"
            f"{escape(shop.name)}</div>"
            f"<div align='right' style='color:{MUTED};font-size:{_pt(shape, 8.5)}'>{escape(shop.activity)}</div>"
            f"{tax}{_header_contact(shop, shape, 'right') if doc.contact_in_header else ''}</td>")
    title = _document_title(doc, shape)
    doc_block = (f"<td width='32%' valign='middle' align='left' dir='ltr'>"
                 f"{title}"
                 f"<div align='left' style='color:{INK};font-size:{_pt(shape, 9.5)}'>{escape(doc.number)}</div>"
                 f"<div align='left' style='color:{MUTED};font-size:{_pt(shape, 9)}'>{escape(doc.date)}</div></td>")
    # The wrapper runs LTR so the cells land where the design puts them whatever Qt does with RTL tables.
    return (f"<table width='100%' cellspacing='0' cellpadding='2' dir='ltr'>"
            f"<tr>{doc_block}{name}{logo}</tr></table>"
            + _band(BLUE, 1.4))


def _field_widths(entries, shape, *, emphasize_last=False, colon=False, bold_labels=False):
    measure = QTextDocument()
    measure.setDocumentMargin(0)
    widths = [0, 0]
    for i, (label, value) in enumerate(entries):
        last = emphasize_last and i == len(entries) - 1
        font = print_font(shape)
        font.setPointSizeF((11.5 if last else 9.5) * shape.scale)
        for column, text in enumerate((str(label) + (":" if colon else ""), str(value))):
            font.setBold(last or (bold_labels and column == 0))
            measure.setDefaultFont(font)
            measure.setPlainText(text)
            measure.setTextWidth(-1)
            widths[column] = max(widths[column], int(measure.idealWidth()) + 1)
    return tuple(width + 8 for width in widths)


def _compact_field_table(entries, shape, widths, *, emphasize_last=False, colon=False, bold_labels=False):
    if not entries:
        return ""
    label_width, value_width = widths
    total = label_width + value_width
    label_percent = max(1, min(99, (label_width * 100 + total - 1) // total))
    rows = []
    for i, (label, value) in enumerate(entries):
        last = emphasize_last and i == len(entries) - 1
        style = (f"color:{BLUE};font-weight:bold;font-size:{_pt(shape, 11.5)}" if last
                 else f"color:{INK};font-size:{_pt(shape, 9.5)}")
        suffix = ":&#8207;" if colon else ""
        label_style = style + (";font-weight:bold" if bold_labels else "")
        rows.append(f"<tr><td width='{100 - label_percent}%' align='right' valign='top' dir='rtl' "
                    f"style='{style}'>{escape(str(value))}</td>"
                    f"<td width='{label_percent}%' align='right' valign='top' dir='rtl' "
                    f"style='{label_style}'>{escape(str(label))}{suffix}</td></tr>")
    return (f"<table width='100%' cellspacing='0' cellpadding='2' dir='ltr'>"
            f"{''.join(rows)}</table>")


def _info_box(doc: Document, shape: Shape, *, compact_widths=None) -> str:
    if compact_widths is not None:
        return _compact_field_table(doc.info, shape, compact_widths, colon=True)
    if not doc.info and not doc.intro:
        return ""
    rows = (f"<tr><td colspan='4' align='right' dir='rtl' style='color:{INK};"
            f"font-size:{_pt(shape, 9)}'>{escape(doc.intro)}</td></tr>") if doc.intro else ""
    for i in range(0, len(doc.info), 2):
        pair = doc.info[i:i + 2]
        cells = ""
        for label, value in reversed(pair):      # emitted left to right, so the first pair lands on the right
            # Label and value sit in cells of their own, and a right-to-left mark after the colon
            # keeps that neutral character beside its label instead of at the far edge of the line
            cells += (f"<td width='32%' align='right' valign='top' dir='rtl' style='color:{INK};"
                      f"font-size:{_pt(shape, 9)}'>{escape(str(value))}</td>"
                      f"<td width='18%' align='left' valign='top' dir='rtl' style='color:{MUTED};"
                      f"font-size:{_pt(shape, 9)}'>{escape(str(label))}:&#8207;&nbsp;</td>")
        if len(pair) == 1:
            cells = "<td width='32%'></td><td width='18%'></td>" + cells
        rows += f"<tr>{cells}</tr>"
    return _gap(4) + (f"<table width='100%' cellspacing='0' cellpadding='4' bgcolor='{FILL}' "
                      f"dir='ltr'>{rows}</table>")


_COLS = (("الإجمالي", "12%"), ("السعر", "13%"), ("الكمية", "9%"), ("الصنف", "60%"), ("م", "6%"))
_VAT_COLS = (("الإجمالي", "14%"), ("الضريبة", "11%"), ("الخصم", "11%"),
             ("السعر", "13%"), ("الكمية", "8%"), ("الصنف", "38%"), ("م", "5%"))


def _has_vat_lines(doc: Document) -> bool:
    return any(line.tax_amount is not None for line in doc.lines)


def _sheet_table(head: str, body: str, shape: Shape) -> str:
    return _gap(5) + (f"<table width='100%' cellspacing='0' cellpadding='0' border='1' dir='ltr'"
                      f" style='border-color:{LINE};font-size:{_pt(shape, 9.5)}'>"
                      f"<thead><tr bgcolor='{FILL}'>{head}</tr></thead>{body}</table>")


def _grid_table(grid: DocumentGrid, shape: Shape) -> str:
    columns = tuple(zip(grid.headers, grid.widths, strict=True))
    head = "".join(f"<td width='{width}%' align='center' style='padding:4px;color:{MUTED};"
                   f"font-weight:bold'>{escape(label)}</td>" for label, width in reversed(columns))
    body = ""
    for values in grid.rows:
        cells = tuple(zip(grid.headers, values, strict=True))
        body += "<tr>" + "".join(
            f"<td dir='{'rtl' if i == 0 else 'ltr'}' align='{'right' if i == 0 else 'center'}'"
            f" style='padding:4px'>{escape(value)}</td>"
            for i, (_, value) in reversed(tuple(enumerate(cells)))) + "</tr>"
    return _sheet_table(head, body, shape)


def _money_cell(value: int | None, *, align="left", optional=False) -> str:
    """An amount never splits over two lines; only an absent or zero optional column prints a dash."""
    text = fmt(value) if value or (value == 0 and not optional) else "—"
    return f"<td align='{align}' dir='ltr' style='padding:4px;white-space:nowrap'>{text}</td>"


def _lines_table(doc: Document, shape: Shape) -> str:
    if doc.grid is not None:
        return _grid_table(doc.grid, shape)
    if not doc.lines:
        return ""
    vat = not doc.quantity_only and _has_vat_lines(doc)
    columns = (("الكمية", "16%"), ("الصنف", "78%"), ("م", "6%")) if doc.quantity_only else (_VAT_COLS if vat else _COLS)
    head = "".join(f"<td width='{w}' align='center' style='padding:4px;color:{MUTED};font-weight:bold'>{t}</td>"
                   for t, w in columns)
    body = ""
    for i, line in enumerate(doc.lines, 1):
        name = escape(line.name) + (f" <span style='color:{MUTED}'>&#183; {escape(line.detail)}</span>" if line.detail else "")
        adjustments = ""
        if vat:
            adjustments = _money_cell(line.tax_amount, optional=True) + _money_cell(line.discount, optional=True)
        amounts = "" if doc.quantity_only else (
            _money_cell(line.total) + adjustments + _money_cell(line.price, align="center"))
        body += (f"<tr>{amounts}"
                 f"<td align='center' dir='ltr' style='padding:4px;white-space:nowrap'>{escape(line.qty)}</td>"
                 f"<td dir='rtl' style='padding:4px'>{name}</td>"
                 f"<td align='center' dir='ltr' style='padding:4px;color:{MUTED}'>{i}</td></tr>")
    # Columns are emitted in visual left-to-right order inside an LTR table: Qt then puts
    # the serial on the right and the total on the left, as the design shows them.
    return _sheet_table(head, body, shape)


_TOTALS_START, _TOTALS_END = "morv_totals_start", "morv_totals_end"


def _totals_block(doc: Document, shape: Shape, *, compact_widths=None, break_before=False) -> str:
    if compact_widths is not None:
        return _compact_field_table(doc.totals, shape, compact_widths, emphasize_last=True)
    if not doc.totals and not doc.payment_details:
        return ""
    available = int(content_px(shape)[0])
    widths = [max(pair) for pair in zip(_field_widths(doc.totals, shape, emphasize_last=True),
                                        _field_widths(doc.payment_details, shape), strict=True)]
    box = min(sum(widths) + 8, available)
    rows = ""
    for i, (label, value) in enumerate(doc.totals):
        last = i == len(doc.totals) - 1
        style = (f"color:{BLUE};font-weight:bold;font-size:{_pt(shape, 11.5)}" if last
                 else f"color:{INK};font-size:{_pt(shape, 9.5)}")
        if last:
            rows += f"<tr><td colspan='2' style='padding:0'>{_band(LINE)}</td></tr>"
        rows += _total_row(label, value, widths, style, anchor=_TOTALS_END if last and not doc.payment_details else "")
    if doc.payment_details:
        rows += f"<tr><td colspan='2' style='padding:0'>{_band(LINE)}</td></tr>"
        for i, (label, value) in enumerate(doc.payment_details):
            rows += _total_row(label, value, widths, f"color:{MUTED};font-size:{_pt(shape, 9)}",
                               anchor=_TOTALS_END if i == len(doc.payment_details) - 1 else "")
    inner = f"<table width='100%' cellspacing='0' cellpadding='0' dir='ltr'>{rows}</table>"
    # Named anchors on the first gap and the last row let pagination measure the block.
    push = "<p style='page-break-before:always;margin:0'>&nbsp;</p>" if break_before else ""
    return push + _gap(5, _TOTALS_START) + (f"<table width='100%' cellspacing='0' cellpadding='0' dir='ltr'><tr>"
                                            f"<td width='{box}'>{inner}</td><td></td></tr></table>")


def _total_row(label, value, widths, style, anchor="") -> str:
    """Label and value sit in adjacent columns measured to their content, with no wide gap."""
    label_width, value_width = widths
    name = f"<a name='{anchor}'>{escape(label)}</a>" if anchor else escape(label)
    return (f"<tr><td width='{value_width}' align='right' dir='rtl' style='padding:2px 4px;{style};"
            f"white-space:nowrap'>{escape(value)}</td>"
            f"<td width='{label_width}' align='right' dir='rtl' style='padding:2px 4px;{style}'>"
            f"{name}</td></tr>")


def _sheet_tail(shop, doc: Document, shape: Shape) -> str:
    out = ""
    if doc.note:
        out += _gap(5) + (f"<div dir='rtl' style='color:{INK};font-size:{_pt(shape, 9.5)}'>"
                          f"{escape(doc.note)}</div>")
    if doc.remarks:
        out += _gap(5) + (f"<div dir='rtl' style='font-size:{_pt(shape, 9)}'>"
                          f"ملاحظات: {escape(doc.remarks).replace(chr(10), '<br>')}</div>")
    if shop.thanks:
        out += _gap(7) + (f"<div align='center' style='color:{BLUE};font-weight:bold;"
                          f"font-size:{_pt(shape, 10)}'>{escape(shop.thanks)}</div>")
    if shop.show_policy and shop.policy:
        out += _gap(6) + _band(DASH) + _gap(3) + (
            f"<div dir='rtl' style='color:{MUTED};font-size:{_pt(shape, 8)}'>"
            f"{escape(shop.policy).replace(chr(10), '<br>')}</div>")
    return out


def _contact_bar(shop, shape: Shape, *, contact_in_header=False) -> str:
    items = []
    if not contact_in_header:
        if shop.address:
            items.append(("pin", escape(shop.address)))
        for phone in (shop.phone, shop.phone2):
            if phone:
                items.append(("phone", _ltr(phone)))
    if shop.show_whatsapp and shop.whatsapp:
        items.append(("chat", _ltr(shop.whatsapp)))
    if shop.show_hours and shop.hours:
        items.append(("clock", escape(shop.hours)))
    if not items:
        return ""
    size = max(10, round(12 * shape.scale))
    cells = "&nbsp;&nbsp;&nbsp;&nbsp;".join(f"{_icon(name, size)}&nbsp;{text}" for name, text in items)
    return _band(INK, 1.2) + _gap(3) + (f"<div align='center' dir='rtl' style='color:{INK};"
                                        f"font-size:{_pt(shape, 8.5)}'>{cells}</div>")


def _text_px(shape: Shape, text: str, pt: float, bold: bool = False) -> float:
    plain = re.sub(r"<[^>]+>|&[#\w]+;", "", text)
    font = print_font(shape)
    font.setPointSizeF(pt * shape.scale)
    font.setBold(bold)
    return QFontMetricsF(font).horizontalAdvance(plain)


def _roll(shop, doc: Document, shape: Shape) -> str:
    def rule() -> str:
        return _band(DASH)

    available = content_px(shape)[0]

    def row(label: str, value: str, strong: bool = False) -> str:
        weight = "font-weight:bold;" if strong else ""
        size = _pt(shape, 12) if strong else _pt(shape, 9.5)
        if _text_px(shape, label, 12 if strong else 9.5, strong) + _text_px(shape, value, 12 if strong else 9.5,
                                                                            strong) + 12 > available:
            # A long pair would wrap inside its own cells and lose the pairing; the value takes its own line.
            return (f"<div dir='rtl' style='color:{MUTED};font-size:{size}'>{label}</div>"
                    f"<div dir='rtl' style='{weight}font-size:{size}'>{value}</div>")
        return (f"<table width='100%' cellspacing='0' cellpadding='0' dir='ltr'><tr>"
                f"<td align='left' dir='rtl' style='{weight}font-size:{size}'>{value}</td>"
                f"<td align='right' dir='rtl' style='{weight}font-size:{size}'>{label}</td></tr></table>")

    out = f"<div align='center' style='font-weight:bold;font-size:{_pt(shape, 13)};color:{INK}'>{escape(shop.name)}</div>"
    if shop.activity:
        out += f"<div align='center' style='color:{MUTED};font-size:{_pt(shape, 8.5)}'>{escape(shop.activity)}</div>"
    if doc.contact_in_header:
        out += _header_contact(shop, shape, "center")
    elif shop.phone:
        out += f"<div align='center' style='font-size:{_pt(shape, 9)}'>{_ltr(shop.phone)}</div>"
    if shop.tax_registered and shop.tax_id:
        out += (f"<div align='center' style='color:{MUTED};font-size:{_pt(shape, 8)}'>"
                f"رقم التسجيل الضريبي: {_ltr(shop.tax_id)}</div>")
    out += rule()
    out += f"<div align='center' style='font-weight:bold;font-size:{_pt(shape, 10.5)}'>{escape(doc.title)}</div>"
    out += f"<div align='center' dir='ltr' style='font-size:{_pt(shape, 9)}'>{escape(doc.number)}</div>"
    out += f"<div align='center' dir='ltr' style='color:{MUTED};font-size:{_pt(shape, 9)}'>{escape(doc.date)}</div>"
    if doc.intro:
        out += rule() + f"<div dir='rtl'>{escape(doc.intro)}</div>"
    if doc.info:
        out += rule()
        for label, value in doc.info:
            out += row(escape(str(label)), escape(str(value)))
    if doc.grid is not None:
        for values in doc.grid.rows:
            out += rule()
            for label, value in zip(doc.grid.headers, values, strict=True):
                out += row(escape(label), escape(value))
    if doc.lines:
        out += rule()
        for line in doc.lines:
            name = escape(line.name) + (f" &#183; {escape(line.detail)}" if line.detail else "")
            out += (f"<div dir='rtl' style='font-size:{_pt(shape, 9.5)}'>{name}</div>")
            if doc.quantity_only:
                out += row("الكمية", escape(line.qty))
            else:
                out += row(f"{escape(line.qty)} &#215; {fmt(line.price)}", fmt(line.total))
                if line.discount:
                    out += row("الخصم", fmt(line.discount))
                if line.tax_amount:
                    out += row("الضريبة", fmt(line.tax_amount))
    if doc.totals:
        out += rule()
        for i, (label, value) in enumerate(doc.totals):
            out += row(escape(label), escape(value), strong=i == len(doc.totals) - 1)
    if doc.payment_details:
        out += rule()
        for label, value in doc.payment_details:
            out += row(escape(label), escape(value))
    if doc.note:
        out += rule()
        out += f"<div dir='rtl' style='font-size:{_pt(shape, 9.5)}'>{escape(doc.note)}</div>"
    if doc.remarks:
        out += rule()
        out += f"<div dir='rtl'>ملاحظات: {escape(doc.remarks).replace(chr(10), '<br>')}</div>"
    if shop.thanks:
        out += rule()
        out += f"<div align='center' style='font-weight:bold;font-size:{_pt(shape, 9.5)}'>{escape(shop.thanks)}</div>"
    if shop.show_policy and shop.policy:
        out += _gap(3) + (f"<div align='center' dir='rtl' style='color:{MUTED};"
                          f"font-size:{_pt(shape, 8)}'>{escape(shop.policy).replace(chr(10), '<br>')}</div>")
    return out


def _agreement_section(title, shape):
    return (_gap(4) + f"<div dir='rtl' align='right' style='font-weight:bold;"
            f"font-size:{_pt(shape, 12)}'>{escape(title)}</div>")


def _agreement_card(title, entries, shape, widths):
    pairs = [(label, str(value) or "—") for label, value in entries]
    lines = _compact_field_table(pairs, shape, widths, colon=True, bold_labels=True)
    return (f"<div dir='rtl' align='right' style='font-weight:bold;font-size:{_pt(shape, 11.5)}'>"
            f"{escape(title)}</div>{lines}")


def _side_by_side_details(doc, shape):
    """Place measured common fields in the same two columns as the parties where they fit."""
    left_widths = _field_widths(doc.info, shape, colon=True)
    right_widths = _field_widths(doc.totals, shape, emphasize_last=True)
    available = int(content_px(shape)[0])
    left_min = (sum(left_widths) * 100 + available - 1) // available
    right_min = (sum(right_widths) * 100 + available - 1) // available
    if left_min + right_min > 98:
        return (_totals_block(doc, shape, compact_widths=right_widths)
                + _info_box(doc, shape, compact_widths=left_widths))
    left_percent = max(left_min, min(49, 98 - right_min))
    right_percent = 98 - left_percent
    left_space = available * left_percent // 100
    right_space = available * right_percent // 100
    label = max(left_widths[0], right_widths[0])
    if label + max(left_widths[1], right_widths[1]) <= min(left_space, right_space):
        left_widths = (label, left_space - label)
        right_widths = (label, right_space - label)
    else:
        left_widths = (left_widths[0], left_space - left_widths[0])
        right_widths = (right_widths[0], right_space - right_widths[0])
    left = _info_box(doc, shape, compact_widths=left_widths)
    right = _totals_block(doc, shape, compact_widths=right_widths)
    return (f"<table width='100%' cellspacing='0' cellpadding='0' dir='ltr'><tr>"
            f"<td width='{left_percent}%' valign='top'>{left}</td>"
            "<td width='2%'></td>"
            f"<td width='{right_percent}%' valign='top'>{right}</td></tr></table>")


def _agreement_body(shop, doc, shape, clause_size):
    agreement = doc.agreement
    seller = seller_fields(shop)
    half = int(content_px(shape)[0] * 0.49)
    label_width = min(half // 2, max(_field_widths(entries, shape, colon=True, bold_labels=True)[0]
                                    for entries in (agreement.buyer, seller)))
    party_widths = (label_width, half - label_width)
    left = _agreement_card("الطرف الثاني — المشتري", agreement.buyer, shape, party_widths)
    right = _agreement_card("الطرف الأول — البائع", seller, shape, party_widths)
    parties = (f"<table width='100%' cellspacing='0' cellpadding='0' dir='ltr'><tr>"
               f"<td width='49%' valign='top'>{left}</td><td width='2%'></td>"
               f"<td width='49%' valign='top'>{right}</td></tr></table>")
    body = _sheet_head(shop, doc, shape) + _gap(4) + parties
    if agreement.legacy_seller:
        body += "<p dir='rtl'>بيانات البائع من الإعدادات الحالية؛ لم تحفظ هويته وقت اعتماد هذا العقد السابق.</p>"
    if agreement.guarantor:
        body += _gap(6) + _agreement_card("الضامن", agreement.guarantor, shape,
                                         (label_width, int(content_px(shape)[0]) - label_width))
    body += _agreement_section("الثمن وطريقة السداد", shape)
    body += _side_by_side_details(doc, shape)
    body += _agreement_section(agreement.heading, shape)
    if agreement.clauses is None:
        body += "<p dir='rtl'>عقد سابق: لم تُحفظ شروط تعاقدية عند اعتماده.</p>"
    elif not agreement.clauses:
        body += "<p dir='rtl'>لا توجد شروط إضافية محفوظة.</p>"
    else:
        for i, clause in enumerate(agreement.clauses, 1):
            text = escape(clause).replace(chr(10), "<br>")
            body += (f"<p dir='rtl' align='right' style='font-size:{_pt(shape, clause_size)};"
                     f"margin-top:1px;margin-bottom:1px'>{i}. {text}</p>")
    labels = ["توقيع البائع", "توقيع المشتري"]
    if agreement.guarantor:
        labels.append("توقيع الضامن")
    cells = "".join(f"<td width='{100 // len(labels)}%' align='center' valign='top' dir='rtl'>"
                    f"<b>{escape(label)}</b>{_gap(32)}<div>________________</div></td>"
                    for label in reversed(labels))
    body += (_gap(8) + f"<table width='100%' cellspacing='0' cellpadding='5' dir='ltr'>"
             f"<tr>{cells}</tr></table>")
    return body


def _agreement_identity(shop, doc):
    if doc.agreement and doc.agreement.seller is not None:
        return replace(shop, **doc.agreement.seller)
    return shop


def _sheet_body(shop, doc, shape, *, clause_size=10.5, totals_break=False):
    shop = _agreement_identity(shop, doc)
    body = (_agreement_body(shop, doc, shape, clause_size) if doc.agreement else
            _sheet_head(shop, doc, shape) + _info_box(doc, shape) + _lines_table(doc, shape)
            + _totals_block(doc, shape, break_before=totals_break) + _sheet_tail(shop, doc, shape))
    if doc.appendix is not None:
        body += "<p style='page-break-before:always;margin:0'>&nbsp;</p>"
        body += _sheet_body(shop, doc.appendix, shape)
    return body


def body_html(shop, doc: Document, shape: Shape, *, clause_size=10.5, totals_break=False) -> str:
    if shape.roll:
        return _shell(_roll(shop, doc, shape)
                      + _contact_bar(shop, shape, contact_in_header=doc.contact_in_header))
    return _shell(_sheet_body(shop, doc, shape, clause_size=clause_size, totals_break=totals_break))


def footer_html(shop, shape: Shape, *, contact_in_header=False) -> str:
    """The contact bar, which a sheet pins to the foot of every page instead of letting it flow."""
    if shape.roll:
        return ""
    bar = _contact_bar(shop, shape, contact_in_header=contact_in_header)
    return _shell(bar) if bar else ""


def document_html(shop, doc: Document, shape: Shape, *, clause_size=10.5) -> str:
    if shape.roll:
        return body_html(shop, doc, shape)
    shop = _agreement_identity(shop, doc)
    inner = (_sheet_body(shop, doc, shape, clause_size=clause_size)
             + _contact_bar(shop, shape, contact_in_header=doc.contact_in_header))
    return _shell(inner)


def print_font(shape: Shape) -> QFont:
    """Paper must name its own Arabic family: unlike a window, it never inherits the application font."""
    font = QFont(theme.pick_font().family())
    font.setPointSizeF(10.5 * shape.scale)
    return font


def page_layout(shape: Shape, height_mm: float | None = None) -> QPageLayout:
    size = QPageSize(QSizeF(shape.width_mm, height_mm or shape.height_mm), QPageSize.Unit.Millimeter, shape.label,
                     QPageSize.SizeMatchPolicy.FuzzyMatch)
    margin = QMarginsF(shape.margin_mm, shape.margin_mm, shape.margin_mm, shape.margin_mm)
    return QPageLayout(size, QPageLayout.Orientation.Portrait, margin, QPageLayout.Unit.Millimeter)


def _load_images(text: QTextDocument, shop) -> None:
    """Qt draws an image on paper only from a resource it holds, never from a file path in the markup."""
    for name in FOOT_ICONS:
        image = icons.icon(name, MUTED, 48).pixmap(48, 48).toImage()
        text.addResource(QTextDocument.ResourceType.ImageResource, QUrl(f"{ICON_URL}{name}"), image)
    if shop.logo_path:
        text.addResource(QTextDocument.ResourceType.ImageResource, QUrl(LOGO_URL),
                         QImage(str(shop.logo_path)))


def _layout(html: str, shop, shape: Shape, width_px: float) -> QTextDocument:
    text = QTextDocument()
    _load_images(text, shop)
    text.setDefaultFont(print_font(shape))
    text.setDocumentMargin(0)
    text.setTextWidth(width_px)
    text.setHtml(html)
    return text


def render(shop, doc: Document, shape: Shape) -> QTextDocument:
    layout = page_layout(shape)
    size = layout.paintRectPixels(96).size().toSizeF()
    clause_size = 10.5
    if doc.agreement and not shape.roll:
        _, _, body_h = _page_documents(shop, doc, shape, size.width(), size.height())
        clause_size = _fit_clause_size(shop, doc, shape, size.width(), body_h)
    text = _layout(document_html(shop, doc, shape, clause_size=clause_size), shop, shape, size.width())
    text.setPageSize(size)
    return text


def content_px(shape: Shape) -> tuple[float, float]:
    rect = page_layout(shape).paintRectPixels(96)
    return rect.width(), rect.height()


def _page_number_document(shop, doc, shape, width_px, index, pages):
    # Use the same logical 96-DPI document layout as the rest of the sheet.
    # QPainter point-sized fonts on a high-resolution printer are device-DPI sized
    # before the existing painter scale and would scale a second time.
    text = escape(f"{doc.number}  |  صفحة {index + 1} من {pages}")
    html = _shell(f"<div dir='ltr' align='center' style='font-size:{_pt(shape, 8.5)};"
                  f"color:{MUTED}'>{text}</div>")
    return _layout(html, shop, shape, width_px)


def _continuation_head(shop, doc, shape, width_px):
    """Pages after the first carry a compact header: shop, document title, number and date."""
    shop = _agreement_identity(shop, doc)
    html = _shell(
        f"<table width='100%' cellspacing='0' cellpadding='2' dir='ltr'><tr>"
        f"<td align='left' valign='middle' dir='rtl' style='color:{BLUE};font-weight:bold;"
        f"font-size:{_pt(shape, 10)}'>{escape(doc.title)} "
        f"<span style='color:{INK}'>{escape(doc.number)}</span> "
        f"<span style='color:{MUTED};font-size:{_pt(shape, 8.5)}'>{escape(doc.date)}</span></td>"
        f"<td align='right' valign='middle' dir='rtl' style='font-weight:bold;color:{INK};"
        f"font-size:{_pt(shape, 10)}'>{escape(shop.name)}</td></tr></table>" + _band(BLUE, 1.0) + _gap(4))
    return _layout(html, shop, shape, width_px)


def _fit_clause_size(shop, doc, shape, width_px, body_h):
    """Select the largest allowed type size fitting the contract itself, not its appendix."""
    if not doc.agreement or not doc.agreement.clauses:
        return 10.5
    contract = replace(doc, appendix=None)
    for size in CLAUSE_FONT_SIZES[:-1]:
        body = _layout(body_html(shop, contract, shape, clause_size=size), shop, shape, width_px)
        body.setPageSize(QSizeF(width_px, body_h))
        if body.pageCount() == 1:
            return size
    return CLAUSE_FONT_SIZES[-1]


def _anchor_block(text: QTextDocument, name: str):
    block = text.begin()
    while block.isValid():
        fragments = block.begin()
        while not fragments.atEnd():
            if name in fragments.fragment().charFormat().anchorNames():
                return text.documentLayout().blockBoundingRect(block)
            fragments += 1
        block = block.next()
    return None


def _totals_split(text: QTextDocument, page_h: float) -> bool:
    """True when the totals block crosses a page edge although it would fit on one page."""
    top, bottom = _anchor_block(text, _TOTALS_START), _anchor_block(text, _TOTALS_END)
    if top is None or bottom is None or bottom.bottom() - top.top() > page_h:
        return False
    return int(top.top() // page_h) != int((bottom.bottom() - 0.5) // page_h)


def _page_documents(shop, doc, shape, width_px, height_px):
    """One pagination path for printer and preview."""
    shop = _agreement_identity(shop, doc)
    foot_html = footer_html(shop, shape, contact_in_header=doc.contact_in_header)
    foot = _layout(foot_html, shop, shape, width_px) if foot_html else None
    foot_h = (foot.size().height() + 8) if foot else 0
    body_h = max(60.0, height_px - foot_h)

    def page_body(height):
        size = _fit_clause_size(shop, doc, shape, width_px, height)
        result = _layout(body_html(shop, doc, shape, clause_size=size), shop, shape, width_px)
        result.setPageSize(QSizeF(width_px, height))
        if not shape.roll and _totals_split(result, height):
            result = _layout(body_html(shop, doc, shape, clause_size=size, totals_break=True), shop, shape, width_px)
            result.setPageSize(QSizeF(width_px, height))
        return result

    body = page_body(body_h)
    if not shape.roll and body.pageCount() > 1:
        numbering = _page_number_document(shop, doc, shape, width_px, 0, body.pageCount())
        head = _continuation_head(shop, doc, shape, width_px)
        # Every page reserves the continuation header, so pagination is the same whichever page draws it.
        body_h = max(60.0, body_h - numbering.size().height() - 4 - head.size().height())
        body = page_body(body_h)
    return body, foot, body_h


def paint(shop, doc: Document, shape: Shape, painter: QPainter, width_px: float, height_px: float,
          new_page=None, *, page_index=None) -> int:
    """Draw all pages for the printer or one indexed page for the preview."""
    body, foot, body_h = _page_documents(shop, doc, shape, width_px, height_px)
    pages = max(1, body.pageCount())
    indices = range(pages) if page_index is None else range(page_index, min(page_index + 1, pages))
    head = _continuation_head(shop, doc, shape, width_px) if pages > 1 and not shape.roll else None
    head_h = head.size().height() if head else 0
    for index in indices:
        if index and new_page and page_index is None:
            new_page()
        painter.save()
        top = head_h if index else 0
        painter.setClipRect(QRectF(0, top, width_px, body_h))
        painter.translate(0, top - index * body_h)
        body.drawContents(painter, QRectF(0, index * body_h, width_px, body_h))
        painter.restore()
        if head and index:
            painter.save()
            head.drawContents(painter)
            painter.restore()
        if foot:
            painter.save()
            painter.translate(0, height_px - foot.size().height())
            foot.drawContents(painter)
            painter.restore()
        if not shape.roll and pages > 1:
            painter.save()
            numbering = _page_number_document(shop, doc, shape, width_px, index, pages)
            painter.translate(0, head_h + body_h + 2)
            numbering.drawContents(painter)
            painter.restore()
    return pages


_ROLL_PAD_PX = 6     # the device rounds paper size to points; this keeps the last line on the page


def roll_height_px(shop, doc: Document, shape: Shape) -> int:
    """A roll has no page end: it is as long as its content, for preview, PDF and printer alike."""
    width, _ = content_px(shape)
    return math.ceil(_layout(body_html(shop, doc, shape), shop, shape, width).size().height()) + _ROLL_PAD_PX


def roll_height_mm(height_px: int, shape: Shape) -> float:
    return height_px * 25.4 / 96 + 2 * shape.margin_mm


def _preview_size(shop, doc, shape):
    real_w, real_h = content_px(shape)
    if shape.roll:
        real_h = float(roll_height_px(shop, doc, shape))
    return real_w, real_h


def preview_page_count(shop, doc: Document, shape: Shape) -> int:
    if shape.roll:
        return 1
    real_w, real_h = _preview_size(shop, doc, shape)
    body, _foot, _height = _page_documents(shop, doc, shape, real_w, real_h)
    return max(1, body.pageCount())


def preview_image(shop, doc: Document, shape: Shape, width_px: int = 0, *, page_index=0) -> QImage:
    """Draw the requested sheet exactly as it prints, or the continuous receipt."""
    real_w, real_h = _preview_size(shop, doc, shape)
    image = QImage(round(real_w), round(real_h), QImage.Format.Format_RGB32)
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    paint(shop, doc, shape, painter, real_w, real_h, page_index=page_index)
    painter.end()
    if width_px and width_px != round(real_w):
        return image.scaledToWidth(width_px, Qt.TransformationMode.SmoothTransformation)
    return image


def sample_document() -> Document:
    """One fake document, shared by the settings preview and the sample sheets."""
    return Document(
        title="فاتورة بيع", number="S-2026-000154", date="2026-11-22 18:40",
        info=[("العميل", "أحمد محمود رمضان"), ("الموبايل", "01000000021"),
              ("المركبة", "تويوتا كورولا · ق س ط 4826"), ("طريقة الدفع", "نقدي")],
        lines=[Line("إطار ميشلان Primacy 4", "205/55R16 · 91V", "2", 645000, 1290000),
               Line("إطار بريدجستون Ecopia EP150", "195/65R15 · 91H", "4", 520000, 2080000),
               Line("بطارية ACDelco 70 أمبير", "ضمان حتى 2027-11-22", "1", 380000, 380000)],
        totals=[("الإجمالي", fmt(3750000)), ("ض.ق.م 14%", fmt(525000)),
                ("الصافي", f"{fmt(4275000)} ج.م")], contact_in_header=True)


class PrintFailure(OSError):
    """The device refused or abandoned the job; nothing may be reported as printed."""


def _accepts(printer: QPrinter, layout: QPageLayout, *, height=True) -> bool:
    """True only when the printer took this layout and reports the same paper, not a substitute."""
    if not printer.setPageLayout(layout):
        return False
    wanted = layout.pageSize().size(QPageSize.Unit.Millimeter)
    got = printer.pageLayout().pageSize().size(QPageSize.Unit.Millimeter)
    return (abs(got.width() - wanted.width()) <= 1 and (not height or abs(got.height() - wanted.height()) <= 1)
            and printer.pageLayout().orientation() == QPageLayout.Orientation.Portrait)


def _set_paper(shop, doc: Document, printer: QPrinter, shape: Shape) -> None:
    if shape.roll:
        height_mm = roll_height_mm(roll_height_px(shop, doc, shape), shape)
        if _accepts(printer, page_layout(shape, height_mm)):
            return
        # A driver that refuses a custom length keeps its own page: the width must still be the roll's.
        if _accepts(printer, page_layout(shape), height=False):
            return
    elif _accepts(printer, page_layout(shape)):
        return
    raise PrintFailure(f"الطابعة لا تقبل مقاس الورق المحدد ({shape.label})؛ اختر مقاسًا تدعمه من الإعدادات ← المحل")


def to_printer(shop, doc: Document, printer: QPrinter, shape: Shape) -> None:
    _set_paper(shop, doc, printer, shape)
    rect = printer.pageLayout().paintRectPixels(printer.resolution())
    width_px, _ = content_px(shape)
    scale = rect.width() / width_px
    painter = QPainter(printer)
    if not painter.isActive():
        raise PrintFailure("تعذّر بدء مهمة الطباعة؛ تأكد من اتصال الطابعة أو من مسار الملف")

    def next_page():
        if not printer.newPage():
            raise PrintFailure("تعذّر إضافة صفحة إلى مهمة الطباعة")

    try:
        painter.scale(scale, scale)
        paint(shop, doc, shape, painter, width_px, rect.height() / scale, next_page)
    finally:
        ended = painter.end()
    if not ended or printer.printerState() in (QPrinter.PrinterState.Error, QPrinter.PrinterState.Aborted):
        raise PrintFailure("تعذّر إكمال مهمة الطباعة")


def write_pdf(shop, doc: Document, path: str, shape_key: str = "a4") -> None:
    shape = SHAPES[shape_key]
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(path)
    to_printer(shop, doc, printer, shape)
