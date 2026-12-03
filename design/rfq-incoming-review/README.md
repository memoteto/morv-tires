# عروض الموردين — نموذج الدراسة الجديد

**للمراجعة فقط، غير معتمد وغير منفذ في التطبيق.** لا حفظ أو ترحيل أو اتصال بقاعدة بيانات. المصدر `main@9b1919c`؛ مكونات Qt والثيم والخط الفعليون، دون QSS محلي. اللقطات Linux/offscreen، وليست اختبار جهاز Linux Mint أو Windows. الحسابات المعروضة من `price_basket` و`rfq_compare` الحاليين ببيانات وهمية؛ اقتراح المثال غير مثبت الأمثلية، لذلك لا تسمية «أفضل حل» أو نسبة توفير.

الدراسة والقرارات والمخطط وخطة الترحيل والاختبارات في [§14 من وثيقة RFQ الحالية](../../docs/rfq-supplier-quotes-design-2026-12-01.md). لا تعديل للتطبيق أو المحركات أو المخطط. يظل #288 مسودة مرجعية؛ لا دمج أو إغلاق أو PR بديل هنا.

## المسار المقترح

1. عرض وارد مستقل: «عرض جديد» ← بيانات المورد والأصناف ← «حفظ» وإغلاق.
2. من التبويب الحالي: تحديد العروض ← «مقارنة (5)» ← ضبط الاحتياج ← اختيار واعتماد.
3. الاستلام من الخدمات الحالية. طلب RFQ اختياري في نفس الصفحة.

![قائمة العروض المحددة](images/list_five_1366x768_dark.png)

![تسجيل العرض](images/entry_filled_1366x768_light.png)

![قرار المقارنة](images/compare_proposal_1366x768_dark.png)

## الحالات الكاملة

الاسم يصف حالة التصميم؛ ليست الأزرار أو الحفظ أو البحث وظائف إنتاجية مكتملة. «تحرير مباشر» يستخدم محرر Qt فعليًا داخل الخلية، وتخصيص الشراء يعرض الكمية المختارة داخل المصفوفة. توسيع الشروط يحافظ على هوية العرض ويستبدل شريط البيانات الأساسية مؤقتًا في نفس النافذة، دون فقد قيم. حفظ/إلغاء ثابتان.

| الحالة | 1366×768 | 1093×614 | 1920×1080 |
|---|---|---|---|
| قائمة فارغة | [فاتح](images/list_empty_1366x768_light.png) · [داكن](images/list_empty_1366x768_dark.png) | [فاتح](images/list_empty_1093x614_light.png) · [داكن](images/list_empty_1093x614_dark.png) | [فاتح](images/list_empty_1920x1080_light.png) · [داكن](images/list_empty_1920x1080_dark.png) |
| عشرة عروض محفوظة | [فاتح](images/list_ten_1366x768_light.png) · [داكن](images/list_ten_1366x768_dark.png) | [فاتح](images/list_ten_1093x614_light.png) · [داكن](images/list_ten_1093x614_dark.png) | [فاتح](images/list_ten_1920x1080_light.png) · [داكن](images/list_ten_1920x1080_dark.png) |
| خمسة عروض محددة | [فاتح](images/list_five_1366x768_light.png) · [داكن](images/list_five_1366x768_dark.png) | [فاتح](images/list_five_1093x614_light.png) · [داكن](images/list_five_1093x614_dark.png) | [فاتح](images/list_five_1920x1080_light.png) · [داكن](images/list_five_1920x1080_dark.png) |
| بحث وتصفية | [فاتح](images/list_search_1366x768_light.png) · [داكن](images/list_search_1366x768_dark.png) | [فاتح](images/list_search_1093x614_light.png) · [داكن](images/list_search_1093x614_dark.png) | [فاتح](images/list_search_1920x1080_light.png) · [داكن](images/list_search_1920x1080_dark.png) |
| طلبات اختيارية | [فاتح](images/list_rfq_1366x768_light.png) · [داكن](images/list_rfq_1366x768_dark.png) | [فاتح](images/list_rfq_1093x614_light.png) · [داكن](images/list_rfq_1093x614_dark.png) | [فاتح](images/list_rfq_1920x1080_light.png) · [داكن](images/list_rfq_1920x1080_dark.png) |
| عرض جديد | [فاتح](images/entry_empty_1366x768_light.png) · [داكن](images/entry_empty_1366x768_dark.png) | [فاتح](images/entry_empty_1093x614_light.png) · [داكن](images/entry_empty_1093x614_dark.png) | [فاتح](images/entry_empty_1920x1080_light.png) · [داكن](images/entry_empty_1920x1080_dark.png) |
| عرض محفوظ | [فاتح](images/entry_filled_1366x768_light.png) · [داكن](images/entry_filled_1366x768_dark.png) | [فاتح](images/entry_filled_1093x614_light.png) · [داكن](images/entry_filled_1093x614_dark.png) | [فاتح](images/entry_filled_1920x1080_light.png) · [داكن](images/entry_filled_1920x1080_dark.png) |
| إضافة صنف | [فاتح](images/entry_add_1366x768_light.png) · [داكن](images/entry_add_1366x768_dark.png) | [فاتح](images/entry_add_1093x614_light.png) · [داكن](images/entry_add_1093x614_dark.png) | [فاتح](images/entry_add_1920x1080_light.png) · [داكن](images/entry_add_1920x1080_dark.png) |
| تحرير مباشر | [فاتح](images/entry_edit_1366x768_light.png) · [داكن](images/entry_edit_1366x768_dark.png) | [فاتح](images/entry_edit_1093x614_light.png) · [داكن](images/entry_edit_1093x614_dark.png) | [فاتح](images/entry_edit_1920x1080_light.png) · [داكن](images/entry_edit_1920x1080_dark.png) |
| شروط متقدمة | [فاتح](images/entry_advanced_1366x768_light.png) · [داكن](images/entry_advanced_1366x768_dark.png) | [فاتح](images/entry_advanced_1093x614_light.png) · [داكن](images/entry_advanced_1093x614_dark.png) | [فاتح](images/entry_advanced_1920x1080_light.png) · [داكن](images/entry_advanced_1920x1080_dark.png) |
| تحديد الاحتياج | [فاتح](images/compare_needs_1366x768_light.png) · [داكن](images/compare_needs_1366x768_dark.png) | [فاتح](images/compare_needs_1093x614_light.png) · [داكن](images/compare_needs_1093x614_dark.png) | [فاتح](images/compare_needs_1920x1080_light.png) · [داكن](images/compare_needs_1920x1080_dark.png) |
| ثلاثة عروض | [فاتح](images/compare_three_1366x768_light.png) · [داكن](images/compare_three_1366x768_dark.png) | [فاتح](images/compare_three_1093x614_light.png) · [داكن](images/compare_three_1093x614_dark.png) | [فاتح](images/compare_three_1920x1080_light.png) · [داكن](images/compare_three_1920x1080_dark.png) |
| خمسة عروض | [فاتح](images/compare_five_1366x768_light.png) · [داكن](images/compare_five_1366x768_dark.png) | [فاتح](images/compare_five_1093x614_light.png) · [داكن](images/compare_five_1093x614_dark.png) | [فاتح](images/compare_five_1920x1080_light.png) · [داكن](images/compare_five_1920x1080_dark.png) |
| عرض ناقص | [فاتح](images/compare_partial_1366x768_light.png) · [داكن](images/compare_partial_1366x768_dark.png) | [فاتح](images/compare_partial_1093x614_light.png) · [داكن](images/compare_partial_1093x614_dark.png) | [فاتح](images/compare_partial_1920x1080_light.png) · [داكن](images/compare_partial_1920x1080_dark.png) |
| مورد منفرد | [فاتح](images/compare_best_1366x768_light.png) · [داكن](images/compare_best_1366x768_dark.png) | [فاتح](images/compare_best_1093x614_light.png) · [داكن](images/compare_best_1093x614_dark.png) | [فاتح](images/compare_best_1920x1080_light.png) · [داكن](images/compare_best_1920x1080_dark.png) |
| اقتراح شراء | [فاتح](images/compare_proposal_1366x768_light.png) · [داكن](images/compare_proposal_1366x768_dark.png) | [فاتح](images/compare_proposal_1093x614_light.png) · [داكن](images/compare_proposal_1093x614_dark.png) | [فاتح](images/compare_proposal_1920x1080_light.png) · [داكن](images/compare_proposal_1920x1080_dark.png) |
| تخصيص داخل المصفوفة | [فاتح](images/compare_manual_1366x768_light.png) · [داكن](images/compare_manual_1366x768_dark.png) | [فاتح](images/compare_manual_1093x614_light.png) · [داكن](images/compare_manual_1093x614_dark.png) | [فاتح](images/compare_manual_1920x1080_light.png) · [داكن](images/compare_manual_1920x1080_dark.png) |
| تفاصيل الخطة | [فاتح](images/compare_details_1366x768_light.png) · [داكن](images/compare_details_1366x768_dark.png) | [فاتح](images/compare_details_1093x614_light.png) · [داكن](images/compare_details_1093x614_dark.png) | [فاتح](images/compare_details_1920x1080_light.png) · [داكن](images/compare_details_1920x1080_dark.png) |
| تحذير مؤثر | [فاتح](images/compare_warning_1366x768_light.png) · [داكن](images/compare_warning_1366x768_dark.png) | [فاتح](images/compare_warning_1093x614_light.png) · [داكن](images/compare_warning_1093x614_dark.png) | [فاتح](images/compare_warning_1920x1080_light.png) · [داكن](images/compare_warning_1920x1080_dark.png) |
| مقارنة قديمة | [فاتح](images/compare_blocked_1366x768_light.png) · [داكن](images/compare_blocked_1366x768_dark.png) | [فاتح](images/compare_blocked_1093x614_light.png) · [داكن](images/compare_blocked_1093x614_dark.png) | [فاتح](images/compare_blocked_1920x1080_light.png) · [داكن](images/compare_blocked_1920x1080_dark.png) |

## حدود التحقق وإعادة الإنتاج

120 لقطة Qt: 20 حالة × ثيمين × ثلاثة مقاسات. يتوقف `prototype.py` إذا خرج الإطار أو زر حفظ/إضافة/اعتماد من النافذة، أو قصت الحقول المتقدمة أو الأعمدة الثابتة، أو اختلت مزامنة إجماليات العرض، أو لم يبق صف مقارنة كامل. ملفات `images/manifest_*.json` تحفظ أبعاد كل لقطة ومخرجات المحرك بالقروش. تمت مراجعة لقطات ممثلة بصريًا، ولا يغني ذلك عن اختبار مستخدم أو دورة تشغيل جديدة لم تنفذ.

```bash
QT_QPA_PLATFORM=offscreen python design/rfq-incoming-review/prototype.py
ruff check design/rfq-incoming-review/prototype.py
```

يتطلب بيئة تطوير المشروع الموجودة. هذه ليست نسخة تشغيل معزولة للمحل؛ نسخة المعاينة بلا تثبيت/دخول تأتي عند التنفيذ المعتمد. لا يفتح السكربت SQLite ولا يستورد Session أو يستعمل بيانات المحل.

**نسب الأيقونة:** قلم التعديل `pen-to-square` من Font Awesome Free 6.7.2، © Fonticons, Inc.، [المصدر الرسمي](https://github.com/FortAwesome/Font-Awesome/blob/6.x/svgs/solid/pen-to-square.svg)، [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). التعديل: تلوين عند الرسم حسب الثيم؛ إشعار الأصل محفوظ في SVG. بقية الأيقونات والثيم من المشروع. لا اعتماد حزمة جديد.
