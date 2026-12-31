"""Optional bounded OTLP tracing; only coarse attributes, never URLs/bodies/identities."""
import os,threading
_lock=threading.Lock();_tracer=None

def configure():
    global _tracer
    if os.environ.get('MADAR_DEMO_MODE')=='1':return None
    endpoint=os.environ.get('MADAR_OTLP_ENDPOINT')
    if not endpoint:return None
    from urllib.parse import urlsplit
    u=urlsplit(endpoint)
    if u.scheme!='https' or not u.hostname or u.username or u.password or u.query:raise ValueError('OTLP endpoint must be a fixed HTTPS URL')
    with _lock:
        if _tracer is None:
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            from opentelemetry.sdk.resources import Resource
            provider=TracerProvider(resource=Resource.create({'service.name':'madar-hr'}));provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint,timeout=3),max_queue_size=128,max_export_batch_size=32,schedule_delay_millis=5000));_tracer=provider.get_tracer('madar.http')
    return _tracer

def record(group,status,elapsed):
    tracer=configure()
    if tracer:
        import time
        end=time.time_ns();span=tracer.start_span('http.'+group,start_time=end-int(elapsed*1_000_000_000),attributes={'madar.group':group,'http.response.status_code':int(status),'madar.duration_ms':round(elapsed*1000,3)});span.end(end_time=end)
