"""Compact Arabic report pages with fixed print metadata, shared by PDF and preview."""
import re
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from html import escape
from time import sleep

from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt, QThread, QUrl
from PySide6.QtGui import (QColor, QFont, QImage, QPageLayout, QPageSize, QPainter, QPdfWriter,
                           QTextDocument)

from morv.core.money import fmt
from morv.infra.reports import CODE, DATE, MONEY, Table
from morv.infra.shop import Shop
from morv.ui import theme
from morv.ui.tokens import LIGHT, REPORT_ROW_BACKGROUND

_DPI = 96
# Native Qt HTML parsing and pagination on a multi-thousand-row table held
# up GUI timers even in a QThread. Bound each document, not the report.
_LAYOUT_ROWS = 300
# Measured in the scheduling comparison on Windows and Linux (PR #454).
# A positive pause between native units gives the GUI thread a chance to run.
_RENDER_YIELD_SECONDS = 0.001
_LOGO = "morv:report-logo"
_NUMBER = re.compile(r"([+-]?\d[\d,.\-:/]*)")
_CELL = f"padding: 2px 5px; border: 1px solid {LIGHT['border']};"


def _ltr(text: str) -> str:
    # Qt rich text ignores the direction on inline spans for some grouped values.
    return f"<span dir='ltr'>\u202a{escape(text)}\u202c</span>"


def _rich(text: str) -> str:
    """Keep dates and numbers left-to-right inside Arabic text."""
    return "".join(_ltr(part) if i % 2 else escape(part) for i, part in enumerate(_NUMBER.split(text)))


def _shell(inner: str) -> str:
    return f"<html><body dir='rtl' style='font-size:9.5pt;color:{LIGHT['text']}'>{inner}</body></html>"


def identity_lines(shop: Shop) -> tuple[str, ...]:
    return tuple(part for part in (
        shop.name.strip(),
        f"هاتف: {shop.phone or shop.phone2}" if shop.phone or shop.phone2 else "",
        f"رقم التسجيل الضريبي: {shop.tax_id}" if shop.tax_registered and shop.tax_id else "",
    ) if part)


def _subtitle(table: Table) -> tuple[str, str]:
    parts = table.subtitle.split(" · ")
    index = next((i for i, part in enumerate(parts) if part.startswith(("من ", "حتى "))), None)
    period = parts.pop(index) if index is not None else ""
    return period, " · ".join(parts)


def _header_html(table: Table, shop: Shop, logo: bool) -> str:
    period, notes = _subtitle(table)
    lines = identity_lines(shop)
    identity = "".join(
        f"<div style='font-size:{'10.5' if i == 0 and shop.name.strip() else '8.5'}pt;"
        f"{'font-weight:bold;' if i == 0 and shop.name.strip() else ''}"
        f"color:{LIGHT['muted']}'>{_rich(line)}</div>"
        for i, line in enumerate(lines)
    )
    title = (f"<div style='font-size:16pt;font-weight:bold'>{_rich(table.title)}</div>"
             f"<div style='font-size:9.5pt;color:{LIGHT['muted']}'>{_rich(period)}</div>")
    if lines or logo:
        image = f"<td width='42' valign='middle'><img src='{_LOGO}'></td>" if logo else ""
        head = ("<table dir='ltr' width='100%' cellspacing='0' cellpadding='0'><tr>"
                f"<td dir='rtl' valign='top' align='left'>{title}</td>"
                f"<td width='37%' dir='rtl' valign='middle' align='right'>{identity}</td>"
                f"{image}</tr></table>")
    else:
        head = f"<div align='left'>{title}</div>"
    rule = f"<hr style='color:{LIGHT['primary']}'/>"
    detail = (f"<p align='right' style='font-size:8.5pt;color:{LIGHT['muted']};"
              f"margin-top:3px;margin-bottom:4px'>{_rich(notes)}</p>" if notes else "")
    return head + rule + detail


def table_html(table: Table, *, shop: Shop | None = None, logo: bool = False,
               include_header: bool = True) -> str:
    out = [_header_html(table, shop or Shop(), logo)] if include_header else []
    # QTextDocument places physical table columns left to right even under an RTL body.
    out.append("<table dir='ltr' width='100%' cellspacing='0'><thead><tr>" +
               "".join(f"<th dir='rtl' style='{_CELL}background:{LIGHT['border']}'>{_rich(h)}</th>"
                       for h in reversed(table.headers)) + "</tr></thead>")
    for kind, cells in table.rows:
        style = _CELL
        if kind in REPORT_ROW_BACKGROUND:
            style += f"font-weight:bold;background:{LIGHT[REPORT_ROW_BACKGROUND[kind]]};"
        if kind == "grand":
            style += f"color:{LIGHT['total_text']};"
        tds = []
        for value, col in zip(reversed(cells), reversed(table.kinds), strict=True):
            text = fmt(value) if col == MONEY and type(value) is int else ("" if value is None else str(value))
            if col in (MONEY, CODE, DATE):
                tds.append(f"<td dir='ltr' align='left' style='{style}'>{_ltr(text) if text else ''}</td>")
            else:
                tds.append(f"<td dir='rtl' align='right' style='{style}'>{_rich(text)}</td>")
        out.append("<tr>" + "".join(tds) + "</tr>")
    out.append("</table>")
    return _shell("".join(out))


def _footer_html(printed_at: str, operator: str, page: int, pages: int) -> str:
    user = f" · بواسطة: {operator}" if operator else ""
    right = _rich(f"تاريخ ووقت الطباعة: {printed_at}{user}")
    left = _rich(f"صفحة {page} من {pages}")
    return _shell("<table dir='ltr' width='100%' cellspacing='0' cellpadding='0'><tr>"
                  f"<td dir='rtl' align='left' width='25%' style='font-size:8pt;color:{LIGHT['muted']}'>{left}</td>"
                  f"<td dir='rtl' align='right' style='font-size:8pt;color:{LIGHT['muted']}'>{right}</td>"
                  "</tr></table>")


def _document(html: str, width: float, logo: QImage | None = None) -> QTextDocument:
    doc = QTextDocument()
    doc.setDefaultFont(QFont(theme.pick_font().family()))
    doc.setDocumentMargin(0)
    if logo is not None:
        doc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(_LOGO), logo)
    doc.setHtml(html)
    doc.setTextWidth(width)
    return doc


def _page_layout(table: Table) -> QPageLayout:
    orientation = QPageLayout.Orientation.Landscape if len(table.headers) > 4 else QPageLayout.Orientation.Portrait
    return QPageLayout(QPageSize(QPageSize.PageSizeId.A4), orientation,
                       QMarginsF(12, 12, 12, 12), QPageLayout.Unit.Millimeter)


def _report_parts(table):
    """Partition only the presentation; retain the complete ordered rows and totals.

    Prefer an existing group boundary (e.g. the next journal entry) near the
    limit, but never permit a single oversized group to defeat the bound.
    """
    if len(table.rows) <= _LAYOUT_ROWS:
        yield table
        return
    start = 0
    while start < len(table.rows):
        end = min(start + _LAYOUT_ROWS, len(table.rows))
        if end < len(table.rows):
            # A short tail search avoids splitting a normal journal entry.
            boundary = next((i for i in range(end, max(start, end - 24), -1)
                             if table.rows[i][0] == "head"), None)
            if boundary is not None:
                end = boundary
        yield replace(table, rows=table.rows[start:end])
        start = end


def _page_documents(table: Table, shop: Shop, printed_at: str, operator: str, width: float, height: float,
                    *, include_header=True):
    logo = None
    if include_header and shop.show_logo and shop.logo_path:
        image = QImage(str(shop.logo_path))
        if not image.isNull():
            logo = image.scaled(36, 36, Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
    body = _document(table_html(table, shop=shop, logo=logo is not None, include_header=include_header), width, logo)
    # Reserve the footer before paginating. Long user names may wrap rather than overlap the data.
    footer = _document(_footer_html(printed_at, operator, 999999, 999999), width)
    footer_height = footer.size().height()
    body_height = height - footer_height - 10
    body.setPageSize(QSizeF(width, body_height))
    return body, body_height, footer_height


def _yield_render_thread():
    # Never delay the synchronous GUI path. Do not process GUI events or
    # transfer Qt paint objects between threads.
    if not QThread.isMainThread():
        sleep(_RENDER_YIELD_SECONDS)


def _layout_parts(table, shop, printed_at, operator, width, height):
    for index, part in enumerate(_report_parts(table)):
        body, body_height, footer_height = _page_documents(
            part, shop, printed_at, operator, width, height, include_header=index == 0)
        count = max(1, body.pageCount())
        _yield_render_thread()
        yield body, body_height, footer_height, count


def _draw_page(painter, part, width, height, index, absolute, pages, printed_at, operator):
    body, body_height, footer_height, _count = part
    painter.save()
    painter.setClipRect(QRectF(0, 0, width, body_height))
    painter.translate(0, -index * body_height)
    body.drawContents(painter, QRectF(0, index * body_height, width, body_height))
    painter.restore()
    foot = _document(_footer_html(printed_at, operator, absolute + 1, pages), width)
    painter.save()
    painter.setPen(QColor(LIGHT["border_strong"]))
    painter.drawLine(0, round(height - footer_height - 5), round(width), round(height - footer_height - 5))
    painter.translate(0, height - footer_height)
    foot.drawContents(painter)
    painter.restore()
    _yield_render_thread()


def _part_image(part, width, height, index, absolute, pages, printed_at, operator):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    try:
        _draw_page(painter, part, width, height, index, absolute, pages, printed_at, operator)
    finally:
        painter.end()
    return image


def _preview_presentation(table, shop, printed_at, operator, width, height, layouts):
    """Keep only value data and the first image; no QTextDocument crosses a thread.

    Reuse the existing layout to draw the first page. Later navigation lays
    out only the selected bounded part, not the entire report.
    """
    parts = tuple(_report_parts(table))
    counts = tuple(part[3] for part in layouts)
    pages = sum(counts)
    first = _part_image(layouts[0], width, height, 0, 0, pages, printed_at, operator)

    def render(index):
        if not 0 <= index < pages:
            raise ValueError("صفحة التقرير غير موجودة")
        if index == 0:
            return QImage(first)
        offset = 0
        for part, count in zip(parts, counts, strict=True):
            if index < offset + count:
                body, body_height, footer_height = _page_documents(
                    part, shop, printed_at, operator, width, height, include_header=offset == 0)
                actual = max(1, body.pageCount())
                if actual != count:
                    raise OSError("تغير تخطيط التقرير؛ أعد فتح المعاينة")
                return _part_image((body, body_height, footer_height, actual),
                                   width, height, index - offset, index, pages, printed_at, operator)
            offset += count
        raise ValueError("صفحة التقرير غير موجودة")

    return pages, render


def preview_spec(table, *, shop, printed_at, operator=""):
    rect = _page_layout(table).paintRectPixels(_DPI)
    width, height = rect.width(), rect.height()
    layouts = list(_layout_parts(table, shop, printed_at, operator, width, height))
    return _preview_presentation(table, shop, printed_at, operator, width, height, layouts)


def _paint_pages(table: Table, shop: Shop, printed_at: str, operator: str, painter: QPainter,
                 width: float, height: float, new_page=None, *, page_index=None, layouts=None,
                 on_preview=None) -> int:
    parts = layouts if layouts is not None else list(_layout_parts(table, shop, printed_at, operator, width, height))
    pages = sum(part[3] for part in parts)
    if on_preview is not None:
        on_preview(_preview_presentation(table, shop, printed_at, operator, width, height, parts))
    offset = 0
    for part in parts:
        count = part[3]
        if page_index is None:
            indices = range(count)
        elif offset <= page_index < offset + count:
            indices = (page_index - offset,)
        else:
            indices = ()
        for index in indices:
            absolute = offset + index
            if absolute and page_index is None and new_page is not None and not new_page():
                raise OSError("Could not create the next PDF page")
            _draw_page(painter, part, width, height, index, absolute, pages, printed_at, operator)
        offset += count
    return pages


def preview_page_count(table: Table, *, shop: Shop, printed_at: str, operator: str = "") -> int:
    rect = _page_layout(table).paintRectPixels(_DPI)
    return sum(count for _, _, _, count in _layout_parts(
        table, shop, printed_at, operator, rect.width(), rect.height()))


def preview_image(table: Table, *, shop: Shop, printed_at: str, operator: str = "", page_index=0) -> QImage:
    rect = _page_layout(table).paintRectPixels(_DPI)
    image = QImage(rect.size(), QImage.Format.Format_RGB32)
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    try:
        _paint_pages(table, shop, printed_at, operator, painter, rect.width(), rect.height(), page_index=page_index)
    finally:
        painter.end()
    return image


def paint_device(table, device, *, shop, printed_at, operator="", on_preview=None):
    layout = _page_layout(table)
    device.setResolution(_DPI)
    if not device.setPageLayout(layout):
        raise OSError("الطابعة لا تدعم تخطيط صفحات المستند")
    rect = device.pageLayout().paintRectPixels(device.resolution())
    if rect.size() != layout.paintRectPixels(_DPI).size():
        raise OSError("تغير حجم الصفحة؛ اختر طابعة تدعم تخطيط المستند")
    # A failed layout must not start an empty print job.
    layouts = list(_layout_parts(table, shop, printed_at, operator, rect.width(), rect.height()))
    painter = QPainter(device)
    if not painter.isActive():
        raise OSError("تعذر فتح جهاز الطباعة")
    try:
        pages = _paint_pages(table, shop, printed_at, operator, painter,
                             rect.width(), rect.height(), device.newPage,
                             layouts=layouts, on_preview=on_preview)
    finally:
        ended = painter.end()
    if not ended:
        raise OSError("تعذر إكمال الطباعة")
    return pages


def export_pdf(table: Table, path: str, *, shop: Shop | None = None, operator: str = "",
               printed_at=None, on_preview=None) -> None:
    writer = QPdfWriter(path)
    paint_device(table, writer, shop=shop or Shop(), operator=operator,
                 printed_at=printed_at or datetime.now().strftime("%Y-%m-%d %H:%M"),
                 on_preview=on_preview)


def export_xlsx(table: Table, path: str, *, shop: Shop | None = None, operator: str = "") -> None:
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.page import PageMargins
    from openpyxl.worksheet.properties import PageSetupProperties

    shop = shop or Shop()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "التقرير"
    sheet.sheet_view.rightToLeft = True
    sheet.sheet_view.showGridLines = False
    count = len(table.headers)
    widths = []
    for i, (header, field) in enumerate(zip(table.headers, table.kinds, strict=True)):
        texts = (fmt(cells[i]) if field == MONEY and type(cells[i]) is int
                 else str(cells[i] if cells[i] is not None else "") for _, cells in table.rows)
        longest = max((len(t) for t in texts), default=0)
        minimum = 42 if i == table.stretch and field not in (CODE, DATE, MONEY) else 14
        widths.append(min(68 if i == table.stretch else 36, max(minimum, len(header) + 4, longest + 4)))
    widths[-1] = max(widths[-1], 30)
    for col, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(col)].width = width

    def put(row, col, value, *, size=10, bold=False, color="text", align="right", numeric=False, fill=None):
        cell = sheet.cell(row, col, value)
        if isinstance(value, str):
            # Never interpret user-controlled content as an executable spreadsheet formula.
            cell.data_type = "s"
        cell.font = Font(name="Arial", size=size, bold=bold, color=LIGHT[color][1:])
        cell.alignment = Alignment(horizontal=align, vertical="center", wrap_text=True,
                                   readingOrder=1 if numeric else 2)
        if fill:
            cell.fill = PatternFill("solid", fgColor=LIGHT[fill][1:])
        return cell

    def text_height(value, width):
        usable = max(1, width - 4)
        lines = sum(max(1, (len(part) + usable - 1) // usable) for part in str(value).split("\n"))
        return min(409, max(17, lines * 15))

    def band(row, start, end, value, **style):
        if start < end:
            sheet.merge_cells(start_row=row, start_column=start, end_row=row, end_column=end)
        put(row, start, value, **style)
        sheet.row_dimensions[row].height = max(sheet.row_dimensions[row].height or 0,
                                                text_height(value, sum(widths[start - 1:end])))

    period, notes = _subtitle(table)
    # Column A is the physical right edge in an RTL sheet. Keep the data columns unchanged.
    identity_end = 1
    while identity_end < count - 1 and sum(widths[:identity_end]) < 30:
        identity_end += 1
    title_start = min(count, identity_end + 1)
    band(1, title_start, count, table.title, size=16, bold=True, align="left")
    sheet.row_dimensions[1].height = max(29, sheet.row_dimensions[1].height)
    band(2, title_start, count, period, size=10, color="muted", align="left")
    identity_row = 1
    if shop.show_logo and shop.logo_path:
        try:
            logo = Image(str(shop.logo_path))
        except OSError:
            logo = None
        if logo is not None:
            scale = max(logo.width, logo.height, 1)
            logo.width = max(1, logo.width * 36 // scale)
            logo.height = max(1, logo.height * 36 // scale)
            sheet.add_image(logo, "A1")
            identity_row += 1
    for i, line in enumerate(identity_lines(shop)):
        band(identity_row, 1, identity_end, line, size=10 if i == 0 and shop.name else 9,
             bold=i == 0 and bool(shop.name), color="muted", align="right")
        identity_row += 1
    note_row = max(3, identity_row)
    band(note_row, 1, count, notes, size=9, color="muted")
    header_row = note_row + 1
    border = Border(bottom=Side(style="thin", color=LIGHT["border"][1:]))
    for col, header in enumerate(table.headers, start=1):
        cell = put(header_row, col, header, bold=True, fill="border", align="center")
        cell.border = border
    sheet.row_dimensions[header_row].height = 30
    for row, (kind, values) in enumerate(table.rows, start=header_row + 1):
        height = 17
        for col, (value, field) in enumerate(zip(values, table.kinds, strict=True), start=1):
            money = field == MONEY and type(value) is int
            numeric = money or type(value) is int
            if money:
                if abs(value) >= 10**15:
                    raise ValueError("المبلغ أكبر من دقة Excel الرقمية المضمونة")
                display = Decimal(value).scaleb(-2)
            else:
                display = value if numeric else "" if value is None else str(value)
            cell = put(row, col, display, bold=kind in REPORT_ROW_BACKGROUND,
                       color="total_text" if kind == "grand" else "text",
                       align="left" if numeric or field in (CODE, DATE) else "right",
                       numeric=numeric or field in (CODE, DATE), fill=REPORT_ROW_BACKGROUND.get(kind))
            if money:
                cell.number_format = "#,##0.00;-#,##0.00;0.00"
            cell.border = border
            if isinstance(display, str):
                height = max(height, text_height(display, widths[col - 1]))
        sheet.row_dimensions[row].height = height

    sheet.freeze_panes = f"A{header_row + 1}"
    sheet.print_title_rows = f"1:{header_row}"
    sheet.print_area = f"A1:{get_column_letter(count)}{header_row + len(table.rows)}"
    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.orientation = "landscape" if count > 4 else "portrait"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.page_margins = PageMargins(left=0.47, right=0.47, top=0.47, bottom=0.55, header=0.2, footer=0.25)
    printed_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    user = " ".join(operator.split()).replace("&", "&&")
    sheet.oddFooter.right.text = f"تاريخ ووقت الطباعة: {printed_at}" + (f" · بواسطة: {user}" if user else "")
    sheet.oddFooter.left.text = "صفحة &P من &N"
    sheet.oddFooter.right.size = sheet.oddFooter.left.size = 8
    workbook.save(path)
