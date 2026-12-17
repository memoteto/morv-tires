"""Builds the single-file Arabic manual morv-manual.html from the fragments in src/."""
import base64
import html
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATUS = {"code": "مبني على قراءة الكود", "run": "مبني على تشغيل فعلي على بيانات وهمية", "mixed": "قراءة الكود + تشغيل فعلي على بيانات وهمية"}
HEAD = re.compile(r"<!--\s*title:(.*?)\|\s*group:(.*?)\|\s*status:\s*(\w+)\s*-->")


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
        pages.append({"id": slug, "title": m[1].strip(), "group": m[2].strip(), "status": m[3], "body": text[m.end():].strip()})
    return pages


def report_example(result):
    def cells(tag, values):
        return "".join(f'<{tag} dir="auto">{html.escape(str(v))}</{tag}>' for v in values)

    rows = "".join(f'<tr class="{kind}">{cells("td", values)}</tr>'
                   for kind, values in result["rows"])
    if not rows:
        rows = (f'<tr><td colspan="{len(result["headers"])}">لا توجد حركات مطابقة في المثال. '
                'راجع الفترة والاختيار قبل أن تستنتج عدم وجود نشاط.</td></tr>')
    return (f'<h2>اقرأ أرقام محل التدريب</h2><p>{html.escape(result["subtitle"])}</p>'
            '<p>هذه نتيجة <a href="#29m-full-cycle">دورة المحل</a> ببيانات وهمية. '
            'اقرأ الجدول من اليمين، وحرّكه أفقيًا لرؤية بقية الأعمدة.</p>'
            f'<div class="tbl" tabindex="0"><table><thead><tr>{cells("th", result["headers"])}</tr></thead>'
            f'<tbody>{rows}</tbody></table></div>'
            f'<div class="box"><b>ماذا تعني النتيجة للمحل؟</b><p>{html.escape(result["lesson"])}</p></div>')


def prepare_lessons(pages):
    assets = HERE / "assets"
    shots = json.loads((assets / "illustrations.json").read_text(encoding="utf-8"))
    reports = json.loads((assets / "report-results.json").read_text(encoding="utf-8"))
    if set(reports) != {p["id"][2:] for p in pages if p["id"].startswith("r-")}:
        raise ValueError("Refresh report examples")
    for page in pages:
        key, body = page["id"], page["body"]
        if key in shots:
            caption, url = shots.pop(key)
            if not url.startswith("data:image/") or 'class="shot"' in body:
                raise ValueError(key)
            shot = (f'<figure class="shot"><img loading="lazy" src="{html.escape(url)}" '
                    f'alt="{html.escape(caption)}"><figcaption>{html.escape(caption)}</figcaption></figure>')
            pos = body.find("</div>" if key.startswith("r-") else "</p>")
            if pos < 0 or body[:pos].count("<table") or body[:pos].count("<li"):
                pos = 0
            else:
                pos = body.index(">", pos) + 1
            body = body[:pos] + shot + body[pos:]
        if key.startswith("r-"):
            body, count = re.subn(r'<h2>مثال حقيقي</h2>.*?</table></div>(?:\s*<p class="note">الجدول الحقيقي.*?</p>)?',
                                  lambda _, report=reports[key[2:]]: report_example(report), body, count=1, flags=re.S)
            if count != 1:
                raise ValueError(key)
            body = re.sub(r' *\(<code>[a-z_.]+</code>\)', '', body)
        if key == "permissions":
            body = re.sub(r'<th>المعرّف</th>|<td><code>[a-z_.]+</code></td>', '', body)
        if key == "installation":
            body = re.sub(' لم يظهر إصدار.*?</li>', '</li>', body)
            body = re.sub('المستودع يذكر.*?</p>', 'اطلب حزمة لينكس المعتمدة من موزع البرنامج وتعليمات التثبيت الخاصة بها.</p>', body)
            body = re.sub('<p class="note">مصادر هذا الفصل.*?</p>', '', body)
        body = body.replace("قاعدة SQLite", "قاعدة البيانات").replace("هل ربحت المحل", "هل ربح المحل")
        body = body.replace("الفائدة تُحصَّل مقدمًا على العقد", "تُضاف الفائدة إلى مديونية العقد")
        if key == "start":
            body = re.sub('الصور في هذا الفصل من تشغيل GitHub Actions.*?تجريبية[.]', '', body)
            body = body.replace("</h1>", '</h1><div class="box"><b>كيف تتدرّب؟</b> اختر الرقم على الصورة أو اسم الحقل أسفلها. اتبع الخطوات ثم جرّب الإجابة. '
                                'ابدأ بـ<a href="#customers">بطاقة العميل</a>، ثم تابع <a href="#29m-full-cycle">دورة المحل الجديد</a> حتى '
                                '<a href="#r-income">صافي الربح</a>. إذا كان المحل يعمل بالفعل فابدأ بـ<a href="#opening-balances">الأرصدة الافتتاحية</a> في مثال مستقل.</div>', 1)
        if key == "29m-full-cycle":
            body = re.sub('هذا المسار يشرح السيناريو التاريخي.*?الحالي[.]', 'تغطي التقارير الفترة من 1 نوفمبر إلى 17 ديسمبر 2026 لتشمل توزيع أرباح نوفمبر. أُعيد تشغيل الدورة على بيانات وهمية.', body)
        if key == "29o-errors":
            body += ('<h2>ماذا تفعل قبل إعادة المحاولة؟</h2><dl>'
                     '<dt>فاتورة بنفس رقم فاتورة المورد مرحّلة من قبل</dt><dd>ابحث باسم المورد ورقم فاتورته وراجع الاستلام السابق. لا تغيّر الرقم لتجاوز الرسالة.</dd>'
                     '<dt>البيع الآجل يحتاج عميلًا مسجلًا</dt><dd>ابحث برقم الهاتف وحدد البطاقة، ثم راجع حد الآجل والمدة.</dd>'
                     '<dt>مبلغ القبض أكبر من دين العميل</dt><dd>راجع كشف الحساب والسندات. تحقق هل المبلغ الزائد عربون مستقل قبل تسجيله.</dd>'
                     '<dt>لا تملك صلاحية قفل الفترة المالية</dt><dd>اطلب من المسؤول مراجعة صلاحية حسابك. لا تستخدم حساب موظف آخر.</dd></dl>')
        page["body"] = body
    if shots:
        raise ValueError("Unknown illustration page")


def build() -> str:
    pages = load()
    prepare_lessons(pages)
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
        f'<p class="stamp">مصدر المعلومات: {STATUS[p["status"]]} · {"الصور لقطات حقيقية من البرنامج ببيانات وهمية." if "class=\"shot\"" in p["body"] else "لا توجد لقطة لهذه الصفحة."}</p></section>'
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
