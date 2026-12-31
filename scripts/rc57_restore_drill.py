"""RC57 restore drill: encrypted scheduled backup -> off-site copy ->
decrypt -> import into a FRESH PostgreSQL database -> verify rows and RLS.

Operator-only. Inputs come from the environment, never arguments:
  MADAR_DRILL_SOURCE_URL   source PostgreSQL DSN (synthetic/staging)
  MADAR_DRILL_TARGET_URL   NEW EMPTY PostgreSQL DSN (import refuses non-empty)
  MADAR_BACKUP_OPERATOR    existing admin username in the source
  MADAR_BACKUP_KEY, MADAR_DATA_KEYS, MADAR_DATA_ACTIVE_KEY  (secret manager)
Prints JSON evidence with counts and durations only — no DSNs or secrets.
"""
import json, os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import psycopg
import backup_jobs, migrate_database


def counts(url):
    with psycopg.connect(url) as c:
        c.execute("SELECT set_config('madar.system','1',true)")
        tables = [r[0] for r in c.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1")]
        rows = {t: c.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
                for t in tables}
        rls = c.execute(
            "SELECT count(*) FROM pg_class WHERE relnamespace='public'::regnamespace"
            " AND relkind='r' AND relrowsecurity AND relforcerowsecurity").fetchone()[0]
    return rows, rls


def main():
    source = os.environ['MADAR_DRILL_SOURCE_URL']
    target = os.environ['MADAR_DRILL_TARGET_URL']
    operator = os.environ['MADAR_BACKUP_OPERATOR']
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='madar-drill-') as tmp:
        local, offsite = Path(tmp) / 'local', Path(tmp) / 'offsite'
        local.mkdir(); offsite.mkdir()
        t0 = time.monotonic()
        result = backup_jobs.run(source, operator, local, offsite)
        if not result or any(r['status'] != 'succeeded' for r in result):
            raise SystemExit(json.dumps({'drill': 'failed', 'stage': 'backup',
                                         'result': result}))
        backup_seconds = time.monotonic() - t0
        copies = sorted(offsite.glob('*.enc'))
        if not copies:
            raise SystemExit(json.dumps({'drill': 'failed', 'stage': 'offsite'}))
        # Restore the daily tier copy through the real decrypt path.
        daily = [p for p in copies if '-daily-' in p.name][0]
        t0 = time.monotonic()
        restored = backup_jobs.restore(daily, Path(tmp) / 'restored.db')
        evidence = migrate_database.import_sqlite(restored, target)
        restore_seconds = time.monotonic() - t0
    src_rows, src_rls = counts(source)
    dst_rows, dst_rls = counts(target)
    volatile = {'sessions', 'security_sessions', 'login_limits', 'sso_flows'}
    # Written by the backup job itself after the snapshot is taken, so the
    # restored copy legitimately holds fewer of these operational rows.
    post_snapshot = {'audit', 'backup_runs'}
    mismatches = {t: (src_rows[t], dst_rows.get(t)) for t in src_rows
                  if t not in volatile | post_snapshot and src_rows[t] != dst_rows.get(t)}
    print(json.dumps({
        'drill': 'ok' if not mismatches and src_rls == dst_rls else 'failed',
        'tables': len(src_rows), 'rls_forced_tables': dst_rls,
        'row_mismatches': mismatches,
        'post_snapshot_rows': {t: (src_rows[t], dst_rows.get(t)) for t in sorted(post_snapshot)},
        'backup_seconds': round(backup_seconds, 2),
        'restore_seconds': round(restore_seconds, 2),
        'total_seconds': round(time.monotonic() - started, 2),
        'import_verified': evidence.get('verified', False),
    }, indent=2))
    return 1 if mismatches or src_rls != dst_rls else 0


if __name__ == '__main__':
    raise SystemExit(main())
