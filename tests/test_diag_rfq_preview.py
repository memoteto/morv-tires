"""Diagnostic: measure the RFQ preview pane at the 1093x614 audit size (not for merge)."""
import unittest

from tests import test_rfq as fixtures
from tests.qt_app import get_app, own_widget, require_qt, wait_until


@require_qt()
class PreviewMeasure(unittest.TestCase):
    def test_measure(self):
        from morv.core.rfq import QuoteLine
        from morv.infra import rfq
        from morv.ui.rfq_page import RfqPage
        from morv.ui.session import Session
        fixture = fixtures.RfqTest('test_request_revisions_snapshots_stale_editor_and_replay')
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        app = get_app()
        from morv.ui import theme
        theme.apply(app, dark=False)
        session = Session(fixture.con, fixture.admin)
        saved = fixture.request()
        ids = [x['id'] for x in rfq.get_request(fixture.con, fixture.admin, saved.request_id)['lines']]
        fixture.quote(saved, supplier=fixture.suppliers[0], lines=(
            QuoteLine(ids[0], 'a', 10, 10000, dot='2324', conformity='match'),
            QuoteLine(ids[1], 'b', 5, 20000, dot='2324', conformity='match')))
        fixture.quote(saved, supplier=fixture.suppliers[1], lines=(
            QuoteLine(ids[0], 'a', 10, 9000, dot='2324', conformity='match'),))
        out = []
        for width, height in ((1053, 554), (1306, 708), (1860, 1020)):
            page = own_widget(self, RfqPage(session))
            page.resize(width, height)
            page.show()
            app.processEvents()
            page.show_preview_id(saved.request_id)
            wait_until(lambda p=page: p.preview.isVisible())
            for _ in range(5):
                app.processEvents()
            scroll = page.preview_scroll
            buttons = [b for b in page.preview_footer.findChildren(type(page.preview_close))]
            out.append(dict(
                size=(width, height), page_h=page.height(), preview_h=page.preview.height(),
                preview_w=page.preview.width(), header_h=page.preview_title.parentWidget().height(),
                scroll_h=scroll.height(), viewport_h=scroll.viewport().height(),
                body_hint_h=page.preview_body.sizeHint().height(), body_h=page.preview_body.height(),
                vbar_max=scroll.verticalScrollBar().maximum(), footer_h=page.preview_footer.height(),
                footer_hint_h=page.preview_footer.sizeHint().height(),
                button_h=sorted({b.height() for b in buttons}), n_buttons=len(buttons),
                margins=(page.preview.layout().contentsMargins().top(), page.preview.layout().contentsMargins().bottom()),
                combo_h=page.quote_choice.height(), combo_visible=page.quote_choice.visibleRegion().boundingRect().height()))
        self.fail("DIAG " + repr(out))
