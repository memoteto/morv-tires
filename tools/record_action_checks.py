"""Inspect real record buttons and menu actions for UI regression and visual audits."""

def inspect_document_popup(invoke, inspect):
    """Observe the real modal menu, without replacing a Shiboken native exec method.

    The timer runs inside the menu's own event loop. Always close the menu,
    and propagate callback failures after exec returns instead of losing them
    in Qt signal delivery.
    """
    from unittest.mock import patch

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMenu
    from morv.ui import printing

    visits, errors = [], []

    def create(parent):
        menu = QMenu(parent)

        def visit():
            try:
                if not menu.isVisible():
                    raise AssertionError("document popup was not rendered")
                visits.append(menu)
                inspect(menu)
            except Exception as error:
                errors.append(error)
            finally:
                menu.close()

        timer = QTimer(menu)
        timer.setSingleShot(True)
        timer.timeout.connect(visit)
        timer.start(0)
        return menu

    with patch.object(printing, "QMenu", side_effect=create):
        invoke()
    if errors:
        raise errors[0]
    if len(visits) != 1:
        raise AssertionError(f"expected one rendered document popup, got {len(visits)}")


def record_buttons(page):
    return [button for _, group in page._action_groups for button in group]


def record_actions(page):
    actions = {}
    for button in record_buttons(page):
        entries = button.menu().actions() if button.menu() else (button,)
        for entry in entries:
            if entry.text() in actions:
                raise AssertionError(f"duplicate record action: {entry.text()}")
            actions[entry.text()] = entry
    return actions


def invoke_record_action(action):
    from PySide6.QtGui import QAction

    if not action.isEnabled():
        raise AssertionError(f"disabled record action: {action.text()}")
    if isinstance(action, QAction):
        action.trigger()
    else:
        action.click()


def action_host(page, action):
    for button in record_buttons(page):
        if button is action or (button.menu() and action in button.menu().actions()):
            return button
    raise AssertionError(f"record action has no visible host: {action.text()}")


def check_compact_footer(page):
    from PySide6.QtCore import QPoint, QRect
    from morv.ui.tokens import LAYOUT

    buttons = record_buttons(page)
    if not 0 < len(buttons) <= 2:
        raise AssertionError(f"unexpected record action count: {len(buttons)}")
    if len(buttons) == 2 and buttons[0].objectName() != "primary":
        raise AssertionError("record action order or primary style is wrong")
    if len(buttons) == 2:
        second = buttons[1]
        if second.menu() and (second.text() != "المزيد" or len(second.menu().actions()) < 2):
            raise AssertionError("a single secondary action must be directly accessible")
    footer = page.preview_footer
    for button in buttons:
        if not button.isVisibleTo(page) or (button is buttons[0] and not button.isEnabled()):
            raise AssertionError(f"record button is unavailable: {button.text()}")
        if not footer.rect().contains(QRect(button.mapTo(footer, QPoint()), button.size())):
            raise AssertionError(f"record button clipped: {button.text()} "
                                 f"footer={footer.rect().getRect()} "
                                 f"button={QRect(button.mapTo(footer, QPoint()), button.size()).getRect()}")
        if button.menu() and not button.menu().actions():
            raise AssertionError("empty record menu")
    if len(buttons) == 2:
        first, second = buttons
        available = max(0, page.preview.width() - 2 * LAYOUT["preview_padding"])
        needed = first.sizeHint().width() + second.sizeHint().width() + first.parentWidget().layout().spacing()
        if available >= needed and (first.y() != second.y() or first.height() != second.height()
                                    or first.x() <= second.x()):
            raise AssertionError(f"record actions are not aligned in RTL: {available=} {needed=}")
    return buttons
