#!/usr/bin/env python3
"""Local-only load test with synthetic data. NEVER point this at production.

Safety rails, by construction:
  * Refuses any non-loopback target (no flag overrides this).
  * Default mode seeds a throwaway SQLite DB in a temp dir with synthetic
    employees/users/sessions, spawns server.py on 127.0.0.1 with
    MADAR_ENV=development and MFA enforcement off (synthetic sessions are
    inserted directly; no real credential exists), then deletes everything.
  * Read-only workload (GET bootstrap/people/index/health). No mutations,
    so a run cannot corrupt even the synthetic DB.

Usage:
  python3 scripts/load_test.py                 # 1000 users, stages 10/50/100/200
  python3 scripts/load_test.py --users 1000 --stages 32,64,128 --rounds 2
  python3 scripts/load_test.py --max-connections 128   # server-side cap

Output: JSON per stage (p50/p95/p99 ms, throughput, status mix, errors)
plus a final summary. Numbers describe THIS machine + SQLite, not
production (Vercel/Neon Postgres); use them to find the bottleneck shape.
"""
import argparse
import collections
import concurrent.futures
import hashlib
import http.client
import json
import os
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PATHS = ("/api/state/bootstrap", "/api/state/people", "/", "/healthz")


def percentile(values, pct):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(pct / 100 * len(ordered)) - 1))
    return round(ordered[index] * 1000, 2)


def seed(db_path, users):
    """Synthetic org: `users` employees, each with a live session token."""
    import core
    core.initialize(db_path)
    tokens = []
    now = int(time.time())
    with core.connect(db_path) as c:
        core.set_context(c, system=True)
        c.execute("BEGIN IMMEDIATE")
        org = c.execute("INSERT INTO organizations(name) VALUES (?)",
                        ("منشأة حمل اصطناعية",)).lastrowid
        for i in range(1, users + 1):
            employee = c.execute(
                "INSERT INTO employees(org,number,name,department,base,allowance) "
                "VALUES (?,?,?,?,?,0)",
                (org, f"SYN-{i:05d}", f"موظف اصطناعي {i}", "قسم اصطناعي",
                 500000)).lastrowid
            user = c.execute(
                "INSERT INTO users(org,username,password,role,employee) "
                "VALUES (?,?,?,'employee',?)",
                (org, f"synthetic-{i:05d}", "synthetic-not-a-real-hash",
                 employee)).lastrowid
            token = secrets.token_urlsafe(32)
            hashed = hashlib.sha256(token.encode()).hexdigest()
            c.execute("INSERT INTO sessions VALUES (?,?,?,?)",
                      (hashed, user, secrets.token_urlsafe(24), now + 86400))
            c.execute("INSERT INTO security_sessions VALUES (?,?,?,?)",
                      (hashed, secrets.token_hex(16), now, now))
            tokens.append(token)
        c.commit()
    return tokens


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def one_request(port, token, path, timeout):
    started = time.perf_counter()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        conn.request("GET", path, headers={"Cookie": f"sid={token}"})
        response = conn.getresponse()
        body = response.read()
        conn.close()
        return path, response.status, time.perf_counter() - started, len(body), None
    except Exception as exc:  # connection refused/reset/timeout under load
        return path, 0, time.perf_counter() - started, 0, type(exc).__name__


def run_stage(port, tokens, concurrency, rounds, timeout):
    jobs = [(token, path) for _ in range(rounds) for token in tokens
            for path in PATHS]
    results = []
    started = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(one_request, port, token, path, timeout)
                   for token, path in jobs]
        for future in concurrent.futures.as_completed(futures):
            results.append(future.result())
    wall = time.perf_counter() - started
    latencies = [r[2] for r in results]
    by_path = {}
    for path in PATHS:
        subset = [r for r in results if r[0] == path]
        by_path[path] = {
            "n": len(subset),
            "p50_ms": percentile([r[2] for r in subset], 50),
            "p95_ms": percentile([r[2] for r in subset], 95),
            "status": dict(collections.Counter(str(r[1]) for r in subset)),
            "avg_bytes": int(statistics.mean([r[3] for r in subset])) if subset else 0,
        }
    return {
        "concurrency": concurrency,
        "requests": len(results),
        "wall_seconds": round(wall, 2),
        "throughput_rps": round(len(results) / wall, 1) if wall else None,
        "p50_ms": percentile(latencies, 50),
        "p95_ms": percentile(latencies, 95),
        "p99_ms": percentile(latencies, 99),
        "max_ms": round(max(latencies) * 1000, 2) if latencies else None,
        "status": dict(collections.Counter(str(r[1]) for r in results)),
        "errors": dict(collections.Counter(r[4] for r in results if r[4])),
        "by_path": by_path,
    }


def wait_ready(port, proc, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"server exited early rc={proc.returncode}")
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            conn.request("GET", "/healthz")
            if conn.getresponse().status == 200:
                return
        except OSError:
            time.sleep(0.2)
    raise SystemExit("server did not become ready")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", type=int, default=1000)
    parser.add_argument("--stages", default="10,50,100,200",
                        help="comma-separated client concurrency per stage")
    parser.add_argument("--rounds", type=int, default=1,
                        help="times each user walks PATHS per stage")
    parser.add_argument("--max-connections", type=int, default=32,
                        help="server MADAR_MAX_CONNECTIONS (default 32)")
    parser.add_argument("--timeout", type=float, default=20)
    parser.add_argument("--base-url", default=None,
                        help="loopback URL of an already-running LOCAL server "
                             "(unauthenticated paths only; no seeding)")
    args = parser.parse_args()
    stages = [int(s) for s in args.stages.split(",") if s.strip()]

    if args.base_url:
        parts = urlsplit(args.base_url)
        if parts.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise SystemExit("REFUSED: load test is loopback-only")
        port = parts.port or 80
        tokens = [""] * args.users
        print(json.dumps({"mode": "external-loopback", "port": port,
                          "users": args.users}))
        for stage in stages:
            print(json.dumps(run_stage(port, tokens, stage, args.rounds,
                                       args.timeout)))
        return

    with tempfile.TemporaryDirectory(prefix="madar-load-") as tmp:
        db_path = str(Path(tmp) / "load.db")
        started = time.perf_counter()
        tokens = seed(db_path, args.users)
        seed_seconds = round(time.perf_counter() - started, 2)
        port = free_port()
        env = {**os.environ,
               "MADAR_DB": db_path, "MADAR_ENV": "development",
               "MADAR_MFA_ENFORCEMENT": "off",  # synthetic sessions only
               "MADAR_MAX_CONNECTIONS": str(args.max_connections),
               "PORT": str(port)}
        env.pop("DATABASE_URL", None)
        env.pop("SENTRY_DSN", None)
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "server.py"),
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
        try:
            wait_ready(port, proc)
            print(json.dumps({
                "mode": "self-contained-synthetic", "users": args.users,
                "seed_seconds": seed_seconds,
                "server_max_connections": args.max_connections,
                "paths": list(PATHS), "rounds": args.rounds}))
            for stage in stages:
                print(json.dumps(run_stage(port, tokens, stage, args.rounds,
                                           args.timeout)))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
