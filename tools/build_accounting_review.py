"""Build a separate Windows portable review app from the approved product source."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.build_exe import DROP_AFTER, EXCLUDES, ROOT  # noqa: E402


def main():
    import PyInstaller.__main__

    if sys.platform != "win32":
        raise SystemExit("Windows package must be built on Windows")
    name = "MorvTiresReview"
    assets = ROOT / "morv/ui/assets"
    args = [str(ROOT / "tools/accounting_review_launch.py"), "--name", name, "--onedir", "--windowed",
            "--noconfirm", "--clean", "--paths", str(ROOT), "--distpath", str(ROOT / "dist"),
            "--workpath", str(ROOT / "build/review"), "--specpath", str(ROOT / "build/review"),
            "--icon", str(assets / "app_icon.ico")]
    for source in ("morv/infra/db/migrations", "morv/ui/assets", "morv/ui/fonts"):
        args += ["--add-data", f"{ROOT / source};{source}"]
    for mod in EXCLUDES:
        args += ["--exclude-module", mod]
    PyInstaller.__main__.run(args)
    out = ROOT / "dist" / name
    for filename in DROP_AFTER:
        for f in out.rglob(filename):
            f.unlink()
    for filename in ("0001_foundation.sql", "IBMPlexSansArabic-Regular.ttf", "app_icon.ico"):
        if not any(out.rglob(filename)):
            raise RuntimeError(f"Missing packaged asset: {filename}")
    subprocess.run([sys.executable, str(ROOT / "tools/accounting_review_seed.py"), str(out)], check=True)
    guide = """Morv Tires — نسخة مراجعة محاسبية محمولة

1. فك ضغط الملف ZIP بالكامل في مجلد محلي غير متزامن مع OneDrive.
2. افتح MorvTiresReview.exe بالنقر المزدوج. لا تثبيت ولا إعداد أول.
3. اسم المستخدم: review
   كلمة المرور: Review12345
4. تظهر بيانات المحل الوهمية؛ تُحفظ تعديلاتك داخل ReviewData بجوار البرنامج.
5. افتح نتائج-المراجعة.txt للمبالغ المرجعية قبل تجربتك.

جميع الأسماء والأرقام والعمليات وهمية. لا تستخدم هذه النسخة للعمل التجاري،
ولا تستعد فيها بيانات المحل الحقيقي. واتساب غير مفعّل؛ لا تتواصل مع أرقام المثال.
لا تحذف ملفات _internal أو ReviewSeed.mtb ولا تشغل EXE من داخل الأرشيف.
يمكن الحصول على بداية جديدة بفك الحزمة الأصلية في مجلد آخر؛ لا يُستبدل مجلد قائم.
كلمة مرور النسخة الاحتياطية التجريبية فقط: ReviewBackup12345
مفتاح الجهاز يُنشأ محليًا على جهاز المراجعة؛ لا تنقل device.key إلى جهاز آخر.

المطلوب من المحاسب:
- راجع دليل الحسابات وميزان المراجعة وقائمة الدخل والمركز المالي.
- قارن أرصدة العملاء والموردين والتقسيط مع دفتر الأستاذ.
- راجع الشركاء والافتتاحي والتوزيع وقفل الفترة والمصروفات والخزينة.
- افحص تكلفة FIFO والمردودات والجرد والهبوط والمخزون المعيب.
- راجع الشراء المدفوع جزئيًا والبيع متعدد الوسائل والضريبة والفوائد.
- أضف عمليات جديدة واعكس ما تسمح به القواعد ثم سجّل رقم المستند وأي فرق.
- معدلات الضريبة والمرجع في المثال افتراضية، لا تمثل اعتمادًا ضريبيًا.
- لا يعتبر توازن القيود وحده إثبات صحة المعالجة؛ أبلغ عن أي نتيجة غير صحيحة.
"""
    (out / "ابدأ-هنا.txt").write_text(guide, encoding="utf-8-sig")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    (out / "REVIEW-BUILD.txt").write_text(
        f"Review package commit: {commit}\nProduct source: ac29b7223818def6be28c051c08a78550bf7b695\n"
        "Synthetic demo only; normal app entry point unchanged.\n", encoding="utf-8")
    with (out / "SBOM.txt").open("w", encoding="utf-8") as fh:
        subprocess.run([sys.executable, "-m", "pip", "freeze", "--exclude-editable"], stdout=fh, check=True)


if __name__ == "__main__":
    main()
