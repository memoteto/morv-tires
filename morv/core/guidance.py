"""Structured refusal and warning messages: facts and next step as data, shown by one UI dialog."""
from dataclasses import dataclass

KINDS = ("error", "warning", "info")


def guidance(title: str, facts=(), action: str = "") -> str:
    lines = [title, *facts]
    if action:
        lines.append(f"الإجراء: {action}")
    return "\n".join(lines)


@dataclass(frozen=True)
class Fact:
    label: str
    value: str
    emphasis: bool = False


@dataclass(frozen=True)
class Guidance:
    """A message the user must act on; the UI picks icon, colour and layout from kind and facts_layout."""
    kind: str
    window_title: str
    headline: str
    subject: str = ""
    summary: str = ""
    facts: tuple[Fact, ...] = ()
    facts_layout: str = "row"
    action: str = ""
    primary_label: str = "حسنًا"
    proceed_label: str = ""
    notes: tuple[str, ...] = ()
    line: int | None = None
    item_id: int | None = None
    split_actions: bool = False

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"Unknown guidance kind: {self.kind}")
        if self.facts_layout not in ("row", "rows"):
            raise ValueError(f"Unknown facts layout: {self.facts_layout}")

    def text(self) -> str:
        """Plain text for logs and for screens that do not show the dialog yet."""
        facts = [" · ".join(f"{f.label}: {f.value}" for f in self.facts)] if self.facts else []
        head = f"{self.headline} — {self.subject}" if self.subject else self.headline
        return guidance(head, [*([self.summary] if self.summary else []), *facts, *self.notes], self.action)


class GuidedError(ValueError):
    """A refusal that may carry a Guidance; str() stays the plain text old handlers show."""

    def __init__(self, message: str, guidance: Guidance | None = None):
        super().__init__(message)
        self.guidance = guidance


UNEXPECTED_POST_FAILURE = guidance("تعذّر الترحيل ولم يُحفظ شيء: حدث خطأ غير متوقع سُجّل في سجل البرنامج",
                                   action="أعد المحاولة، فإن تكرر فأبلغ الدعم الفني")
