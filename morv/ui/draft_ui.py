"""Suspend, resume, autosave and the drafts list for unposted sales and purchase invoices."""
import json
import uuid
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLabel, QPushButton

from morv.core.text import ltr
from morv.infra import drafts, purchase_view, sale_view
from morv.infra.drafts import DraftConflict, DraftError
from morv.infra.logs import log
from morv.ui import placement
from morv.ui.document_table import HistoryDialog, HistoryRecord
from morv.ui.modal import Modal, ask
from morv.ui.notifications import notify
from morv.ui.widgets import icon_button, muted, primary_button

AUTOSAVE_MS = 25_000
SCHEMA = 1
POSTED_NUMBER = {"sale": sale_view.number_for_request_key, "purchase": purchase_view.number_for_request_key}
UNREADABLE = "المسودة تالفة أو من إصدار غير مدعوم؛ لم تُفتح ولم يتغيّر شيء في الشاشة."


class DraftPayloadError(ValueError):
    """The stored draft cannot be restored; the message is fit to show."""


@dataclass
class DraftHooks:
    """What a page supplies; `clear` resets to a new empty invoice and returns the flow that now owns it."""
    capture: Callable[[], dict]
    restore: Callable[[dict], list]
    validate: Callable[[dict], object]
    has_content: Callable[[], bool]
    clear: Callable[[str], "DraftFlow"]
    title: Callable[[], str]
    busy: Callable[[], bool]
    say: Callable[[str, str], None]


def need(ok: bool) -> None:
    if not ok:
        raise DraftPayloadError(UNREADABLE)


def as_text(value, limit: int = 300) -> str:
    need(isinstance(value, str) and len(value) <= limit)
    return value


def as_whole(value, low: int, high: int) -> int:
    need(type(value) is int and low <= value <= high)
    return value


def as_flag(value) -> bool:
    need(type(value) is bool)
    return value


def as_list(value, limit: int) -> list:
    need(isinstance(value, list) and len(value) <= limit)
    return value


def as_map(value) -> dict:
    need(isinstance(value, dict))
    return value


def optional(convert, value, *args):
    return None if value is None else convert(value, *args)


def checked_payload(payload, kind: str) -> dict:
    need(isinstance(payload, dict) and payload.get("schema") == SCHEMA and payload.get("kind") == kind)
    need(isinstance(payload.get("request_key"), str) and 8 <= len(payload["request_key"]) <= 64)
    return payload


def flag_row(row: dict, text: str) -> None:
    """Mark an invoice line that the resume review found a problem with."""
    label = row["name_lbl"]
    if not label.text().startswith("⚠ "):
        label.setText("⚠ " + label.text())
    previous = row["widget"].toolTip()
    row["widget"].setToolTip(f"{previous}\n{text}" if previous else text)


def dump(state: dict) -> str:
    return json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class ReviewDialog(Modal):
    """Everything that differs from the moment the invoice was suspended; nothing is posted by it."""

    def __init__(self, changes: list[str], parent=None):
        super().__init__("مراجعة المسودة قبل الاعتماد", parent)
        self.body.addWidget(muted("تغيّرت البيانات التالية منذ تعليق الفاتورة. بياناتك محفوظة كما أدخلتها، "
                                  "والاعتماد يعيد كل الفحوص المعتادة."))
        for text in changes:
            label = QLabel("• " + text)
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            self.body.addWidget(label)
        self.add_close_footer(text="حسنًا، سأراجع الفاتورة")


def show_review(parent, changes: list[str]) -> None:
    dialog = ReviewDialog(changes, parent)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()


class ConflictDialog(Modal):
    """The same draft was saved elsewhere; reload it, or keep this copy as a separate new draft."""

    RELOAD, KEEP = "reload", "keep"

    def __init__(self, parent=None):
        super().__init__("تغيّرت المسودة من نافذة أخرى", parent, size="small")
        self.choice = None
        label = QLabel("حُفظت نسخة أحدث من هذه المسودة من نافذة أخرى. لن نستبدلها بنسختك دون إذنك.")
        label.setWordWrap(True)
        self.body.addWidget(label)
        self.add_footer("إعادة تحميل النسخة الأحدث", lambda: self._pick(self.RELOAD), "رجوع")
        keep = QPushButton("حفظ نسختي كمسودة جديدة")
        keep.clicked.connect(lambda: self._pick(self.KEEP))
        self.add_footer_widget(keep)

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.accept()


def ask_conflict(parent) -> str | None:
    dialog = ConflictDialog(parent)
    try:
        dialog.exec()
        return dialog.choice
    finally:
        dialog.deleteLater()


class DraftListDialog(HistoryDialog):
    """The owner's own drafts, newest first, with resume and a confirmed delete."""

    def __init__(self, flow: "DraftFlow", parent=None):
        super().__init__("المسودات المعلّقة", parent, headings=("الفاتورة", "آخر حفظ"), reverse_text="حذف المسودة")
        self.flow = flow
        self.resume_id = None
        self._infos = {}
        self.resume_btn = primary_button("استئناف المسودة", "play")
        self.resume_btn.setEnabled(False)
        self.resume_btn.clicked.connect(self.resume_selected)
        self.add_footer_widget(self.resume_btn)
        self.view.doubleClicked.connect(lambda _index: self.resume_selected())
        self.fill()

    def fill(self) -> None:
        infos = self.flow.others()
        self._infos = {i.id: i for i in infos}
        records = [HistoryRecord(i.id, (i.title or "فاتورة بلا عنوان", ltr(i.updated_at[:16])), True,
                                 f"{i.title}\nآخر حفظ: {ltr(i.updated_at)}") for i in infos]
        self.set_records(records, empty_text="لا توجد مسودات معلّقة.")

    def _selected(self):
        super()._selected()
        button = getattr(self, "resume_btn", None)
        if button is not None:
            button.setEnabled(self.selected_record() is not None and not self._loading)

    def resume_selected(self) -> None:
        record = self.selected_record()
        if record is not None:
            self.resume_id = record.key
            self.accept()

    def reverse_selected(self) -> None:
        record = self.selected_record()
        info = self._infos.get(record.key) if record else None
        if info is None:
            return
        if not ask(self, "حذف المسودة", f"ستُحذف المسودة «{info.title}» نهائيًا ولا يمكن استرجاعها. هل تريد حذفها؟",
                   danger=True):
            return
        error = self.flow.delete_listed(info)
        if error:
            self.notice.show_message(error, "warn")
        else:
            self.notify("حُذفت المسودة")
        self.fill()


class DraftFlow:
    """One page's drafts: header actions, suspend, resume with review, autosave and clean-up."""

    def __init__(self, page, kind: str, hooks: DraftHooks):
        self.page, self.kind, self.hooks = page, kind, hooks
        self.id = self.version = self._saved = None
        self._create_key = uuid.uuid4().hex      # one per new draft, reused by a retry so it cannot duplicate
        self.count = 0
        self.suspend_button = self.list_button = None
        self._last = self._parked = None          # (id, version, text) of a draft saved by "suspend instead of cancel"
        self._paused = self._stopped = False
        self.timer = QTimer(page)
        self.timer.setInterval(AUTOSAVE_MS)
        self.timer.timeout.connect(self.autosave)
        self.timer.start()

    @property
    def _con(self):
        return self.page.session.con

    @property
    def _by(self):
        return self.page.session.user

    def allowed(self) -> bool:
        return self.page.session.can(drafts.PERMISSION[self.kind])

    # ---------- Header actions and list ----------
    def add_header_actions(self, layout) -> None:
        self.suspend_button = self._action(
            "suspend", "تعليق الفاتورة", "pause", lambda: self.suspend(),
            "حفظ الفاتورة كمسودة وفتح فاتورة جديدة؛ لا يُحجز مخزون ولا يُرحَّل شيء")
        self.list_button = self._action("list", "المسودات", "fa6-clock-rotate-left", lambda: self.open_list(),
                                        "المسودات المعلّقة الخاصة بك")
        layout.addWidget(self.suspend_button)
        layout.addWidget(self.list_button)

    def _action(self, name: str, text: str, icon_name: str, on_click, tooltip: str):
        """A registered header action: its id and host form are checked against morv.ui.placement."""
        feature = f"{'pos' if self.kind == 'sale' else 'purchase'}.draft.{name}"
        placement.validate_form_action(feature, type(self.page).__module__.rsplit(".", 1)[-1],
                                       type(self.page).__name__)
        button = icon_button(text, icon_name)
        button.setToolTip(tooltip)
        button.clicked.connect(on_click)
        return button

    def others(self) -> list:
        """The owner's drafts except the one shown on this page."""
        try:
            return [i for i in drafts.list_mine(self._con, self._by, self.kind) if i.id != self.id]
        except DraftError:
            return []

    def refresh_badge(self) -> None:
        if self.list_button is None:
            return
        allowed = self.allowed()
        for button in (self.suspend_button, self.list_button):
            button.setVisible(allowed)
        self.count = len(self.others()) if allowed else 0
        self.list_button.setText(f"المسودات ({ltr(str(self.count))})" if self.count else "المسودات")

    def open_list(self) -> bool:
        if not self.allowed():
            return False
        dialog = DraftListDialog(self, self.page)
        try:
            dialog.exec()
            chosen = dialog.resume_id
        finally:
            dialog.deleteLater()
        self.refresh_badge()
        return self.resume(chosen) if chosen is not None else False

    # ---------- Saving ----------
    def _unbind(self) -> None:
        self.id = self.version = self._saved = None
        self._create_key = uuid.uuid4().hex

    def _write(self, state: dict):
        return drafts.save(self._con, self._by, kind=self.kind, payload=state, title=self.hooks.title(),
                           draft_id=self.id, expected_version=self.version, request_key=self._create_key)

    def _save(self, state: dict, text: str, *, explicit: bool) -> bool:
        try:
            info = self._write(state)
        except DraftConflict:
            return self._conflict(explicit)
        except DraftError as error:
            if self.id is not None and self._vanished():
                # Deleted from another window: this copy is still the truth, so it becomes a new draft.
                self._unbind()
                return self._save(state, text, explicit=explicit)
            if explicit:
                self.hooks.say(str(error), "error")
            else:
                log.warning("Draft autosave refused: %s", error)
            return False
        self.id, self.version, self._saved = info.id, info.version, text
        self._paused = False
        self.refresh_badge()
        return True

    def _vanished(self) -> bool:
        try:
            return self.id not in {i.id for i in drafts.list_mine(self._con, self._by, self.kind)}
        except DraftError:
            return False

    def _conflict(self, explicit: bool) -> bool:
        self._paused = True
        choice = ask_conflict(self.page)
        if choice == ConflictDialog.RELOAD:
            self.reload()
        elif choice == ConflictDialog.KEEP:
            self._unbind()
            state = self.hooks.capture()
            return self._save(state, dump(state), explicit=explicit)
        return False

    def reload(self) -> bool:
        try:
            draft = drafts.load(self._con, self._by, self.id, self.kind)
        except DraftError as error:
            self.hooks.say(str(error), "error")
            return False
        try:
            self.hooks.validate(draft.payload)
        except DraftPayloadError as error:
            self.hooks.say(str(error), "error")
            return False
        self._unbind()      # clearing the page must not delete what is reloaded
        return self.hooks.clear("")._open(draft)

    def autosave(self) -> bool:
        """Timer tick: writes only a changed, non-empty, idle invoice, always into the same draft."""
        if self._stopped or self._paused or self.hooks.busy() or not self.hooks.has_content() or not self.allowed():
            return False
        try:
            state = self.hooks.capture()
            text = dump(state)
            if text == self._saved:
                return False
            return self._save(state, text, explicit=False)
        except Exception:                                    # noqa: BLE001 - a timer slot must never raise
            log.exception("Draft autosave failed unexpectedly")
            return False

    def save_and_release(self) -> bool:
        """Persist the invoice as a draft and detach the page from it; the caller clears the page."""
        state = self.hooks.capture()
        text = dump(state)
        if (self.id is None or text != self._saved) and not self._save(state, text, explicit=True):
            return False
        self._last = (self.id, self.version, text)
        self._unbind()
        self.refresh_badge()
        return True

    def suspend(self) -> bool:
        if self.hooks.busy():
            return False
        if not self.hooks.has_content():
            self.hooks.say("لا توجد بيانات في الفاتورة لتعليقها.", "warn")
            return False
        if not self.save_and_release():
            return False
        target = self.hooks.clear("عُلِّقت الفاتورة وحُفظت في «المسودات»؛ لم يُحجز مخزون ولم يُرحَّل شيء.")
        target.refresh_badge()
        return True

    def suspender(self):
        """The 'suspend instead of cancel' action for the discard confirmation, or None when not allowed."""
        return self.suspend_for_cancel if self.allowed() else None

    def suspend_for_cancel(self) -> bool:
        if not self.hooks.has_content():
            return True                                     # nothing was written, so nothing is announced as saved
        if self._parked is not None:                        # a retry after another invoice failed to suspend
            draft_id, version, saved = self._parked
            if dump(self.hooks.capture()) == saved:
                return True
            self.id, self.version, self._saved, self._parked = draft_id, version, saved, None
        if not self.save_and_release():
            return False
        self._parked = self._last
        notify(self.page, "عُلِّقت الفاتورة", "تجدها في قائمة «المسودات».")
        return True

    # ---------- Resuming ----------
    def resume(self, draft_id: int) -> bool:
        if self.hooks.busy():
            return False
        try:
            draft = drafts.load(self._con, self._by, draft_id, self.kind)
        except DraftError as error:
            self.hooks.say(str(error), "error")
            return False
        key = draft.payload.get("request_key")
        number = POSTED_NUMBER[self.kind](self._con, key) if isinstance(key, str) else None
        if number:
            return self._offer_removal_of_posted(draft, number)
        try:
            self.hooks.validate(draft.payload)
        except DraftPayloadError as error:
            self.hooks.say(str(error), "error")
            return False
        target = self
        if self.hooks.has_content():
            if not ask(self.page, "تعليق الفاتورة الحالية",
                       "في الشاشة فاتورة غير مرحّلة؛ ستُعلَّق تلقائيًا في «المسودات» ثم تُفتح المسودة المختارة. "
                       "هل تريد المتابعة؟"):
                return False
            if not self.save_and_release():
                return False
            target = self.hooks.clear("")
        self._unbind()
        return target._open(draft)

    def _open(self, draft) -> bool:
        try:
            changes = self.hooks.restore(draft.payload)
        except DraftPayloadError as error:
            self.hooks.say(str(error), "error")
            return False
        except Exception:                                    # noqa: BLE001 - a bad draft must never crash the screen
            log.exception("Draft restore failed unexpectedly")
            self.hooks.clear("").hooks.say(UNREADABLE, "error")
            return False
        self.id, self.version, self._saved, self._paused = draft.id, draft.version, dump(draft.payload), False
        self.refresh_badge()
        if changes:
            self.hooks.say(f"فُتحت المسودة وفيها {ltr(str(len(changes)))} ملاحظة للمراجعة قبل الاعتماد.", "warn")
            show_review(self.page, changes)
        else:
            self.hooks.say("فُتحت المسودة؛ لم يتغيّر شيء في الأسعار أو الأرصدة أو الصلاحيات منذ تعليقها.", "success")
        return True

    def _offer_removal_of_posted(self, draft, number: str) -> bool:
        text = (f"هذه المسودة رُحِّلت فعلًا كفاتورة {ltr(number)} (انقطع البرنامج قبل حذفها)، ولن تُفتح حتى لا "
                "تتكرر الفاتورة. هل تريد حذف المسودة؟")
        entries = [e for r in draft.payload.get("rows", []) if isinstance(r, dict)
                   for e in r.get("warranty") or [] if isinstance(e, dict)]
        if entries:
            serials = [str(e["serial"]) for e in entries if e.get("serial")]
            text += (f"\n\nفيها {ltr(str(len(entries)))} وحدة ضمان قد لا تكون سُجّلت على الفاتورة"
                     + (": " + "، ".join(ltr(s) for s in serials) if serials else "")
                     + ". سجّلها من الفاتورة قبل الحذف.")
        if ask(self.page, "مسودة رُحِّلت سابقًا", text, danger=True):
            error = self._delete(draft.id, draft.version)
            if error:
                self.hooks.say(error, "warn")
        return False

    # ---------- Deleting ----------
    def _delete(self, draft_id: int, version: int) -> str:
        """Remove a draft at the version the caller saw; returns an Arabic reason when it was refused."""
        try:
            drafts.delete(self._con, self._by, draft_id, self.kind, version)
        except DraftConflict:
            return "تغيّرت المسودة من نافذة أخرى فلم تُحذف؛ أُعيد تحميل القائمة."
        except DraftError as error:
            return str(error)
        self.refresh_badge()
        return ""

    def delete_listed(self, info) -> str:
        return self._delete(info.id, info.version)

    def drop(self, *, parked: bool = False) -> None:
        """Remove the draft this page is bound to once its invoice is posted or discarded; best effort."""
        if parked and self._parked is not None and self.id is None:
            self.id, self.version, _text = self._parked       # discarding after a half-done suspension
        self._parked = None
        if self.id is None:
            return
        draft_id, version = self.id, self.version
        self._unbind()
        try:
            drafts.delete(self._con, self._by, draft_id, self.kind, version)
        except Exception:                                    # noqa: BLE001 - never hide a posted result
            log.exception("Draft removal after the invoice was finished failed")
        try:
            self.refresh_badge()
        except Exception:                                    # noqa: BLE001
            log.exception("Draft badge refresh failed")

    def stop(self) -> None:
        self._stopped = True
        self.timer.stop()
