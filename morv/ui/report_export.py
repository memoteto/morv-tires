"""Compact Arabic report pages with fixed print metadata, shared by PDF and preview."""
import re
from datetime import datetime
from html import escape

from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt, QUrl
from PySide6.QtGui import QColor, QFont, QImage, QPageLayout, QPageSize, QPainter, QPdfWriter, QTextDocument

from morv.core.money import fmt
from morv.infra.reports import CODE, DATE, MONEY, Table
from morv.infra.shop import Shop
from morv.ui import theme
from morv.ui.tokens import LIGHT, REPORT_ROW_BACKGROUND

_DPI = 96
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
        f"التسجيل الضريبي: {shop.tax_id}" if shop.tax_registered and shop.tax_id else "",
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
                f"{image}<td width='37%' dir='rtl' valign='middle' align='left'>{identity}</td>"
                f"<td dir='rtl' valign='top' align='right'>{title}</td></tr></table>")
    else:
        head = f"<div align='right'>{title}</div>"
    rule = f"<hr style='color:{LIGHT['primary']}'/>"
    detail = (f"<p align='right' style='font-size:8.5pt;color:{LIGHT['muted']};"
              f"margin-top:3px;margin-bottom:4px'>{_rich(notes)}</p>" if notes else "")
    return head + rule + detail


def table_html(table: Table, *, shop: Shop | None = None, logo: bool = False) -> str:
    out = [_header_html(table, shop or Shop(), logo)]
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


def _page_documents(table: Table, shop: Shop, printed_at: str, operator: str, width: float, height: float):
    logo = None
    if shop.show_logo and shop.logo_path:
        image = QImage(str(shop.logo_path))
        if not image.isNull():
            logo = image.scaled(36, 36, Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
    body = _document(table_html(table, shop=shop, logo=logo is not None), width, logo)
    # Reserve the footer before paginating. Long user names may wrap rather than overlap the data.
    footer = _document(_footer_html(printed_at, operator, 999999, 999999), width)
    footer_height = footer.size().height()
    body_height = height - footer_height - 10
    body.setPageSize(QSizeF(width, body_height))
    return body, body_height, footer_height


def _paint_pages(table: Table, shop: Shop, printed_at: str, operator: str, painter: QPainter,
                 width: float, height: float, new_page=None, *, page_index=None) -> int:
    body, body_height, footer_height = _page_documents(table, shop, printed_at, operator, width, height)
    pages = max(1, body.pageCount())
    indices = range(pages) if page_index is None else range(page_index, min(page_index + 1, pages))
    for index in indices:
        if index and page_index is None and new_page is not None and not new_page():
            raise OSError("Could not create the next PDF page")
        painter.save()
        painter.setClipRect(QRectF(0, 0, width, body_height))
        painter.translate(0, -index * body_height)
        body.drawContents(painter, QRectF(0, index * body_height, width, body_height))
        painter.restore()
        foot = _document(_footer_html(printed_at, operator, index + 1, pages), width)
        painter.save()
        painter.setPen(QColor(LIGHT["border_strong"]))
        painter.drawLine(0, round(height - footer_height - 5), round(width), round(height - footer_height - 5))
        painter.translate(0, height - footer_height)
        foot.drawContents(painter)
        painter.restore()
    return pages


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


def export_pdf(table: Table, path: str, *, shop: Shop | None = None, operator: str = "") -> None:
    writer = QPdfWriter(path)
    writer.setResolution(_DPI)
    writer.setPageLayout(_page_layout(table))
    rect = writer.pageLayout().paintRectPixels(writer.resolution())
    painter = QPainter(writer)
    if not painter.isActive():
        raise OSError("Could not open PDF output")
    try:
        _paint_pages(table, shop or Shop(), datetime.now().strftime("%Y-%m-%d %H:%M"), operator,
                     painter, rect.width(), rect.height(), writer.newPage)
    finally:
        painter.end()
