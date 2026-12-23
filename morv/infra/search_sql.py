"""SQL building blocks for contains-search: query words, escaped LIKE patterns and rank."""
from morv.core.text import norm_ar

MAX_WORDS = 8
MAX_LENGTH = 200      # as long as the longest stored reference; longer text is cut, never dropped
_ESCAPE = "!"


def words(query) -> tuple:
    """Normalised words of a query; digits of both scripts, hamza and case are folded."""
    return tuple(norm_ar((query or "")[:MAX_LENGTH]).split())[:MAX_WORDS]


def register(con) -> None:
    """Make `morv_norm(text)` available to SQL so stored text folds exactly like the typed words."""
    con.create_function("morv_norm", 1, norm_ar, deterministic=True)


def contains(text: str) -> str:
    """LIKE pattern matching the text anywhere; wildcards typed by the user are literal."""
    return "%" + _escape(text) + "%"


def prefix(text: str) -> str:
    return _escape(text) + "%"


def _escape(text: str) -> str:
    return text.replace(_ESCAPE, _ESCAPE * 2).replace("%", _ESCAPE + "%").replace("_", _ESCAPE + "_")


def every_word(expression: str, query_words, params: list) -> str:
    """Condition that each word occurs in the expression; appends its LIKE parameters."""
    for word in query_words:
        params.append(contains(word))
    return " AND ".join(f"{expression} LIKE ? ESCAPE '{_ESCAPE}'" for _ in query_words) or "1"


def rank(expression: str, query: str, params: list) -> str:
    """0 for an exact value, 1 when it starts with the query, 2 for any other position."""
    params += [query, prefix(query)]
    return f"CASE WHEN {expression}=? THEN 0 WHEN {expression} LIKE ? ESCAPE '{_ESCAPE}' THEN 1 ELSE 2 END"
