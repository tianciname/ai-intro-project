# -*- coding: utf-8 -*-
"""用自适应多轮庭审压测「3500万借贷与抵销」极限案例并记录指标。

默认连接本地 8770 测试服务与测试账号；可用环境变量 STRESS_BASE / STRESS_EMAIL /
STRESS_PASSWORD / STRESS_SUFFIX / STRESS_TITLE 覆盖。仅在本地测试环境使用：
脚本会清理 Redis 限流键并删除同名旧测试案卷。
"""
import json
import os
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BASE = os.getenv("STRESS_BASE", "http://127.0.0.1:8770").rstrip("/")
EMAIL = os.getenv("STRESS_EMAIL", "tester@tingsong.local")
PASSWORD = os.getenv("STRESS_PASSWORD", "Tingsong-Test-2026!")
SUFFIX = os.getenv("STRESS_SUFFIX", "")
OUT = Path(__file__).resolve().with_name(f"stress_progress{SUFFIX}.json")
LOG = Path(__file__).resolve().with_name(f"stress_live{SUFFIX}.log")
TITLE = os.getenv("STRESS_TITLE", "【压力测试】三千五百万借贷、十九笔付息与债权抵销案" + (f" · {SUFFIX}" if SUFFIX else ""))


class Client:
    def __init__(self):
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def req(self, method, path, payload=None):
        data = None
        headers = {"Accept": "application/json, */*"}
        if method in ("POST", "PUT", "DELETE", "PATCH"):
            headers["X-Court"] = "1"
            data = json.dumps(payload if payload is not None else {}, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=180) as resp:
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
    # 清理本地 Redis 限流键，避免上次测试影响登录或建案。
    try:
        import redis
        r = redis.Redis.from_url(os.getenv("COURT_REDIS_URL", "redis://127.0.0.1:6379/0"))
        keys = list(r.scan_iter("court:rate:*"))
        if keys:
            r.delete(*keys)
        log(f"cleared rate keys: {len(keys)}")
    except Exception as exc:
        log(f"redis cleanup skipped: {exc}")

    c = Client()
    s, body = c.req("POST", "/api/account/login", {"email": EMAIL, "password": PASSWORD})
    if s != 200:
        raise SystemExit(f"login failed: {s} {body}")
    log("login ok")

    s, cfg = c.req("GET", "/api/config")
    log(f"model available={cfg.get('model', {}).get('available')} name={cfg.get('model', {}).get('model')}")
    if not cfg.get("model", {}).get("available"):
        raise SystemExit("model unavailable")

    # 读取体验库中的极限案例，并把补充证据一并放入，形成 40 份证据的满配置案卷。
    cases = json.loads((ROOT / "data" / "practice_cases.json").read_text(encoding="utf-8"))
    entry = next(x for x in cases if x["key"] == "stress-35m-offset")
    docket = dict(entry["docket"])
    docket["title"] = TITLE
    docket["evidence"] = list(docket["evidence"]) + [entry["supplement"]]
    assert len(docket["evidence"]) == 40, len(docket["evidence"])

    # 清理同名旧测试案卷，保证本次为干净的全流程。
    s, existing = c.req("GET", "/api/cases")
    for item in existing or []:
        if item.get("title") == TITLE:
            ds, _ = c.req("DELETE", "/api/cases/" + item["id"])
            log(f"deleted old stress case {item['id'][:8]} status={ds}")

    s, created = c.req("POST", "/api/cases", {"seat": "p", "docket": docket})
    if s != 201:
        raise SystemExit(f"create case failed: {s} {created}")
    case_id = created["id"]
    log(f"created stress case {case_id[:8]} evidence=40")

    start_payload = {
        "consent": True, "use_model": True, "seats": ["p_lawyer", "d_lawyer"],
        "web_search": True, "code_network": False,
    }
    s, run = c.req("POST", f"/api/cases/{case_id}/runs", start_payload)
    if s != 201:
        raise SystemExit(f"start run failed: {s} {run}")
    run_id = run["id"]
    path = f"/api/cases/{case_id}/runs/{run_id}"
    log(f"started run {run_id[:8]} adaptive={run.get('adaptive')} total_plan={run.get('total')}")

    started = time.time()
    steps = 0
    max_steps = 260
    max_seconds = 2400
    last_event_count = len(run.get("events") or [])
    timeline = []
    while not run.get("result") and steps < max_steps and time.time() - started < max_seconds:
        steps += 1
        step_started = time.time()
        nxt = None
        for attempt in range(1, 4):
            s, nxt = c.req("POST", path + "/advance", {"revision": run["revision"], "auto_play": True})
            if s == 200:
                break
            detail = nxt.get("detail") if isinstance(nxt, dict) else str(nxt)
            log(f"step {steps} attempt {attempt} FAILED http={s} {str(detail)[:240]}")
            # 服务端已自动纠正一次；若仍偶发可重试的校验拦截，再做有限次人工重试。
            if s == 502 and any(k in str(detail) for k in ("可重试", "已拦截", "未遵守", "结构不正确", "缺少有效")) and attempt < 3:
                time.sleep(1)
                continue
            OUT.write_text(json.dumps({"case_id": case_id, "run_id": run_id, "error": nxt,
                                       "steps": steps, "timeline": timeline}, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            raise SystemExit(1)
        elapsed = round(time.time() - step_started, 2)
        run = nxt
        events = run.get("events") or []
        new_events = events[last_event_count:]
        last_event_count = len(events)
        for ev in new_events:
            timeline.append({
                "step": steps, "seq": ev.get("seq"), "phase": ev.get("phase"),
                "role": ev.get("role"), "action": ev.get("action"),
                "topic": ev.get("topic"), "chars": len(ev.get("content") or ""),
                "refs": ev.get("refs") or [], "laws": ev.get("laws") or [],
                "origin": ev.get("origin"), "model": ev.get("model"),
                "has_trace": bool(ev.get("trace") or ev.get("traces") or ev.get("thinking")),
            })
            log(f"step {steps} {elapsed}s seq={ev.get('seq')} {ev.get('role')}/{ev.get('action')} "
                f"phase={ev.get('phase')} topic={ev.get('topic')} refs={len(ev.get('refs') or [])} "
                f"chars={len(ev.get('content') or '')}")
        if not new_events:
            log(f"step {steps} {elapsed}s revision={run.get('revision')} debated={run.get('debated')} waiting={run.get('waiting')}")
        OUT.write_text(json.dumps({
            "case_id": case_id, "run_id": run_id, "steps": steps,
            "elapsed_seconds": round(time.time() - started, 1),
            "revision": run.get("revision"), "debated": run.get("debated"),
            "adaptive": run.get("adaptive"), "max_rounds": run.get("max_rounds"),
            "total_plan": run.get("total"), "event_count": len(events),
            "timeline": timeline, "result": run.get("result"),
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    total = round(time.time() - started, 1)
    log(f"finished steps={steps} elapsed={total}s result={'yes' if run.get('result') else 'no'} "
        f"debated={run.get('debated')} events={len(run.get('events') or [])}")
    # 保存最终完整响应，供后续分析事件、轮数、判决等。
    s, final = c.req("GET", path)
    report = {
        "case_id": case_id, "run_id": run_id, "steps": steps, "elapsed_seconds": total,
        "debated": run.get("debated"), "adaptive": run.get("adaptive"),
        "max_rounds": run.get("max_rounds"), "total_plan": run.get("total"),
        "event_count": len(run.get("events") or []),
        "timeline": timeline, "final": final,
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    log("progress saved")


if __name__ == "__main__":
    main()