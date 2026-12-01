"""Printable table of an RFQ revision for suppliers; it never names the other invited suppliers."""
from morv.infra import rfq
from morv.infra.reports import CODE, TEXT, Table


def request_table(con, by, request_id, revision_id=None) -> Table:
    request = rfq.get_request(con, by, request_id, revision_id=revision_id)
    rows = tuple(("line", (str(no), ln["item_snapshot"]["name"], str(ln["qty"]),
                           str(ln["minimum_year"] or ""), ln["notes"] or ""))
                 for no, ln in enumerate(request["lines"], start=1))
    subtitle = f"تاريخ الطلب {request['issued']} · صالح حتى {request['expires']}"
    if request["notes"]:
        subtitle += f" · {request['notes']}"
    return Table("rfq_request", f"طلب عرض أسعار {request['number']}", subtitle,
                 ("#", "الصنف", "الكمية المطلوبة", "أقل سنة تصنيع", "ملاحظات"),
                 (CODE, TEXT, CODE, CODE, TEXT), rows, 1)
