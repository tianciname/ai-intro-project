# -*- coding: utf-8 -*-
"""续跑已存在的压力测试庭审；对模型偶发被引用校验拦截的回合做有限次重试并记录。"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

BASE = os.getenv("STRESS_BASE", "http://127.0.0.1:8770").rstrip("/")
EMAIL = os.getenv("STRESS_EMAIL", "tester@tingsong.local")
PASSWORD = os.getenv("STRESS_PASSWORD", "Tingsong-Test-2026!")
CASE_ID = os.environ["STRESS_CASE_ID"]
RUN_ID = os.environ["STRESS_RUN_ID"]
SUFFIX = os.getenv("STRESS_SUFFIX", "_real_full_resume")
HERE = Path(__file__).resolve().parent
OUT = HERE / f"stress_progress{SUFFIX}.json"
LOG = HERE / f"stress_live{SUFFIX}.log"
MAX_STEPS = int(os.getenv("STRESS_MAX_STEPS", "260"))
MAX_SECONDS = int(os.getenv("STRESS_MAX_SECONDS", "3600"))
RETRY_PER_STEP = int(os.getenv("STRESS_RETRY_PER_STEP", "4"))


class Client:
    def __init__(self):
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def req(self, method, path, payload=None):
        data = None
        headers = {"Accept": "application/json, */*"}
        if method in ("POST", "PUT", "DELETE", "PATCH"):
            headers["X-Court"] = "1"
            data = json.dumps(payload if payload is not None else {}, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=240) as resp:
                body = resp.read()
                return resp.status, json.loads(body.decode("utf-8")) if body else None
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            try:
                return exc.code, json.loads(body)
            except Exception:
                return exc.code, body


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def main():
    LOG.write_text("", encoding="utf-8")
    c = Client()
    s, body = c.req("POST", "/api/account/login", {"email": EMAIL, "password": PASSWORD})
    if s != 200:
        raise SystemExit(f"login failed: {s} {body}")
    path = f"/api/cases/{CASE_ID}/runs/{RUN_ID}"
    s, run = c.req("GET", path)
    if s != 200:
        raise SystemExit(f"get run failed: {s} {run}")
    events = run.get("events") or []
    last_event_count = len(events)
    timeline = [
        {"seq": ev.get("seq"), "phase": ev.get("phase"), "role": ev.get("role"),
         "action": ev.get("action"), "topic": ev.get("topic"),
         "chars": len(ev.get("content") or ""), "refs": ev.get("refs") or [],
         "laws": ev.get("laws") or []}
        for ev in events
    ]
    log(f"resume run {RUN_ID[:8]} revision={run['revision']} debated={run.get('debated')} events={len(events)}")
    started = time.time()
    steps = 0
    retries_total = 0
    while not run.get("result") and steps < MAX_STEPS and time.time() - started < MAX_SECONDS:
        steps += 1
        retryable_errors = []
        step_started = time.time()
        nxt = None
        for attempt in range(1, RETRY_PER_STEP + 1):
            s, nxt = c.req("POST", path + "/advance", {"revision": run["revision"], "auto_play": True})
            elapsed = round(time.time() - step_started, 2)
            if s == 200:
                if attempt > 1:
                    log(f"step {steps} recovered on attempt {attempt} after {elapsed}s")
                break
            detail = nxt.get("detail") if isinstance(nxt, dict) else str(nxt)
            log(f"step {steps} attempt {attempt} FAILED http={s} {str(detail)[:240]}")
            if s == 502 and any(k in str(detail) for k in ("可重试", "已拦截", "未遵守", "结构不正确", "缺少有效")):
                retryable_errors.append({"attempt": attempt, "http": s, "detail": detail})
                retries_total += 1
                time.sleep(1)
                continue
            OUT.write_text(json.dumps({
                "case_id": CASE_ID, "run_id": RUN_ID, "steps": steps, "error": nxt,
                "retries_total": retries_total, "timeline": timeline,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            raise SystemExit(1)
        if not isinstance(nxt, dict) or "revision" not in nxt:
            OUT.write_text(json.dumps({
                "case_id": CASE_ID, "run_id": RUN_ID, "steps": steps, "error": nxt,
                "retries_total": retries_total, "timeline": timeline,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            raise SystemExit(1)
        run = nxt
        events = run.get("events") or []
        new_events = events[last_event_count:]
        last_event_count = len(events)
        for ev in new_events:
            timeline.append({
                "seq": ev.get("seq"), "phase": ev.get("phase"), "role": ev.get("role"),
                "action": ev.get("action"), "topic": ev.get("topic"),
                "chars": len(ev.get("content") or ""), "refs": ev.get("refs") or [],
                "laws": ev.get("laws") or [], "origin": ev.get("origin"),
                "model": ev.get("model"), "step": steps,
            })
            log(f"step {steps} {elapsed}s seq={ev.get('seq')} {ev.get('role')}/{ev.get('action')} "
                f"phase={ev.get('phase')} topic={ev.get('topic')} refs={len(ev.get('refs') or [])} "
                f"chars={len(ev.get('content') or '')}")
        if not new_events:
            log(f"step {steps} {elapsed}s revision={run.get('revision')} debated={run.get('debated')} waiting={run.get('waiting')}")
        OUT.write_text(json.dumps({
            "case_id": CASE_ID, "run_id": RUN_ID, "steps": steps,
            "elapsed_seconds": round(time.time() - started, 1),
            "revision": run.get("revision"), "debated": run.get("debated"),
            "adaptive": run.get("adaptive"), "total_plan": run.get("total"),
            "event_count": len(events), "retries_total": retries_total,
            "timeline": timeline, "result": run.get("result"),
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    total = round(time.time() - started, 1)
    log(f"finished steps={steps} elapsed={total}s result={'yes' if run.get('result') else 'no'} "
        f"debated={run.get('debated')} events={len(run.get('events') or [])} retries={retries_total}")
    s, final = c.req("GET", path)
    OUT.write_text(json.dumps({
        "case_id": CASE_ID, "run_id": RUN_ID, "steps": steps, "elapsed_seconds": total,
        "debated": run.get("debated"), "adaptive": run.get("adaptive"),
        "total_plan": run.get("total"), "event_count": len(run.get("events") or []),
        "retries_total": retries_total, "timeline": timeline, "final": final,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    log("progress saved")


if __name__ == "__main__":
    main()