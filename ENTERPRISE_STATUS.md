# RC54 Enterprise candidate — الحالة الموثقة

**ترقية برمجية فعلية فوق RC53، وليست شهادة جاهزية إنتاج.** المستودع الخاص الوحيد: https://github.com/abduairhmn147-web/Madar-hr. لا نشر إنتاجي ولا بيانات حقيقية. النتائج الرقمية/روابط PR وActions والالتزام النهائي تحفظ في `evidence/enterprise/acceptance.json` و`evidence/enterprise/github.json` بعد التحقق؛ سجلات الأوامر الكاملة في المجلد نفسه. وجود ملف/قالب ليس دليل تفعيله على بنية الشركة.

## المتطلبات المنفذة وحدودها

| المجال | التنفيذ الفعلي | المتبقي أو الحد الصريح |
|---|---|---|
| قاعدة الإنتاج | PostgreSQL 16، 139 جدولًا مشتقًا من المخطط الفعلي، علاقات/فهارس/قيود، BIGINT مالي، BYTEA، معاملات/savepoints، pool محدود؛ SQLite محفوظ للتطوير | لا نقل بيانات إنتاج حقيقية؛ MySQL غير معتمد ولا benchmark مقارنة |
| الترحيل | لقطة مصدر لا تتغير، رفض وجهة غير فارغة، تحقق عدد وبصمة كل جدول، IDs/sequences، ترقية سجل RC53 إلى54، dry-run، تصدير استعادة مشفر إلى SQLite، اختبار pool بارد/فقد اتصال | التراجع المختبر لمحرك التخزين ضمن كود RC54؛ لا downgrade تلقائي غير مختبر إلى كود RC53، ولا تجاهل كتابات بعد اللقطة |
| التشفير | Argon2id + ترقية scrypt بعد دخول صحيح؛ تحقق كلا الخوارزميتين أيضًا للمستخدم المجهول لتقليل فرق التوقيت؛ AES-256-GCM بهوية مفتاح وAAD للمنشأة/المورد للمرفقات والهويات والآيبان؛ rewrap صريح | KMS فعلي وتشفير كامل أقراص/WAL/temp/السجلات يحتاجان تشغيلًا وقياسًا مستقلًا؛ لا ندعي أن الكود فعّل LUKS |
| الجلسات/MFA/RBAC | ضوابط RC53 محفوظة؛ نطاق شركة/فرع/قسم/وظيفة يطبق على العرض والكتابة والتنزيل؛ تعطيل حساب مستقل بإعادة تحقق يلغي جلساته ويمنع كلمة المرور/SSO، ولا يستعيدها التفعيل | لا مساواة بين base role والوظيفة؛ لا ترفع الأدوار المخصصة صلاحية الدور الأصلي |
| SSO | OIDC code/PKCE/nonce/state مرتبط بالمتصفح، RS256/issuer/audience/expiry، موفر HTTPS مضبوط، subjects مرتبطة مسبقًا، MFA evidence افتراضي، I/O خارج معاملة الكتابة | لا اختبار حي لـEntra/ADFS لغياب بيانات المستأجر؛ SAML غير منفذ |
| الأمان والتدقيق | CSRF/CSP/throttling/scoped guards، سجل HMAC متسلسل بقراءة دفعات بدل N+1، grants تمنع runtime من تعديل/حذف/تفريغ التدقيق، structured logs بلا payload/credentials/URLs | رأس التدقيق يحتاج مرساة خارجية ضد مالك DB ذي صلاحيات شاملة؛ السجلات التاريخية غير المختومة معلنة لا تُصدّق بأثر رجعي |
| الفحوص | Unit/HTTP/متصفح/ترحيل/استعادة، SCA وBandit وسرية استدلالية، Trivy للصورة؛ تحديث JWT وإصلاح حزم الأساس | لا اختبار اختراق مستقل ولا اعتماد ASVS/OWASP كامل؛ تحذيرات SAST المتوسطة تحتاج مراجعة سياقية |
| GitHub | مستودع Private متحقق منه، فرع/PR وCI بخمس بوابات، Dependabot config، CodeQL اختياري، Changelog | موصل الأدوات لا يفعّل Rulesets/حماية main أو hosted secret scanning ؛ قالب السياسة وخطواتها موثقة. إنشاء tag وprerelease المرشح معدّ داخل Actions بعد نجاح main، ولا يُعد منشأً قبل قراءة نتيجته الفعلية |
| النسخ | يومي/أسبوعي/شهري مجدول، ملفات0600 جديدة، تشفير مصادق بطبقتين، بصمة نسختين، سجل حالة، استعادة، احتفاظ بخطة حذف تحتاج digest واعتماد، حساب تشغيل نسخ مستقل | لم يوفّر تخزين off-site حقيقي؛ مجلدان مؤقتان ليسا3-2-1 مثبتة. لا WAL PITR فعلي أو تسليم تنبيه إلى جهة خارجية دون receiver |
| الاستضافة | Docker أساس Alpine محدث ومثبت بالـdigest، مستخدم10001/read-only/cap-drop؛ Compose خاص بـPostgreSQL/app/worker/Caddy/monitoring؛ Linux وWindows عبر Linux VM، cloud/hybrid docs | لم ينشر stack إنتاجي أو عنقود Kubernetes؛ الموارد/النطاق/الشهادات والمراجعات والنسخ الفعلية مطلوبة |
| HTTPS | إعداد Caddy TLS1.2/1.3/HSTS والتحويل/التجديد، origin غير منشور؛ اختبار PostgreSQL فعلي بـverify-full وبروتوكولين، رفض اسم/CA خاطئين | TLSقاعدة اختبار بشهادة اصطناعية ليس HTTPS إنتاجيًا؛ الاتصال الخارجي النهائي غير مجتاز، وWAF منفصل غير مفعل |
| DR | استعادة مشفرة، مطابقات صفوف/بصمات، سيناريوهات خطأ/فساد/وجهة قائمة/مفتاح خاطئ، تجربة5000 موظف اصطناعي، دليل فقد السيرفر والمفاتيح/التراجع | RPO24h/RTO4h أهداف أولية مقترحة وليست SLA مثبتة؛ HA/failover/replication/PITR تحتاج بنية واختبارًا فعليًا |
| الأداء | حمل100/500/1000/5000 اتصال مطلوب، أخطاء/رفض/CPU/RSS/p95 مقاسة؛ خفض استعلامات صفحة الموظف من5084 إلى84؛ حماية overload، queueتكاملات بlease/retry وworker منفصل | إعداد32 اتصالًا/pool8 لا يقبل5000 متزامن؛ قفل الكتابة يحافظ على التسلسل ويحد توسع الكتابات. لا Redis أو HA مختلق |
| المراقبة | لوحة IT فعلية، probeقاعدة، موارد، أمان/حسابات/نسخ، Prometheus وبوادر تنبيه، OTLP محدود HTTPS، health/readiness | Grafana/collector/alert contacts ليست خدمات منشورة؛ لا ادعاء وصول تنبيهات حقيقية |
| PDPL | سجل أغراض/أساس/تصنيف/احتفاظ/مكان/نقل ومراجعة مستقلة، طلبات حقوق/حوادث بقرارات وأثر تدقيق، سياسة/runbooks | لا اعتماد قانوني؛ المحو/إخفاء الهوية الشامل أو إسقاط legal holds لا يحدث تلقائيًا بمجرد حل الطلب |
| التكاملات | Hub موقّع HMAC، quarantine، dedupلكل منشأة، outbox مصادق ومعتمد الوجهة، lease60s وخروج الشبكة خارج transaction، OpenAPI3.1 وكتيب حساس | لا adapters/صلاحيات/اختبار رسمي لقوى/مدد/GOSI/مقيم/WPS/البنوك؛ لا إرسال حكومي أو مالي فعلي. المستلم يجب أن يكون idempotent |
| CI/CD | Unit/PostgreSQL/HTTP/E2E/security/backup/container وواجهة المقاسات؛ فصل هوية الترحيل والتشغيل ووضع development/staging/production | لا مساواة بين ملفات Actions ونجاحها؛ الدمج فقط بعد قراءة نتائج actual. لا auto-production deployment |
| التوثيق | عربي/إنجليزي، architecture/dataflow/network/security/ERD فعلي/SQL schema/versions/API/admin/backup/DR/FAQ | تقارير الفحص ومراجعات المختصين والقبول التشغيلي تبقى مستقلة |

## منهج الأدلة

الاختبارات كلها اصطناعية. الاختبارات الخاصة بـPostgreSQL تُتخطى في وحدة SQLite عند عدم توفير DSN ثم تُشغّل فعليًا في مجموعات PostgreSQL منفصلة؛ تُعرض أعداد التخطي ولا تُحسب نجاحًا منفذًا. حالات المتصفح هي فحوص دور/مسار/مقاس مع workflows فعلية، وليست تغطية شاملة لكل سيناريو أو اعتماد WCAG. تحميل5000 محاولة مع ردود503 لا يعني دعم5000 مستخدم ناجح. السجلات القديمة وRC53 محفوظة في Git والحزمة الأصلية.

## التشغيل والمراجعة

ابدأ بـ[دليل التشغيل](docs/enterprise/OPERATIONS.md) و[FAQ](docs/enterprise/IT_FAQ.md) و[الحزمة التقنية](docs/enterprise/README.md). وظيفة الخصوصية/الاحتفاظ لا تستنتج حكمًا سعوديًا تلقائيًا. لا تنتقل إلى production قبل المراجعة المستقلة، تشفير البنية ومفاتيحها، HTTPS الفعلي، off-site/restore، WAF/HA المناسبة، والسعة المقبولة تجاريًا. لم يُستخدم أي حساب/مستودع قديم أو BASE WARS في الرفع.

## Infrastructure verification follow-up

The optional infrastructure images were also scanned, revealing 422 HIGH and 26 CRITICAL finding instances in the original four images. Custom pinned source builds remediate them; Caddy retains one raw version-based finding with a verified source backport and narrowly scoped OpenVEX statement. This is not an independent security review. Raw scans, build provenance, regression logs and the real TLS/monitoring drill are preserved separately; see [infrastructure security](docs/enterprise/INFRASTRUCTURE_SECURITY.md). CI now gates all six verification jobs, including actual all-service builds/scans/runtime checks. The PostgreSQL CI regression suite uses the patched image as well.
