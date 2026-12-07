"""Builds every catalog report on the scenario shop and prints real headers and rows as JSON."""
import contextlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import scenario  # noqa: E402
from morv.core.money import fmt  # noqa: E402
from morv.infra import reports  # noqa: E402
from morv.infra.db.bootstrap import open_main_db  # noqa: E402

START, END = "2026-11-01", "2026-12-07"


def cell(kind, value):
    if value is None:
        return ""
    return fmt(value) if kind == reports.MONEY and isinstance(value, int) else str(value)


def main():
    out = {"steps": None, "reports": {}}
    with tempfile.TemporaryDirectory() as d, contextlib.closing(open_main_db(Path(d) / "m.db")) as con:
        scenario.run(con)
        out["steps"] = scenario.STEPS
        for key in reports.KEYS:
            param = ""
            if key in reports.NEEDS_PARAM:
                choices = reports.param_choices(con, key)
                param = {"ledger": "1110", "slow_moving": "30"}.get(key) or (choices[0][0] if choices else "")
            try:
                t = reports.build(con, key, START, END, param)
            except reports.ReportError as e:
                out["reports"][key] = {"error": str(e)}
                continue
            out["reports"][key] = {
                "title": t.title, "subtitle": t.subtitle, "headers": list(t.headers), "param": param,
                "rows": [[kind, [cell(k, v) for k, v in zip(t.kinds, cells, strict=True)]] for kind, cells in t.rows[:14]], "count": len(t.rows)}
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
