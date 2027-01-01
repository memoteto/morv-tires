# Morv Tires — القواعد الهندسية الموحدة والإلزامية

هذه القواعد ملزمة لجميع الأشخاص والمساعدين. الخطة الكاملة في مستند «Morv Tires V1 — خطة البناء». افحص المصدر عند الالتزام الحالي لإثبات السلوك؛ Graphify وسيلة تنقل للقراءة فقط، لا بديل عن المصدر والاختبارات.

## قواعد المالك (لا استثناء)
- لا تُستخدم بيانات عملاء حقيقية في أي اختبار. البيانات الوهمية فقط.
- ممنوع فتح أي قاعدة بيانات للبرنامج القديم (`tire_shop_live.db`) — الكود يرفضها آليًا.
- كن ناقدًا وصريحًا. لا تُعلن نجاح شيء لم يُختبر.
- **العمل على فرع مستقل؛ لا تعديل مباشر لـ `main` ولا دمج PR دون موافقة صريحة من المالك.** تحقق من نجاح CI للفرع ولطلب الدمج نفسه على الالتزام المعتمد، وأعد التحقق من `main` والفرع وعدم التعارض قبل الدمج؛ لا تبدأ المرحلة التالية قبل نجاح CI على `main` بعد الدمج. عند العمل المتوازي، افحص نطاق الفروع والطلبات المفتوحة وتجنب الملفات المملوكة لمهمة أخرى دون تنسيق.
- لا تُنشأ جداول أو حسابات أو وحدات لوظيفة غير مفعّلة «لاحتمال الحاجة». تُضاف بترقية عند تفعيلها.
- تحقق من الفرع والالتزام الحاليين قبل الفحص والكتابة. الفحص ← التحليل والخطة ← التنفيذ ← التحقق؛ لا انتقال دون اعتماد المالك إلا بتفويض صريح، ولا تعديل قبل إثبات السبب واعتماد الحل.

- لا دمج تلقائيًا من CI أخضر أو موافقة سابقة لطلب آخر أو استدعاء مهارة؛ لا دمج مع مشكلة حرجة أو مشكلة محاسبة أو مخزون أو أمان أو سلامة بيانات غير محسومة. ممنوع Force Push والتنظيف التدميري؛ لا تضعف الاختبارات. نجاح CI لا يثبت غياب العيوب أو صحة الرسم.

## معالجة الأخطاء: شخّص ← أصلح ← اختبر ← كرر
الأخطاء البرمجية الناتجة مباشرة عن تنفيذ مهمة معتمدة تُحَل ضمن تفويضها، دون تجاوز نطاقها أو اعتماد دمجها تلقائيًا.
- أثبت السبب الجذري أولًا من الكود وسجلات الاختبارات؛ ميّز المثبت والمرجح والمجهول. إذا لم يثبت السبب فاختبره تشخيصيًا قبل الإصلاح.
- أي ادعاء «غير ممكن / غير قابل للتحقق» في توثيق أو تعليق اختباري يُختبر بمحاولة فعلية لكسره بتسلسل عمليات غير رتيب (عكس مستند غير الأخير، قيم/كميات متطرفة) قبل كتابته كحدّ نهائي في الكود أو التوثيق.
- أصلح تلقائيًا ما دام الإصلاح داخل نطاق المهمة المعتمدة.
- عند الفشل توقف عن التعديلات واقرأ الخطأ وأثبت سببه؛ أعد الاختبار نفسه بعد التصحيح ثم اختبارات الانحدار المناسبة.
- ممنوع الحلول المؤقتة التي تخفي الخطأ، وممنوع تعطيل اختبار أو تخفيف توقّعه لتجاوز فشل.
- حافظ على الوظائف القائمة والتصميم المعتمد وقواعد المحاسبة والمخزون.
- **توقف واطلب قرار المالك** إذا استلزم الإصلاح تغيير نطاق المهمة أو قواعد العمل أو ترحيل بيانات تشغيلية.

## قواعد الكود
- **اللغة والشرح:** الكود كله بالإنجليزية، ومنه الشرح والتعليقات. العربية للمستخدم فقط: رسائل البرنامج ونصوص الواجهة.
  - **لكل ملف** docstring إنجليزي من سطر واحد ≤ 100 حرف يقول ما يفعله الملف.
  - **الدوال والكلاسات بلا شرح افتراضيًا.** الاسم والتوقيع هما الشرح. يُكتب docstring فقط حين يحمل ما لا يقوله الاسم: قاعدة عمل، أو تقريب مال، أو شرط رفض، أو سبب غير بديهي — سطر واحد ≤ 100 حرف.
  - **التعليقات `#` تشرح السبب لا الفعل**، ولا تُكتب إلا عند الحاجة الفعلية.
  - (اختبار آلي يتحقق من شرح كل ملف، ومن طول السطر الأول، ومن خلو الشرح والتعليقات من العربية.)
- **الطبقات:** `morv/core` حسابات وقواعد عمل فقط — بلا Qt ولا SQL. `morv/infra` قاعدة البيانات والملفات. `morv/ui` الواجهة فقط — بلا SQL.
- **المال:** أعداد صحيحة بالقرش. ممنوع `float` و`QDoubleSpinBox` وأعمدة REAL.
- **الاتجاه:** RTL يُضبط مرة واحدة للتطبيق. ممنوع `AlignRight` المجردة وقلب اتجاه كل تخطيط. القيم اللاتينية داخل نص عربي تمر على `ltr()`.
- **الواجهة:** استخدم المكونات المشتركة والثيم المركزي وأيقونات Font Awesome 6. ملف تنسيق QSS واحد (`morv/ui/theme.py`). النافذة الرئيسية بإطار نظام التشغيل؛ النوافذ المنبثقة كلها من `morv/ui/modal.py` (بلا شريط عنوان النظام، وهو الملف الوحيد المسموح له بذلك). الجداول Model/View بلا عناصر داخل الصفوف. ممنوع `QMessageBox`.
- **قاعدة البيانات:** تغيير المخطط أو ترحيل البيانات يحتاج ضرورة مثبتة وموافقة صريحة، بترقية جديدة مرقّمة في `morv/infra/db/migrations/`. لا تُعدَّل ترقية مدمجة. تحقق من النسخة الاحتياطية قبل التغييرات الخطرة.
- **المعاملات:** أي كتابتين مترابطتين (ومنها الكتابة + سطر المراجعة) داخل `with transaction(con):` من `morv/infra/db/connection.py`. ممنوع كتابة `BEGIN`/`COMMIT`/`ROLLBACK` يدويًا، وممنوع تداخل المعاملات. (اختبار آلي يتحقق من ذلك.)
- **التصحيح:** لا حذف ولا تعديل لمستند مالي مرحّل؛ التصحيح بمستند عكسي.
- **الاختبار:** أثبت الخطأ القابل لإعادة الإنتاج باختبار يفشل قبله وينجح بعده؛ إن تعذر، وضح السبب وطريقة التحقق البديلة. الاختبارات تعمل على Linux وWindows في GitHub Actions.

## بساطة الكود وجودته
- استخدم أقصر وأبسط حل يحقق المطلوب بنفس الكفاءة والصحة وسهولة الصيانة.
- أعد استخدام المكونات المركزية الموجودة، وامنع التكرار والتعقيد غير الضروري.
- احذف أو اختصر الكود غير المستخدم ضمن نطاق المهمة بعد إثبات عدم الحاجة إليه؛ التنظيف خارج النطاق يتطلب اعتمادًا مستقلًا.
- تحقق من الاعتماديات المباشرة وغير المباشرة باستخدام Graphify والكود الفعلي قبل الحذف؛ غياب علاقة من الخريطة ليس دليلًا كافيًا.
- اختبر عدم تأثر الوظائف والأداء والمحاسبة وسلامة البيانات بعد الاختصار أو الحذف.

## قواعد تعديل الواجهة (قرار المالك 21 نوفمبر 2026)
- حدد في الخطة موضع كل زر أو حقل أو تقرير جديد وطريقة الوصول إليه؛ لا تغيّر الأبعاد أو مواضع العناصر خارج النطاق، ولا تكرر التقارير.
- **لا يُعلن تعديل واجهة «جاهزًا للمراجعة» قبل التحقق البصري:** شغّل `python tools/ui_audit.py out` (أو مهمة `ui-audit` في CI: افتح رابط الصور في ملخص التشغيل، من الفرع `ui-audit-images-<run_id>-<run_attempt>-<source_sha>` أو من ملف `ui-audit` المرفق بالتشغيل؛ تحقق من الالتزام المطابق) واقرأ لقطات 1366×768 و1920×1080 بنفسك، وأبلغ بما رأيت. نجاح الاختبارات وحده لا يكفي. الصور المولّدة تُحفظ 30 يومًا على الأقل، ويستثني التنظيف صور طلبات الدمج المفتوحة والالتزام الحالي في main؛ وثّق نتائج المراجعة المهمة في PR قبل انتهاء الاحتفاظ.
- كل تقرير أو صفحة جديدة، أو عمود/حالة جديدة تُغيّر عدد/عرض الأعمدة في تقرير قائم، تُضاف إلى `tools/ui_audit.py` (كل حالاتها المهمة) ضمن نفس الالتزام الذي يُنشئها. لا يُكتب «لا تعديل واجهة مطلوب» اعتمادًا على آلية عامة دون لقطة فعلية لهذه الحالة بالذات.
- **عند تقسيم تخطيط** (أعمدة، مناطق تمرير، نسب): قِس الحد الأدنى لعرض كل جزء قبل تحديد النسب. منطقة التمرير لا تفرض حدًا أدنى لعرض محتواها، فتقصّه صامتًا.
- **اختبار القص العام** (`tests/test_ui_scroll_clipping.py`): لا يجوز أن يكون محتوى أي منطقة تمرير أعرض من إطار عرضها في الصفحات والنوافذ الرئيسية. أي فشل فيه عيب حقيقي يُصلح لا اختبار يُخفَّف.
- **لا أشرطة تمرير ظاهرة في الاستعمال العادي على 1366×768:** يظهر شريط التمرير فقط حين يزيد المحتوى فعلًا، ومنطقة الأصناف تأخذ ما يتبقى من الارتفاع.
- **الأزرار الرئيسية بحجم الزر الرئيسي المعتاد** (`primary`)، لا أكبر منه، وتبقى ظاهرة دون تمرير.
- لا يُدمج تعديل واجهة قبل موافقة المالك على لقطات جهازه الفعلي.

## تفويض توزيع عناصر الواجهة (من P03)
- `morv/ui/placement.py` هو المرجع لملكية المجالات ومواضع الوظائف القادمة، مع حارس `tests/test_ui_placement.py`. للمبرمج إضافة معرف وظيفة داخل المجال والموضع المعتمدين دون موافقة منفصلة؛ لا تغيّر تعريف الملكية أو موضع وظيفة معتمدة لتجاوز الحارس.
- الإجراءات العامة الثانوية في `ListPage.extra_actions()` عبر `header_feature_action()`، وإجراءات المستند المحدد في `build_preview()` عبر `record_feature_action()`؛ الموضع يُتحقق منه ولا يُعاد رسمه محليًا. الإجراء الرئيسي لإنشاء مستند يستخدم `ListPage.add_label` و`open_dialog`؛ لا زر رئيسي ثانٍ.
- البحث والتصفية في أدوات القائمة/التقرير، وحقول الفواتير عبر `InvoiceLineTable` و`field()`، والاعتماد في `InvoiceFooter` أو `Modal.add_footer()`، وحقول الإعدادات في النموذج المعني. استخدم المكونات القائمة والثيم والأيقونات؛ وسّع المكون المركزي عند الحاجة بدل تكراره. التقارير للقراءة والتصدير لا لترحيل الحركات؛ الاختصارات تنقل إلى الوظيفة المالكة دون تكرار تنفيذها أو تجاوز صلاحيتها.
- حارس الأزرار في وحدات الصفحات والتبويبات يسمح فقط بمواقع الإنشاء القديمة المحددة في `tests/ui_legacy_action_sites.json`؛ لا توسّع القائمة ولا تُعد بناء صفحة قديمة لمجرد إضافة وظيفة. الحقول العادية المنشأة بـQt داخل المكونات المعتمدة ليست مخالفة تلقائيًا. الحارس لا يحل محل مراجعة معنى الوظيفة أو الفحص البصري.
- لا تطلب موافقة على موضع كل عنصر؛ يُطلب قرار المالك فقط عند مخالفة قاعدة معتمدة، أو تغيير مسار استخدام قائم، أو إضافة قسم جديد، أو تغيير قاعدة محاسبية. يسري من P03 على الإضافات، ولا يُنشأ إطار موازٍ.

## توفير الاستهلاك (يُلتزم به في كل جلسة)
- نفّذ الخطوة المطلوبة فقط. حدّد الملفات والرموز والاختبارات المتأثرة بالبحث الموجّه، ولا تقرأ المستودع كله افتراضيًا. وسّع الفحص عند وجود اعتماديات مثبتة أو طلب مراجعة شاملة.
- اجمع القراءات المترابطة، وأعد استخدام ما قرأته عند نفس الالتزام؛ أعد الفحص عند تغيّر الكود أو نقص الدليل. لا تُعد اكتشاف السياق الثابت في كل خطوة.
- اجمع التعديلات الصغيرة المترابطة في دفعة قابلة للتحقق، وشغّل الفحوص الموجهة قبل الدفع؛ لا تدفع التزامًا جديدًا لمجرد التوثيق أو التصحيح الجزئي أثناء CI إذا كان يمكن جمعه بأمان. استخدم طلب الدمج القائم عند إصلاح نطاقه، واحمِ كل تشغيل تشخيصي مقصود بتسمية فرعه بما يحتوي `diag` أو `preserve-ci` قبل الدفع. لا تُعد تشغيل CI لالتزام عادي قديم أثناء التحقق من الأحدث؛ إلغاء CI قديم لا يُعد نجاحًا. يجب نجاح CI للفرع وطلب الدمج على الالتزام المعتمد ونجاح CI على `main` بعد الدمج. لا تُخفَّف الاختبارات لتقليل زمن الانتظار.
- استخدم Graphify وفق `AGENTS.md` إلزاميًا عند فحص البنية والمكونات المركزية والمحاسبة والمخزون والاعتماديات وحذف الكود، وعند الحاجة في التعديلات البسيطة؛ لا تحمّل الخريطة كاملة ولا تعِد توليدها لكل مهمة.
- عدّل الجزء المطلوب فقط بشروط مطابقة دقيقة، وتوقف إذا تغير الالتزام أو موضع التعديل؛ لا تعِد كتابة ملف كامل بلا ضرورة.
- اختبر هدفيًا أثناء التطوير والتشخيص، واستخدم CI للاختبار الشامل على Linux وWindows حين يكفي؛ لا تكرر المجموعة الكاملة محليًا لمجرد وجودها. أجرِ القياسات واختبارات الأمان والمحاسبة والاستعادة والفحص البصري الضرورية عند ارتباطها بالمهمة. إذا تعذر اختبار محلي لازم، صرّح بذلك وحدد البديل ولا تعتبره ناجحًا بالافتراض.
- اقتصر على القدر المناسب من الاستكشاف والتحليل بحسب المخاطر: أعلى للمال والمخزون والأمان والبيانات والبنية؛ أبسط للتغييرات النصية المحدودة. لا تُضعف الفحص أو الاختبارات لتوفير التوكنات.
- صفِّ مخرجات الأدوات قبل عرضها (مثل jq مع gh api)، ولا تُشغّل أداة بايثون (ruff وغيرها) على ملف ليس بايثون. عند فشل CI اقرأ السجل المرتبط بالفشل بدل إعادة تحميل كل السجلات.
- سجّل الأدلة والتفاصيل الفنية مرة واحدة في GitHub (في البلاغ أو طلب الدمج المعني ضمن نطاق المهمة)، واربط بها بدل تكرارها. اجعل الرد النهائي للمستخدم من 5 إلى 10 أسطر افتراضيًا، تشمل النتيجة المثبتة وما لم يثبت والحل والخطوة التالية؛ لا تكرر التقرير إلا إذا طلب المستخدم التفاصيل أو وجدت مخاطر تستلزم شرحًا إضافيًا. لا تحذف الأدلة أو المخاطر اللازمة للاعتماد، ولا تنشئ بلاغًا أو ملفًا إضافيًا لمجرد تكرار التوثيق.
- في نهاية الخطوة حدّث سجل الخطة إن كان ضمن نطاق المهمة، بما تم وما ثبت وما بقي.
- `AGENTS.md` هو المصدر الوحيد للقواعد الهندسية العامة الإلزامية. المهارات إجراءات وقوائم تحقق متخصصة لا تمنح تفويضًا إضافيًا ولا تتجاوز القواعد. قرارات التصميم والمحاسبة المعتمدة تبقى مراجع مجالها؛ والكود والاختبارات دليل السلوك الفعلي.

## التعلم المستمر وحوكمة المعرفة

- قبل كل مهمة وعند اختتامها اتبع [morv-learning](.claude/skills/morv-learning/SKILL.md)، واقرأ فقط الدروس والإجراءات المرتبطة بالمهمة. سجل الدروس الوحيد هو [LESSONS.md](.claude/skills/morv-learning/LESSONS.md).
- القاعدة العامة تُعدّل هنا مرة واحدة؛ الإجراء المتخصص في مهارته؛ الدرس بمعرف ثابت وحالة ودليل وحدود في السجل؛ الأدلة والتفاصيل التاريخية في PR/Issue/Commit/CI. لا تُنشأ سجلات CHANGELOG للمهارات أو مهارات ومراجع موازية دون حاجة مثبتة وموافقة المالك.
- لا ترقِّ درسًا أو مقترحًا إلى قاعدة إلزامية أو تغيّر إجراءً معتمدًا دون التفويض المناسب. حدّث المدخل الموجود بدل تكراره؛ إذا تعارضت الكتابة اترك MORV-LESSON في PR المهمة للاستدراك. لا تُنشئ ملفات أو PR أو تعِد الاختبارات المكلفة لمجرد تكرار معلومات مسجلة.
- لا تتضمن الدروس بيانات عملاء أو أسرارًا أو سجلات خاصة؛ ولا يمتد تفويض المهمة إلى تعديل المحاسبة أو المخزون أو الكود أو المخطط أو التبعيات أو الاختبارات أو CI أو التغليف لمجرد توثيق درس. في الفحص فقط اقترح التحديث ولا تكتب حتى الاعتماد.

## التشغيل
```bash
python -m pip install -r requirements.txt -r requirements-dev.txt
python run_tests.py
python run.py
```

## Graphify

- **Graphify**: branch `graphify-maps`, root `metadata.json`, `GRAPH_REPORT.md`, `graph.json` and `graph.html`. Use the metadata first. The code-only map covers `morv/` and updates after relevant changes reach main. It contains static relationships; unresolved or missing edges are not proof that a dependency does not exist.

## For each development task

1. Check the current source branch and commit. Read the relevant source and tests with targeted searches. Consult Graphify metadata before architectural, shared-component, accounting, inventory, dependency, and code-removal tasks. For small isolated text or styling changes, use it when relevant.
2. When using Graphify, check changes since its recorded source commit in the relevant files. Use a small, targeted query by path/symbol; do not put an entire graph into the model context. If unavailable, stale, or irrelevant, proceed with targeted source inspection.
3. Verify every material dependency, function, business rule and proposed change against current source and tests. Treat static guesses and dynamic dispatch as unverified. Inspect shared UI components and accounting/inventory constraints where relevant.
4. Do not run semantic labeling/LLM graph extraction without explicit owner approval. Do not add API keys. Graphify generation is code-only, with no AI labeling, on GitHub Actions.
5. Never merge the generated Graphify branch into main or edit its generated files as a substitute for fixing source. Keep existing engineering approval and verification rules.

If Graphify's metadata commit differs from the current commit, inspect relevant source changes before using the map. Graphify does not cover tests or repository-wide documentation. A successful map build is not evidence that the application or its accounting is correct.

## Keep development tooling outside the product

- Never merge `graphify-maps` into `main`; publish generated Graphify files only to `graphify-maps`.
- Do not add Graphify or its dependencies to `requirements.txt` or the application/build dependency list in `requirements-dev.txt`. Install Graphify only in its independent workflow or an isolated development environment.
- Never ship generated graphs, reports, caches, tools or their dependencies inside the application, EXE, or installer.
- Keep the existing application, CI and packaging paths independent of knowledge-map generation. Do not make product startup, builds or business operations depend on Graphify.
- A map must cover all tracked SQL migrations before publication; coverage means source-file representation, not proof that every SQL statement or relationship was extracted correctly.

## Central business dialogs (W1)

New business dialogs inherit `Modal(title, parent, size="small"|"medium"|"large")`; medium is the default. Use `DocumentTableDialog` for document tables (`size="table"` internally). Screen bounds, automatic form refitting, scrolling and the fixed action footer are inherited; add content to `body` and actions via `add_footer` without local geometry or QSS. Use `DocumentDraftDialog` for metadata, line entry, a bounded draft table and accounting preview; its footer contains approval and cancel only. Use `HistoryDialog` from `document_table.py` for searchable document records: explicit row selection and business IDs, never a combo index. Both templates release transient exec windows centrally. Ordinary forms use the presets; the portrait print preview remains the documented geometry exception. Login and first-run setup retain their existing specialized root windows. W2–W8 behavior is not implied by W1.
