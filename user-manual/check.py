"""Checks the manual: headers, unique ids, internal links, no external resources, report coverage."""
import html
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build  # noqa: E402


def main(check_repo: bool, check_published: bool = False) -> int:
    problems = []
    pages = build.load()
    build.prepare_lessons(pages)
    ids = [p["id"] for p in pages]
    problems += [f"duplicate page id {i}" for i in {i for i in ids if ids.count(i) > 1}]
    anchors = set(ids)
    for p in pages:
        if "<h1" not in p["body"]:
            problems.append(f"{p['id']}: no h1")
        # Screenshot payloads are not text and can contain these tokens by chance.
        scan_text = re.sub(r'src="data:image/(?:png|webp|jpeg);base64,[A-Za-z0-9+/=]+"', 'src=""', p["body"])
        if re.search(r"TODO|FIXME|lorem", scan_text, re.I):
            problems.append(f"{p['id']}: placeholder text")
        if p["id"].startswith("r-"):
            for header, body in re.findall(r"<thead>(.*?)</thead>\s*<tbody>(.*?)</tbody>", scan_text, re.S):
                columns = len(re.findall(r"<th\b", header))
                rows = re.findall(r"<tr(?:\s[^>]*)?>(.*?)</tr>", body, re.S)
                if any(sum(int(span or 1) for span in re.findall(r'<td\b(?: colspan="(\d+)")?', row)) != columns for row in rows):
                    problems.append(f"{p['id']}: report row does not match its column headers")
        anchors |= set(re.findall(r'id="([^"]+)"', p["body"]))
    for p in pages:
        for href in re.findall(r'href="([^"]+)"', p["body"]):
            if href.startswith("#"):
                if href[1:] not in anchors:
                    problems.append(f"{p['id']}: broken link {href}")
            else:
                problems.append(f"{p['id']}: external or file link {href}")
        if re.search(r'(src|href)="https?:', p["body"]):
            problems.append(f"{p['id']}: external resource")
    if check_repo:
        sys.path.insert(0, str(HERE.parent))
        from morv.infra import reports
        from morv.core.security import PERMISSIONS, ROLE_DEFAULTS

        permission_source = (HERE / "src" / "12-permissions.html").read_text(encoding="utf-8")
        rows = re.findall(
            r"<tr><td>(.*?)</td><td><code>(.*?)</code></td><td>(✓|—)</td></tr>",
            permission_source, re.S,
        )
        actual = [(html.unescape(key), html.unescape(label), mark) for label, key, mark in rows]
        expected = [(key, label, "✓" if key in ROLE_DEFAULTS["cashier"] else "—")
                    for key, label in PERMISSIONS.items()]
        if actual != expected:
            problems.append("permissions table differs from current names, order or cashier defaults")
        generated = next((p["body"] for p in pages if p["id"] == "permissions"), "")
        visible = re.findall(r"<tr><td>(.*?)</td><td>(✓|—)</td></tr>", generated, re.S)
        if [(html.unescape(label), mark) for label, mark in visible] != [
            (label, mark) for _, label, mark in expected
        ]:
            problems.append("generated permissions table differs from current permission labels")
        for key in reports.KEYS:
            page = next((p for p in pages if p["id"] == f"r-{key}"), None)
            if page is None:
                problems.append(f"report {key}: no page r-{key}")
            elif reports.TITLES[key] not in page["body"]:
                problems.append(f"report {key}: title {reports.TITLES[key]!r} not on page")
    if check_published:
        published = HERE / "morv-manual.html"
        if not published.is_file() or published.read_bytes() != build.build().encode("utf-8"):
            problems.append("published HTML differs from generated source; rebuild and commit it")
    for line in problems:
        print("PROBLEM", line)
    print(f"{len(pages)} pages, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main("--check-repo" in sys.argv, "--check-published" in sys.argv))
