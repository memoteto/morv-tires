"""Builds refusal and warning text: what happened, the facts, and what to do next."""


def guidance(title: str, facts=(), action: str = "") -> str:
    lines = [title, *facts]
    if action:
        lines.append(f"الإجراء: {action}")
    return "\n".join(lines)


UNEXPECTED_POST_FAILURE = guidance("تعذّر الترحيل ولم يُحفظ شيء: حدث خطأ غير متوقع سُجّل في سجل البرنامج",
                                   action="أعد المحاولة، فإن تكرر فأبلغ الدعم الفني")
