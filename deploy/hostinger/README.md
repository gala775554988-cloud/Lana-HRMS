# نشر MADAR HR V2 على Hostinger VPS

مسار بديل كامل بجانب Google Cloud، بنفس الكود وقاعدة PostgreSQL دون
إعادة برمجة. مناسب للتجربة وأول عميل؛ البيانات خارج السعودية، فلا
تضع بيانات رواتب حقيقية قبل بوابات الإنتاج (مراجعة مستقلة، تمرين
استعادة موثق، HTTPS بنطاق فعلي) — والنقل لاحقًا إلى Google Cloud
الدمام ممكن بنفس المخطط.

## ما تحتاجه من المالك (مرة واحدة)

1. شراء **Hostinger KVM 2** (2 vCPU / 8 GB RAM / 100 GB NVMe) بنظام
   Ubuntu، واختيار الموقع (ألمانيا متوازن، الهند/مومباي أقرب للرياض).
2. إضافة مفتاح SSH في hPanel (لا ترسل كلمة مرور لأحد).
3. اسم نطاق أو نطاق فرعي، وسجل DNS من نوع A يشير إلى IP الخادم.
4. إرسال عنوان IP واسم النطاق فقط لمن سينفذ النشر.

## النشر

```sh
ssh root@<VPS-IP>
git clone <repo> madar && cd madar/deploy/hostinger
MADAR_DOMAIN=hr.example.com ./install.sh          # dry-run: يعرض الأوامر
MADAR_DOMAIN=hr.example.com ./install.sh --apply  # تنفيذ فعلي
docker compose exec app python server.py --init admin
curl -fsS https://hr.example.com/healthz
```

`install.sh` يثبّت Docker عند الحاجة، يضبط جدار ufw على 22/80/443
فقط، يولّد `.env` بأسرار عشوائية بصلاحية 0600 دون طباعتها أو
استبدال ملف قائم، ثم يبني ويشغّل الحزمة.

## الحزمة

- `app` + `worker`: التطبيق والعامل (Python 3.12، مستخدم 10001،
  نظام ملفات للقراءة فقط).
- `database`: PostgreSQL 16 على شبكة داخلية فقط، بلا منفذ منشور.
- `proxy`: Caddy ينهي HTTPS بشهادة تلقائية للنطاق ويعيد التوجيه.
- `backup`: `pg_dump` يومي إلى volume `backups` مع احتفاظ 14 يومًا
  افتراضيًا. **انسخ النسخ خارج الخادم دوريًا**؛ نسخة على نفس VPS لا
  تنجو من فقدانه.
- `MADAR_ENV=staging` حتى تجتاز بوابات الإنتاج؛ وضع SaaS مغلق
  افتراضيًا (`MADAR_SAAS_ENABLED=0`).

## التشغيل اليومي

```sh
docker compose ps
docker compose logs -f app worker
docker compose pull && docker compose up -d --build   # بعد تحديث الكود
docker compose exec backup ls -lh /backups            # التحقق من النسخ
```

لا تستخدم `docker compose down -v` أبدًا على بيانات تهمك؛ حذف
volumes يحذف قاعدة البيانات والشهادات والنسخ.
