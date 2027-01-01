# MADAR HR V2 — خطة النشر: Google Cloud فقط

قرار المالك: النشر على **Google Cloud** حصرًا — Cloud Run لتشغيل النظام،
Cloud SQL PostgreSQL لقاعدة البيانات، Google Cloud Storage للملفات
والمستندات والنسخ، عبر Google Cloud Console، مع بقاء GitHub لإدارة الكود
والتحديثات. لا Render ولا Vercel.

## الحالة

مشروع Google Cloud غير جاهز بعد (فوترة/CNTXT). لم تُنشأ أي موارد ولم
يُصرف شيء. الحزمة جاهزة في `deploy/gcp/`:

- `provision.sh` — تجهيز idempotent بوضع dry-run افتراضيًا؛ لا ينفذ إلا
  بـ`--apply` بعد تعبئة المدخلات ومراجعة المخرجات.
- `cloudrun-app.yaml` / `cloudrun-worker.yaml` / `cloudrun-backup-job.yaml`
  — خدمات الإنتاج (أسرار من Secret Manager فقط).
- `cloudrun-staging.yaml` — خدمة تجريبية staging ببيانات اصطناعية فقط
  (`MADAR_ENV=staging` + `MADAR_DEMO_MODE=1`، قاعدة مؤقتة في `/tmp`
  تُعاد زراعتها عند التشغيل، حساب `admin` بكلمة مرور من Secret Manager
  يضعها المالك، MFA إلزامي). ليست إنتاجًا ولا تضعف `production_guard`.
- `env.example` — مدخلات بلا قيم سرية. المنطقة: الدمام `me-central2`.
- Cloud SQL PostgreSQL 16 بـSSL إجباري ونسخ تلقائي+PITR وحماية حذف،
  وحاوية Cloud Storage للنسخ بـversioning ومنع وصول عام.

## مدخلات المالك المطلوبة بعد تجهيز CNTXT

1. **Project ID** لمشروع Google Cloud.
2. **تأكيد ربط الفوترة** بالمشروع وتفعيلها.
3. **النطاق وDNS** بيد المالك (حتى توفره يعمل رابط `run.app` بـHTTPS).
4. **إدخال قيم الأسرار مباشرة في Secret Manager** (لا في المحادثة ولا
   المستودع): رابط قاعدة البيانات، مفاتيح MFA/البنك/النسخ، حلقات مفاتيح
   البيانات والتدقيق، رمز المقاييس، شهادة CA لخادم Cloud SQL، وملف
   اعتماد المراجعات المستقلة للإنتاج؛ وللتجربة: `madar-staging-secret`
   و`madar-staging-admin-password`.
5. **سقف الميزانية الشهرية** وتنبيهاتها.
6. **مدة احتفاظ النسخ الاحتياطية** (قفل الاحتفاظ لا يُقصَّر بعد ضبطه).

بعدها: تعبئة `rc57.env` خارج المستودع ← dry-run ومراجعة ← `--apply`
بموافقة المالك على التكلفة ← إدخال الأسرار ← بناء الصورة ودفعها إلى
Artifact Registry ← نشر staging أولًا للتجربة ← التحقق من
`verify-full` ومطابقة اسم مضيف Cloud SQL ← تمرين استعادة ← الإنتاج.
التفاصيل وبوابات القبول في `deploy/gcp/README.md`.
