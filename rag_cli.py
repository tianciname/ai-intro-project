"""听讼 RAG 增量包统一命令行工具。

支持功能：
- `stats`: 查看增量包规模与合并统计
- `doctor`: 全量健康检查（Schema、编号隔离、对抗图谱闭环、时间版本窗、缓存与环境依赖）
- `evaluate-rag`: 对比基线与增量挂载在原 12 题、新增语料题、口语泛化与精确引文题上的 Recall@k 与 MRR
- `evaluate-cases`: 针对原项目内置真实/教学案卷对比基线与增量包的检索覆盖度与时间效力提醒
- `search`: 离线双路检索（支持条文 + 对抗反驳 + 指导性类案 + 时间效力核验 + 法律重排）
- `cache-info` / `cache-clear`: 查看或清理持久化向量缓存
- `serve` / `evaluate-project` / `test-project`: 零源码修改挂接原项目并启动服务或运行评测/单测
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import socket
import sys
import unittest

from rag_pack import __init__ as _pack_pkg  # noqa: F401
from rag_pack.embed_cache import DEFAULT_CACHE_DIR, EmbeddingCache
from rag_pack.loader import load_base_corpus, load_delta_pack, load_project_dockets, merge_corpora
from rag_pack.overlay import apply_overlay, find_project_dir
from rag_pack.standalone_rag import (
    StandaloneCaseRetriever,
    StandaloneEvidenceRetriever,
    StandaloneLawRetriever,
    evaluate_queries,
    resolve_version_window,
    verify_temporal_validity,
)


def _auto_base_source(explicit: str | None) -> Path | None:
    if explicit:
        return Path(explicit)
    found = find_project_dir()
    if found:
        return found
    zip_candidates = list(Path.cwd().glob("*.zip")) + list(Path(__file__).resolve().parent.glob("*.zip"))
    for z in zip_candidates:
        if "ai-intro-project" in z.name:
            return z
    return None


def _extract_earliest_iso(docket: dict) -> str:
    if docket.get("occurred"):
        return str(docket["occurred"])[:10]
    texts = [docket.get("plaintiff", ""), docket.get("defendant", "")]
    texts.extend(ev.get("text", "") for ev in docket.get("evidence", []))
    dates: list[str] = []
    for txt in texts:
        for y, m, d in re.findall(r"(20\d{2})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})日?", txt):
            try:
                dates.append(f"{int(y):04d}-{int(m):02d}-{int(d):02d}")
            except ValueError:
                pass
    return min(dates) if dates else ""


def cmd_stats(args) -> int:
    delta = load_delta_pack()
    base_source = _auto_base_source(args.base)
    base = load_base_corpus(base_source) if base_source else None
    merged = merge_corpora(base, delta)
    print(
        json.dumps(
            {
                "delta_laws": len(delta["laws"]),
                "delta_cases": len(delta["cases"]),
                "delta_version_sources": sorted(delta["versions"].keys()),
                "merged_stats": merged["stats"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _inspect_cache_dir(cache_dir: Path) -> dict:
    files = sorted(cache_dir.glob("*.json")) if cache_dir.exists() else []
    items = []
    total_entries = 0
    total_bytes = 0
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            entries = len(data) if isinstance(data, dict) else 0
        except (OSError, ValueError):
            entries = 0
        size_bytes = f.stat().st_size
        total_entries += entries
        total_bytes += size_bytes
        items.append({"file": str(f), "name": f.stem, "entries": entries, "size_bytes": size_bytes})
    return {
        "cache_dir": str(cache_dir),
        "namespaces": items,
        "total_entries": total_entries,
        "total_bytes": total_bytes,
    }


def cmd_doctor(args) -> int:
    issues: list[str] = []
    delta = load_delta_pack()
    base_source = _auto_base_source(args.base)
    base = load_base_corpus(base_source) if base_source else None
    merged = merge_corpora(base, delta)

    if base:
        base_codes = {r["code"] for r in base["laws"]}
        delta_codes = {r["code"] for r in delta["laws"]}
        overlap = sorted(base_codes & delta_codes)
        if overlap:
            issues.append(f"法条编号与原项目冲突：{overlap}")
        base_cases = {r["id"] for r in base["cases"]}
        delta_cases = {r["id"] for r in delta["cases"]}
        c_overlap = sorted(base_cases & delta_cases)
        if c_overlap:
            issues.append(f"类案编号与原项目冲突：{c_overlap}")

    all_codes = {r["code"] for r in merged["laws"]}
    for row in delta["laws"]:
        if row["code"].startswith("L") and row["domain"] != ["loan"]:
            issues.append(f"{row['code']} domain 应仅为 ['loan']，实际为 {row['domain']}")
        for target in row.get("counter_codes", []):
            if target not in all_codes:
                issues.append(f"{row['code']} 的 counter_codes 引用不存在的条文：{target}")
        win = resolve_version_window(row["title"], merged["versions"], "2026-10-01")
        if win["status"] == "unknown":
            issues.append(f"{row['code']}（{row['title']}）未匹配到任何版本窗口")

    caps = {}
    for mod in ("jieba", "numpy", "pydantic", "fastapi", "uvicorn"):
        try:
            __import__(mod)
            caps[mod] = True
        except ImportError:
            caps[mod] = False

    report = {
        "ok": not issues,
        "issues": issues,
        "base_source": str(base_source) if base_source else "",
        "stats": merged["stats"],
        "version_sources": sorted(merged["versions"].keys()),
        "embed_cache": _inspect_cache_dir(DEFAULT_CACHE_DIR),
        "capabilities": caps,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if issues else 0


def cmd_evaluate_rag(args) -> int:
    delta = load_delta_pack()
    bench = delta["benchmark"]
    base_queries = bench.get("baseline_queries", [])
    delta_queries = bench.get("delta_queries", [])
    colloquial_queries = bench.get("colloquial_queries", [])
    citation_queries = bench.get("citation_queries", [])
    all_queries = base_queries + delta_queries + colloquial_queries + citation_queries

    base_source = _auto_base_source(args.base)
    if base_source is not None:
        base = load_base_corpus(base_source)
        merged = merge_corpora(base, delta)
        base_ret = StandaloneLawRetriever(base["laws"], expand_synonyms=False)
        base_res = evaluate_queries(base_ret, base_queries, top_k=args.top_k)
        print(f"[基线语料 {len(base['laws'])} 条] 原 {len(base_queries)} 题 -> Recall@{args.top_k}: {base_res['recall_at_k']:.2%} | MRR: {base_res['mrr']:.4f}")
    else:
        merged = merge_corpora(None, delta)
        print("[提示] 未指定原项目目录/压缩包（--base），仅评估增量语料本身。")

    merged_ret = StandaloneLawRetriever(merged["laws"], expand_synonyms=True)
    if base_source is not None:
        merged_base_res = evaluate_queries(merged_ret, base_queries, top_k=args.top_k)
        print(f"[增量挂载 {len(merged['laws'])} 条] 原 {len(base_queries)} 题 -> Recall@{args.top_k}: {merged_base_res['recall_at_k']:.2%} | MRR: {merged_base_res['mrr']:.4f}")
    merged_delta_res = evaluate_queries(merged_ret, delta_queries, top_k=args.top_k)
    print(f"[增量挂载 {len(merged['laws'])} 条] 新增 {len(delta_queries)} 题 -> Recall@{args.top_k}: {merged_delta_res['recall_at_k']:.2%} | MRR: {merged_delta_res['mrr']:.4f}")

    if colloquial_queries:
        no_syn_ret = StandaloneLawRetriever(merged["laws"], expand_synonyms=False)
        no_syn_res = evaluate_queries(no_syn_ret, colloquial_queries, top_k=args.top_k)
        syn_res = evaluate_queries(merged_ret, colloquial_queries, top_k=args.top_k)
        print(f"[口语表达 {len(colloquial_queries)} 题] 关同义扩展 -> Recall@{args.top_k}: {no_syn_res['recall_at_k']:.2%} | MRR: {no_syn_res['mrr']:.4f}")
        print(f"[口语表达 {len(colloquial_queries)} 题] 开同义扩展 -> Recall@{args.top_k}: {syn_res['recall_at_k']:.2%} | MRR: {syn_res['mrr']:.4f}")

    if citation_queries:
        cit_res = evaluate_queries(merged_ret, citation_queries, top_k=args.top_k)
        print(f"[精确引用 {len(citation_queries)} 题] 精确条文直达 -> Recall@{args.top_k}: {cit_res['recall_at_k']:.2%} | MRR: {cit_res['mrr']:.4f}")

    eval_subset = all_queries if base_source else (delta_queries + colloquial_queries + citation_queries)
    merged_all_res = evaluate_queries(merged_ret, eval_subset, top_k=args.top_k)
    print(f"[全量汇总 {merged_all_res['total']} 题] Recall@{args.top_k}: {merged_all_res['recall_at_k']:.2%} | MRR: {merged_all_res['mrr']:.4f}")

    if args.verbose:
        for item in merged_all_res["details"]:
            mark = f"命中 #{item['rank']}" if item["rank"] else "未命中"
            print(f"  [{item['kind']}] {mark} | 期望 {item['expected']} | 召回 {item['top']} | {item['query']}")
    return 0


def cmd_evaluate_cases(args) -> int:
    base_source = _auto_base_source(args.base)
    if base_source is None:
        raise SystemExit("请通过 --base 指定原项目目录或 ai-intro-project-main.zip 路径。")
    delta = load_delta_pack()
    base = load_base_corpus(base_source)
    merged = merge_corpora(base, delta)
    dockets = load_project_dockets(base_source)

    base_law_ret = StandaloneLawRetriever(base["laws"], expand_synonyms=False)
    inc_law_ret = StandaloneLawRetriever(merged["laws"], expand_synonyms=True)
    base_case_ret = StandaloneCaseRetriever(base["cases"], expand_synonyms=False)
    inc_case_ret = StandaloneCaseRetriever(merged["cases"], expand_synonyms=True)

    rows = []
    for item in dockets:
        docket = item["docket"]
        kind = docket.get("kind", "loan")
        case_date = _extract_earliest_iso(docket)
        query = f"{docket.get('title', '')} {docket.get('plaintiff', '')[:240]} {docket.get('defendant', '')[:240]}"
        ev_ret = StandaloneEvidenceRetriever()
        ev_ret.add_evidence(docket.get("evidence", []))
        long_chunks = ev_ret.search(query, top_k=6, only_long=True)

        b_laws = base_law_ret.search(query, kind=kind, top_k=5)
        b_adv = base_law_ret.search_adversarial(query, b_laws, kind=kind, role="judge", top_k=3)
        b_cases = base_case_ret.search(query, kind=kind, exclude_case_id=item["id"], top_k=2)

        i_laws = inc_law_ret.search(query, kind=kind, top_k=5)
        i_adv = inc_law_ret.search_adversarial(query, i_laws, kind=kind, role="judge", top_k=3)
        i_cases = inc_case_ret.search(query, kind=kind, exclude_case_id=item["id"], top_k=2)
        new_codes = [h.doc_id for h in (i_laws + i_adv) if h.doc_id not in {r["code"] for r in base["laws"]}]
        t_warns = sum(
            1
            for h in (i_laws + i_adv)
            if verify_temporal_validity(h.meta, case_date)["temporal_status"] == "retroactivity_check"
        )
        rows.append(
            {
                "id": item["id"],
                "kind": kind,
                "case_date": case_date or "-",
                "long_ev_chunks": len(long_chunks),
                "base_top": [h.doc_id for h in b_laws],
                "base_adv": [h.doc_id for h in b_adv],
                "base_cases": [h.doc_id for h in b_cases],
                "inc_top": [h.doc_id for h in i_laws],
                "inc_adv": [h.doc_id for h in i_adv],
                "inc_cases": [h.doc_id for h in i_cases],
                "new_delta_hits": list(dict.fromkeys(new_codes)),
                "temporal_warnings": t_warns,
            }
        )
    print(json.dumps({"total_dockets": len(rows), "cases": rows}, ensure_ascii=False, indent=2))
    return 0


def cmd_search(args) -> int:
    delta = load_delta_pack()
    base_source = _auto_base_source(args.base)
    base = load_base_corpus(base_source) if base_source else None
    merged = merge_corpora(base, delta)

    law_ret = StandaloneLawRetriever(merged["laws"], expand_synonyms=not args.no_synonyms)
    case_ret = StandaloneCaseRetriever(merged["cases"], expand_synonyms=not args.no_synonyms)
    laws = law_ret.search(args.query, kind=args.kind, top_k=args.top_k)
    counters = law_ret.search_adversarial(args.query, laws, kind=args.kind, role=args.role, top_k=3)
    cases = case_ret.search(args.query, kind=args.kind, top_k=3)

    payload = {
        "corpus_size": merged["stats"],
        "case_date": args.date,
        "laws": [
            {
                "code": h.doc_id,
                "title": h.meta["title"],
                "number": h.meta["number"],
                "score": h.score,
                "summary": h.meta["summary"],
                "version_window": resolve_version_window(h.meta["title"], merged["versions"], args.date),
                **verify_temporal_validity(h.meta, args.date),
            }
            for h in laws
        ],
        "counter_laws": [
            {
                "code": h.doc_id,
                "title": h.meta["title"],
                "number": h.meta["number"],
                "score": h.score,
                "counter_reason": h.meta.get("counter_reason", ""),
                "summary": h.meta["summary"],
                **verify_temporal_validity(h.meta, args.date),
            }
            for h in counters
        ],
        "cases": [
            {"id": h.doc_id, "title": h.meta["title"], "issue": h.meta.get("issue", ""), "score": h.score, "rule": h.meta["rule"]}
            for h in cases
        ],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_serve(args) -> int:
    info = apply_overlay(args.project_dir)
    print(f"[听讼 RAG 增量包] 已零改源码挂载：{json.dumps(info, ensure_ascii=False)}")
    project_dir = Path(info["project_dir"])
    os.chdir(project_dir)

    import threading
    import uvicorn  # type: ignore
    import run as project_run  # type: ignore

    host = "0.0.0.0" if args.lan else args.host
    if (args.lan or args.tunnel) and not os.getenv("COURT_ALLOWED_HOSTS"):
        allowed = ["127.0.0.1", "localhost", "[::1]", socket.gethostname(), *project_run.local_ipv4_addresses()]
        if args.tunnel:
            allowed += [
                "*.lhr.life",
                "*.localhost.run",
                "*.trycloudflare.com",
                "*.pinggy.net",
                "*.pinggy-free.link",
                "*.pinggy.link",
                "*.tunnelmole.net",
                "*.loca.lt",
            ]
        os.environ["COURT_ALLOWED_HOSTS"] = ",".join(dict.fromkeys(item for item in allowed if item))
    if args.lan:
        print(f"本机访问：http://127.0.0.1:{args.port}/", flush=True)
        for address in project_run.local_ipv4_addresses():
            print(f"局域网访问：http://{address}:{args.port}/", flush=True)
    if args.open:
        threading.Thread(target=project_run.open_when_ready, args=(args.port,), daemon=True).start()
    uvicorn.run("court.server:app", host=host, port=args.port, access_log=False)
    return 0


def cmd_evaluate_project(args) -> int:
    info = apply_overlay(args.project_dir)
    print(f"[听讼 RAG 增量包] 挂载统计：{json.dumps(info, ensure_ascii=False)}")
    os.chdir(info["project_dir"])
    import corpus  # type: ignore

    res = corpus.evaluate_rag(top_k=5)
    print(f"原项目 evaluate_rag -> 模式: {res['mode']} | 样本 {res['total']} | Recall@5: {res['recall_at_k']:.2%} | MRR: {res['mrr']:.4f}")
    delta = load_delta_pack()
    from court.rag import get_law_retriever  # type: ignore

    law_ret = get_law_retriever()
    extra_queries = (
        delta["benchmark"].get("delta_queries", [])
        + delta["benchmark"].get("colloquial_queries", [])
        + delta["benchmark"].get("citation_queries", [])
    )
    delta_res = evaluate_queries(law_ret, extra_queries, top_k=5)
    print(f"增量包扩展评测 -> 样本 {delta_res['total']} | Recall@5: {delta_res['recall_at_k']:.2%} | MRR: {delta_res['mrr']:.4f}")
    return 0


def cmd_cache_info(args) -> int:
    cache_dir = Path(args.cache_dir) if args.cache_dir else DEFAULT_CACHE_DIR
    if args.namespace:
        payload = EmbeddingCache(cache_dir=cache_dir, namespace=args.namespace).stats()
    else:
        payload = _inspect_cache_dir(cache_dir)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_cache_clear(args) -> int:
    cache_dir = Path(args.cache_dir) if args.cache_dir else DEFAULT_CACHE_DIR
    if args.namespace:
        cache = EmbeddingCache(cache_dir=cache_dir, namespace=args.namespace)
        removed_entries = cache.clear()
        payload = {"cleared_files": 1 if removed_entries else 0, "cleared_entries": removed_entries, **cache.stats()}
    else:
        files = sorted(cache_dir.glob("*.json")) if cache_dir.exists() else []
        cleared_entries = 0
        for f in files:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                cleared_entries += len(data) if isinstance(data, dict) else 0
            except (OSError, ValueError):
                pass
            f.unlink(missing_ok=True)
        payload = {"cache_dir": str(cache_dir), "cleared_files": len(files), "cleared_entries": cleared_entries}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_test_project(args) -> int:
    info = apply_overlay(args.project_dir)
    print(f"[听讼 RAG 增量包] 在挂载增量包下运行原项目测试：{info['project_dir']}")
    project_dir = Path(info["project_dir"])
    os.chdir(project_dir)
    suite = unittest.defaultTestLoader.discover(str(project_dir / "tests"), pattern=args.pattern)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="听讼 · 非侵入式 RAG 增量包工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_stats = sub.add_parser("stats", help="查看增量包统计与合并规模")
    p_stats.add_argument("--base", help="可选：原项目目录或 ai-intro-project-main.zip 路径")
    p_stats.set_defaults(func=cmd_stats)

    p_doc = sub.add_parser("doctor", help="检查增量包 Schema、编号隔离、对抗闭环与版本窗口健康状态")
    p_doc.add_argument("--base", help="可选：原项目目录或 ai-intro-project-main.zip 路径")
    p_doc.set_defaults(func=cmd_doctor)

    p_eval = sub.add_parser("evaluate-rag", help="离线对比基线语料与增量挂载后的检索 Recall@k 与 MRR")
    p_eval.add_argument("--base", help="可选：原项目目录或 ai-intro-project-main.zip 路径")
    p_eval.add_argument("--top-k", type=int, default=5)
    p_eval.add_argument("--verbose", action="store_true")
    p_eval.set_defaults(func=cmd_evaluate_rag)

    p_cases = sub.add_parser("evaluate-cases", help="在原项目真实/教学案卷上对比增量前后的检索覆盖度")
    p_cases.add_argument("--base", help="原项目目录或 ai-intro-project-main.zip 路径")
    p_cases.set_defaults(func=cmd_evaluate_cases)

    p_search = sub.add_parser("search", help="执行双路法条与类案检索（支持时间效力核验）")
    p_search.add_argument("query", help="检索问题或案情关键词")
    p_search.add_argument("--base", help="可选：原项目目录或 ai-intro-project-main.zip 路径")
    p_search.add_argument("--kind", choices=["loan", "copyright", "general"], default="general")
    p_search.add_argument("--role", choices=["judge", "p_lawyer", "d_lawyer"], default="judge")
    p_search.add_argument("--date", default="", help="可选：案发日期 YYYY-MM-DD")
    p_search.add_argument("--top-k", type=int, default=5)
    p_search.add_argument("--no-synonyms", action="store_true", help="关闭口语同义词扩展")
    p_search.set_defaults(func=cmd_search)

    p_cinfo = sub.add_parser("cache-info", help="查看持久化向量缓存统计信息")
    p_cinfo.add_argument("--cache-dir", help="可选：自定义缓存目录")
    p_cinfo.add_argument("--namespace", help="可选：仅查看指定命名空间缓存")
    p_cinfo.set_defaults(func=cmd_cache_info)

    p_cclear = sub.add_parser("cache-clear", help="清理持久化向量缓存")
    p_cclear.add_argument("--cache-dir", help="可选：自定义缓存目录")
    p_cclear.add_argument("--namespace", help="可选：仅清理指定命名空间缓存")
    p_cclear.set_defaults(func=cmd_cache_clear)

    p_serve = sub.add_parser("serve", help="零修改挂接原项目并启动听讼 Web 服务")
    p_serve.add_argument("--project-dir", help="原项目根目录（含 court/rag.py）")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--lan", action="store_true")
    p_serve.add_argument("--tunnel", action="store_true")
    p_serve.add_argument("--open", action="store_true")
    p_serve.set_defaults(func=cmd_serve)

    p_eproj = sub.add_parser("evaluate-project", help="零修改挂接原项目并运行原项目 evaluate_rag 与扩展评测")
    p_eproj.add_argument("--project-dir", help="原项目根目录")
    p_eproj.set_defaults(func=cmd_evaluate_project)

    p_tproj = sub.add_parser("test-project", help="零修改挂接原项目并运行原项目 unittest")
    p_tproj.add_argument("--project-dir", help="原项目根目录")
    p_tproj.add_argument("--pattern", default="test_rag.py")
    p_tproj.set_defaults(func=cmd_test_project)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
