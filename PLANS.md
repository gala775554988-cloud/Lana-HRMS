# Remaining release plan (after phase 48)

1. Establish baseline: inspect actual files, dependencies, endpoints, UI routes, tests and data model. Run full test suite on clean isolated data; record count and failures. Create inventory of features and gaps against current official public Jisr documentation; no claims of private source equivalence.
2. Complete functional gaps in existing HR modules, especially unified approvals and custom requests, scoped roles, employee self-service, onboarding/offboarding, documents, reports, and safe scheduling. Add regression and cross-tenant tests for every change. Preserve existing records.
3. Financial correctness: validate Saudi payroll, leave, overtime, end-of-service and social insurance rules against current official sources, including effective dates and exceptions. Use versioned rules, exact currency arithmetic, independent review, reconciliations and audit. Complete employer cost accounting, cost-center allocation and reversal/correction workflows. Keep official wage-protection/bank exports and government integrations disabled until authoritative specs and sandbox credentials are available; never pretend an internal file is official.
4. UI: audit every route and role, use Jisr public UI as reference for color, spacing, typography and components. Verify font licensing and actual availability; use a documented fallback. All horizontally scrolling records become responsive cards. Ensure Arabic RTL, accessibility, keyboard navigation, loading/empty/error states, mobile portrait/landscape and desktop. Use real browser screenshots and interaction tests, not mock-only claims.
5. Security: review authorization on every endpoint, tenant boundaries, CSRF/XSS/injection, session/MFA, secrets, document uploads, logging/privacy, dependency risks, backup encryption and restore. Harden inline-script CSP by refactoring safely. Add negative tests and resolve significant findings. No real data.
6. Performance and deployment: inspect SQLite concurrency and production server suitability; choose safe deployment architecture, persistent storage, TLS, workers, health checks, backups and rollback. Run measured load tests against synthetic data, report latency/errors and resource metrics. Build and smoke-test container and CI. Test clean install and migration/restore.
7. Release: run full suite on final frozen code, browser tests by role/viewport, security checks and deployment smoke tests. Document evidence and residual limitations. Commit to private abduairhmn147-web/Madar-hr only; create repository if authorized tooling supports it, otherwise record prerequisite. No public upload or modification to existing projects. Publish only when release gates actually pass and deployment target is configured. Report real URLs, commit and test results; do not claim completion if blocked.

## Execution record — release 49 candidate

The feasible local implementation and verification across steps 1–7 is recorded in RELEASE_STATUS.md with original/final logs. Production completion is not checked off: independent statutory/security review, the exact private remote repository, and a configured production target remain blocked. Preserve these gates; local tests are not evidence of remote deployment or official financial approval.

## متابعة الإصدار 50

أُغلقت فجوتا حقول الموظف ومرفقات الطلبات المخصصة، وأضيف اختبار ترقية/استعادة ومراجعة تنزيل بحسب المرحلة والدور والمنشأة، وقفل العامل والإيقاف المنظم وملفات تشغيل HTTPS فعلية. النتائج الحالية في RELEASE_STATUS.md. محاولة إنشاء مشروع Railway رُفضت بحد الموارد، والاتصال بالمستودع المحدد يعيد 404، واختبار HTTPS الداخلي محجوب من وسيط شبكة البيئة؛ هذه عوائق فعلية وليست نتائج نشر ناجحة.

## متابعة الإصدار 51

أُغلقت فجوة توزيع حصة صاحب العمل المراجعة على مراكز التكلفة وإدراجها في القيود والإقفال. أضيفت مراجعة مستقلة وتصحيحات تعيين الحسابات دون تغيير المبالغ أو التاريخ، وتقارير وواجهة وربط بصندوق الموافقات والتذكيرات، مع اختبارات الحساب بالهللة والتزامن والعزل والترحيل والاستعادة. المراجعة المستقلة لقواعد الرواتب والأمان، وإتاحة المستودع المحدد، وسعة الاستضافة واختبار HTTPS الكامل تبقى بوابات خارجية غير مجتازة؛ لا تُعد أرقام RC إعلانًا باكتمال الإنتاج.


## متابعة الإصدار 52

أُضيفت إدارة الجلسات الشخصية مع إعادة التحقق، وتدوير الجلسة وCSRF عند الإجراءات الحساسة دون تمديد صلاحيتها، وإغلاق جميع حسابات الموظف المؤرشف، وحد محاولات دخول موزع على الحساب. تمسح الواجهة بياناتها عند رفض الجلسة وتتجاهل الحالة القديمة المتأخرة. اختبارات HTTP والمتصفح تثبت السلوك، وتفاصيل النتائج والبوابات الخارجية في RELEASE_STATUS.md. لا يُعلن النشر أو اعتماد الإنتاج قبل اجتيازها.


## متابعة الإصدار 53

أُغلقت فجوتا بقايا الجلسات المحذوفة في الصفحات الحرة وقبول قاعدة SQLite غير متوافقة في النسخ والاستعادة. تُعاد بناء النسخة فقط، ويُفحص أساس المخطط وإصدار الترحيل والمفاتيح الأجنبية قبل التسليم. يظل مخطط البيانات 52 دون ترحيل جديد. تحفظ اختبارات الخصوصية والتوافق والتاريخ والمرفقات والقيود في test_backup_validation.py والاختبارات السابقة؛ الأدلة وبوابات الرفع والنشر في RELEASE_STATUS.md.

## طلب الترقية المؤسسية — RC54

التنفيذ على enterprise/rc54-foundation فوق RC53، دون إعادة البناء. المرجع الحالي docs/enterprise/README.md وENTERPRISE_STATUS.md. PostgreSQL هو هدف الإنتاج؛ SQLite يبقى للتطوير والترحيل. جميع التحديثات عبر PR إلى abduairhmn147-web/Madar-hr، ولا دمج قبل قراءة نجاح الاختبارات الفعلية. لا إنتاج قبل المراجعات المستقلة وتشفير البنية وHTTPS/DR/السعة الفعلية. ملفات الحماية وHA/PITR/WAF/off-site التي لم يثبت تشغيلها تبقى تجهيزًا موثقًا وليست نتائج قبول.
