"""Pure decision tests for the supplier-offer comparison that need no Qt or database."""
from types import SimpleNamespace

from morv.core.rfq_decide import decide


def _empty():
    return SimpleNamespace(needs=[], offers=[], today=None)


def test_no_wanted_quantities_gives_entry_note():
    ranking, plan, note, method, cells, eligible, found = decide(
        _empty(), operation='manual', picks={}, wanted=False, selection=(), advisory=False,
        price=None, cancelled=lambda: False)
    assert plan is None and found is None and method == 'manual'
    assert ranking == {} and cells == {} and eligible == {}
    assert note.startswith('أدخل الكميات')


def test_empty_needs_keeps_note_blank_when_wanted():
    result = decide(_empty(), operation='suggestion', picks={}, wanted=True, selection=(), advisory=True,
                    price=None, cancelled=lambda: False)
    assert result[1] is None and result[2] == ''
