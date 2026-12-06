"""Check manual links and compare the central report inventory without importing the app."""
import argparse
import ast
import csv
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.ids = set()
        self.main = False
        self.title_on = False
        self.title = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "main":
            self.main = True
        if tag == "h1":
            self.title_on = True
        if "id" in attrs:
            self.ids.add(attrs["id"])
        for name in ("href", "src"):
            if name in attrs:
                self.links.append(attrs[name])

    def handle_endtag(self, tag):
        if tag == "main":
            self.main = False
        if tag == "h1":
            self.title_on = False

    def handle_data(self, data):
        if self.title_on:
            self.title.append(data)
        if self.main:
            self.text.append(data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reindex", action="store_true")
    parser.add_argument("--check-repo", action="store_true")
    args = parser.parse_args()
    pages = {}
    for path in sorted(ROOT.glob("*.html")):
        page = Page()
        page.feed(path.read_text(encoding="utf-8"))
        pages[path.name] = page
    for name, page in pages.items():
        for link in page.links:
            url = urlsplit(link)
            if url.scheme or url.netloc:
                continue
            target = url.path or name
            assert (ROOT / target).is_file(), (name, link)
            if url.fragment:
                assert target in pages and url.fragment in pages[target].ids, (name, link)
    if args.reindex:
        records = [{"id": Path(name).stem, "title": "".join(page.title),
                    "text": " ".join(page.text)} for name, page in pages.items()]
        (ROOT / "search-index.js").write_text("window.MORV_INDEX=" + json.dumps(records, ensure_ascii=False) + ";\n", encoding="utf-8")
    if args.check_repo:
        with (ROOT / "coverage.csv").open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        covered = {r["key"] for r in rows if r["group"] != "screen"}
        code = ast.parse((ROOT.parent / "morv/infra/reports.py").read_text(encoding="utf-8"))
        groups = next(ast.literal_eval(node.value) for node in code.body if isinstance(node, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == "GROUPS" for t in node.targets))
        keys = {key for _, group in groups for key in group}
        assert keys == covered, (keys - covered, covered - keys)
        assert all(key + ".html" in pages for key in keys)
    print(f"Checked {len(pages)} HTML pages")


if __name__ == "__main__":
    main()
