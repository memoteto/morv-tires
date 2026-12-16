"""Builds the single-file Arabic manual morv-manual.html from the fragments in src/."""
import base64
import html
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATUS = {"code": "مبني على قراءة الكود", "run": "مبني على تشغيل فعلي على بيانات وهمية", "mixed": "قراءة الكود + تشغيل فعلي على بيانات وهمية"}
HEAD = re.compile(r"<!--\s*title:(.*?)\|\s*group:(.*?)\|\s*status:\s*(\w+)(?:\s*\|\s*source:\s*([0-9a-f]{7,40}))?\s*-->")


SHOT = re.compile(r"\{\{shot:([\w-]+)\|([^}]+)\}\}")


def _shot(m: re.Match) -> str:
    path = HERE / "assets" / "shots" / f"{m[1]}.png"
    if not path.exists():
        raise SystemExit(f"missing screenshot {path.name}")
    data = base64.b64encode(path.read_bytes()).decode()
    return (f'<figure class="shot"><img loading="lazy" src="data:image/png;base64,{data}" alt="{html.escape(m[2])}">'
            f'<figcaption>{html.escape(m[2])}</figcaption></figure>')


def load() -> list[dict]:
    pages = []
    for path in sorted((HERE / "src").glob("[0-9]*.html")):
        text = path.read_text(encoding="utf-8")
        m = HEAD.match(text)
        if not m:
            raise SystemExit(f"{path.name}: missing header comment")
        slug = re.sub(r"^\d+-", "", path.stem)
        text = SHOT.sub(_shot, text)
        pages.append({"id": slug, "title": m[1].strip(), "group": m[2].strip(), "status": m[3], "source": m[4], "body": text[m.end():].strip()})
    return pages


def build() -> str:
    commit = (HERE / "src" / "_source_commit.txt").read_text().strip()
    pages = load()
    groups: dict[str, list[dict]] = {}
    for p in pages:
        groups.setdefault(p["group"], []).append(p)
    nav = "".join(
        f'<details {"open" if i == 0 else ""}><summary>{html.escape(g)}</summary>'
        + "".join(f'<a data-p="{p["id"]}" href="#{p["id"]}">{html.escape(p["title"])}</a>' for p in ps) + "</details>"
        for i, (g, ps) in enumerate(groups.items()))
    sections = "".join(
        f'<section class="page" id="{p["id"]}" data-title="{html.escape(p["title"])}">'
        f'<p class="crumb">دليل Morv Tires / {html.escape(p["group"])}</p>{p["body"]}'
        f'<p class="stamp">مصدر المعلومات: {STATUS[p["status"]]} · الالتزام المرجعي <code>{p["source"] or commit}</code> · {"الصور لقطات حقيقية من البرنامج ببيانات وهمية." if "class=\"shot\"" in p["body"] else "لا توجد لقطة لهذه الصفحة."}</p></section>'
        for p in pages)
    css = (HERE / "assets" / "style.css").read_text(encoding="utf-8")
    js = (HERE / "assets" / "app.js").read_text(encoding="utf-8")
    return (f'<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>دليل استخدام Morv Tires</title><style>{css}</style></head><body>'
            f'<div class="top"><span class="brand">Morv Tires · دليل الاستخدام</span><button id="theme" type="button">تبديل المظهر</button><button id="print" type="button">طباعة الدليل كاملًا</button></div>'
            f'<div class="wrap"><nav aria-label="فهرس الدليل"><label for="q">ابحث في الدليل</label><input id="q" type="search" placeholder="مثال: مرتجع، DOT، قفل الفترة">'
            f'<div id="results" aria-live="polite"></div>{nav}</nav><main>{sections}</main></div><script>{js}</script></body></html>')


if __name__ == "__main__":
    out = HERE / "morv-manual.html"
    out.write_text(build(), encoding="utf-8")
    print(f"wrote {out.name}: {len(load())} pages, {out.stat().st_size // 1024} KB")
    sys.exit(0)
