"""Build a local A4 invoice preview through the existing central print renderer."""
from contextlib import contextmanager

from morv.infra.whatsapp_attachments import temporary_pdf
from morv.infra.whatsapp_documents import prepare_sale_preview
from morv.ui import print_doc, printing


@contextmanager
def sale_attachment(con, by, sale_id: int, customer_id: int, selected_phone: str):
    preview = prepare_sale_preview(con, by, sale_id, customer_id, selected_phone)
    doc = printing.sale_document(preview.sale, preview.shop)
    with temporary_pdf(doc.number, lambda path: print_doc.write_pdf(preview.shop, doc, path, "a4")) as path:
        yield preview, doc, path
