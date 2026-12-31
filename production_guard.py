"""Fail closed on production configuration. External reviews are NOT self-certified."""
import os
from psycopg.conninfo import conninfo_to_dict
import core,data_crypto,enterprise_security

def check(path):
    environment=os.environ.get('MADAR_ENV','development')
    if environment not in ('development','staging','production'):raise core.Error('بيئة تشغيل غير معروفة')
    if environment=='production' and os.environ.get('MADAR_DEMO_MODE')=='1':raise core.Error('بيئة العرض لا تعمل في وضع الإنتاج')
    if environment!='production':return
    if not str(path).startswith(('postgresql://','postgres://')):raise core.Error('الإنتاج يتطلب PostgreSQL')
    options=conninfo_to_dict(str(path))
    if options.get('sslmode')!='verify-full':raise core.Error('الإنتاج يتطلب TLS مع تحقق كامل من شهادة قاعدة البيانات')
    if os.environ.get('MADAR_MFA_ENFORCEMENT','on')=='off':raise core.Error('الإنتاج يتطلب فرض المصادقة الثنائية على الأدوار الحساسة')
    if os.environ.get('MADAR_SECURE_COOKIE')!='1':raise core.Error('الإنتاج يتطلب Cookies آمنة خلف HTTPS')
    if os.environ.get('MADAR_EGRESS_ALLOW_PRIVATE_HOSTS') and os.environ.get('MADAR_EGRESS_PRIVATE_OWNER_APPROVED')!='1':raise core.Error('وجهات صادرة خاصة في الإنتاج تتطلب اعتماد مالك صريح')
    data_crypto.keyring();enterprise_security.audit_keys()
    for key in ('MADAR_MFA_KEY','MADAR_BANK_KEY','MADAR_METRICS_TOKEN'):
        if not os.environ.get(key):raise core.Error('إعداد حماية إنتاجي مفقود: '+key)
    # Attestation is an operator prerequisite, not a claim that this program audited storage.
    if os.environ.get('MADAR_STORAGE_ENCRYPTION_ATTESTED')!='1':raise core.Error('يتطلب الإنتاج إثبات تشفير وحدات التخزين والنسخ من مسؤول البنية')
    if not os.environ.get('MADAR_RELEASE_APPROVAL_FILE'):raise core.Error('يتطلب الإنتاج ملف اعتماد المراجعات المستقلة')
    import json,hashlib
    from pathlib import Path
    approval=json.loads(Path(os.environ['MADAR_RELEASE_APPROVAL_FILE']).read_text())
    if not all(approval.get(k) for k in ('security_review_reference','legal_review_reference','https_test_reference','restore_drill_reference','release_source_sha256')):raise core.Error('ملف الاعتماد غير مكتمل')
    manifest=Path(__file__).with_name('evidence')/'source-manifest.json'
    if not manifest.is_file() or hashlib.sha256(manifest.read_bytes()).hexdigest()!=approval['release_source_sha256']:raise core.Error('الاعتماد لا يطابق بيان مصدر الإصدار')
