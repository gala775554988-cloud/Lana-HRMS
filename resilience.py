"""مرونة بمقاس منشآت صحية (مستشفيات/فروع)، لا مبالغة منصات عملاقة.

- RateLimiter: حد معدل منزلق لكل مستخدم/مسار داخل العملية (الدخول له
  حده الأشد في security.py). على Vercel الحد لكل نسخة دالة، فيكفي
  كبح الإساءة لا كفوترة دقيقة.
- TTLCache: كاش قصير محدود الحجم للوحات القراءة الثقيلة فقط، لا
  بيانات حساسة ولا نتائج مالية.
- CircuitBreaker: قاطع دائرة لربط خارجي مستقبلي (Odoo) مع مهلة
  وإعادة منضبطة عبر egress_guard.retry — لا اتصال حي هنا.
- JobQueue: مهام خلفية محدودة (استيراد/تقارير/رواتب ثقيلة) بمفتاح
  عدم تكرار، حتى لا تحجز طلب الويب ولا تُنفَّذ مرتين.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor


class RateLimiter:
    def __init__(self, limit, window_seconds=60, clock=time.monotonic):
        self.limit = limit
        self.window = window_seconds
        self.clock = clock
        self._hits = {}
        self._lock = threading.Lock()

    def allow(self, key):
        now = self.clock()
        with self._lock:
            hits = [t for t in self._hits.get(key, ())
                    if now - t < self.window]
            if len(hits) >= self.limit:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits
            if len(self._hits) > 10000:  # bound memory
                self._hits = {k: v for k, v in self._hits.items()
                              if v and now - v[-1] < self.window}
            return True


# Generous for real hospital use; heavy paths stricter.
API_LIMITER = RateLimiter(300, 60)
HEAVY_LIMITER = RateLimiter(30, 60)
HEAVY_PREFIXES = ('/api/exports/', '/api/employees/import/',
                  '/api/reports/', '/api/ui/export',
                  '/api/compliance/dashboard')


def api_allowed(user_id, path):
    limiter = (HEAVY_LIMITER if path.startswith(HEAVY_PREFIXES)
               else API_LIMITER)
    return limiter.allow((user_id, path))


class TTLCache:
    def __init__(self, ttl_seconds=15, max_entries=128,
                 clock=time.monotonic):
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self.clock = clock
        self._data = {}
        self._lock = threading.Lock()

    def get(self, key):
        now = self.clock()
        with self._lock:
            item = self._data.get(key)
            if item is None or now - item[0] >= self.ttl:
                self._data.pop(key, None)
                return None
            return item[1]

    def put(self, key, value):
        with self._lock:
            if len(self._data) >= self.max_entries:
                oldest = min(self._data, key=lambda k: self._data[k][0])
                del self._data[oldest]
            self._data[key] = (self.clock(), value)
        return value

    def clear(self):
        with self._lock:
            self._data.clear()


class CircuitOpen(Exception):
    """الخدمة الخارجية متوقفة مؤقتًا بعد فشل متكرر."""


class CircuitBreaker:
    """Closed -> open after N failures -> half-open trial after cooldown."""

    def __init__(self, failure_threshold=5, cooldown_seconds=60,
                 clock=time.monotonic):
        self.threshold = failure_threshold
        self.cooldown = cooldown_seconds
        self.clock = clock
        self.failures = 0
        self.opened_at = None
        self._lock = threading.Lock()

    @property
    def state(self):
        if self.opened_at is None:
            return 'closed'
        if self.clock() - self.opened_at >= self.cooldown:
            return 'half_open'
        return 'open'

    def call(self, fn):
        with self._lock:
            if self.state == 'open':
                raise CircuitOpen(
                    'الربط الخارجي متوقف مؤقتًا بعد فشل متكرر؛ '
                    'حاول بعد قليل')
        try:
            result = fn()
        except Exception:
            with self._lock:
                self.failures += 1
                if self.failures >= self.threshold:
                    self.opened_at = self.clock()
            raise
        with self._lock:
            self.failures = 0
            self.opened_at = None
        return result


class JobQueue:
    """Bounded in-process background jobs with idempotency keys.

    For import/report/payroll work too heavy for a web request on the
    current hosting. Durable cross-instance queueing (external worker)
    stays a production gate; jobs here are lost on restart and say so
    in their status contract."""

    def __init__(self, max_workers=2, max_pending=32):
        self._pool = ThreadPoolExecutor(max_workers=max_workers)
        self._semaphore = threading.BoundedSemaphore(max_pending)
        self._jobs = {}
        self._lock = threading.Lock()
        self._seq = 0

    def submit(self, key, fn):
        """Same key returns the same job instead of running twice."""
        with self._lock:
            if key in self._jobs:
                return self._jobs[key]['id']
            if not self._semaphore.acquire(blocking=False):
                raise RuntimeError(
                    'المهام الخلفية ممتلئة الآن؛ حاول بعد قليل')
            self._seq += 1
            job_id = self._seq
            self._jobs[key] = {'id': job_id, 'status': 'pending',
                               'result': None, 'error': None}

        def run():
            with self._lock:
                self._jobs[key]['status'] = 'running'
            try:
                result = fn()
            except Exception as exc:  # named, never swallowed silently
                with self._lock:
                    self._jobs[key].update(
                        status='failed',
                        error=f'{type(exc).__name__}: {exc}')
            else:
                with self._lock:
                    self._jobs[key].update(status='done', result=result)
            finally:
                self._semaphore.release()

        self._pool.submit(run)
        return job_id

    def status(self, key):
        with self._lock:
            job = self._jobs.get(key)
            return dict(job) if job else None
