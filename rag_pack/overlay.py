"""非侵入式运行时挂载器：在内存中将 RAG 增量包并入原项目，绝不改动原项目任何文件。"""

from __future__ import annotations

import importlib.abc
import os
from pathlib import Path
import re
import sys

from .embed_cache import DEFAULT_CACHE_DIR, wrap_embedder_with_cache
from .loader import PACK_ROOT, load_delta_pack, merge_versions
from .reranker import TITLE_ALIASES, cn_to_int, expand_legal_query, rerank_law_hits
from .standalone_rag import Hit as StandaloneHit, tokenize as standalone_tokenize


def find_project_dir(explicit: str | Path | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_dir = os.getenv("TINGSONG_PROJECT_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    cwd = Path.cwd()
    candidates.extend([
        cwd,
        cwd / "ai-intro-project-main",
        cwd.parent / "ai-intro-project-main",
        PACK_ROOT / "ai-intro-project-main",
        PACK_ROOT.parent / "ai-intro-project-main",
    ])
    for cand in candidates:
        resolved = cand.resolve()
        if (resolved / "court" / "rag.py").is_file() and (resolved / "court" / "law.py").is_file():
            return resolved
    return None


def _patch_law_module(law_mod, delta: dict) -> int:
    if getattr(law_mod, "_tingsong_delta_applied", False):
        return 0
    base_sources = dict(law_mod._sources())
    merged_sources = merge_versions(base_sources, delta.get("versions", {}))

    def _merged_sources():
        return merged_sources

    _merged_sources.cache_clear = lambda: None  # type: ignore[attr-defined]
    law_mod._sources = _merged_sources

    def _longest_source_of(entry):
        title = entry.get("source") or entry["title"]
        sources = law_mod._sources()
        if title in sources:
            return title
        best = None
        best_len = -1
        for name in sources:
            for alias in {name, name.replace("司法解释", "")}:
                if alias and (alias == title or alias in title or title in alias):
                    if len(alias) > best_len:
                        best = name
                        best_len = len(alias)
        return best if best is not None else title

    law_mod.source_of = _longest_source_of

    added = 0
    for row in delta.get("laws", []):
        code = row["code"]
        if code in law_mod.LAWS:
            continue
        law_mod.LAWS[code] = dict(
            title=row["title"],
            source=row["title"],
            number=row["number"],
            version=row["version"],
            url=row["url"],
            summary=row["summary"],
            keywords=row.get("keywords", ""),
            domain=row.get("domain", []),
        )
        added += 1

    law_mod._tingsong_delta_applied = True
    return added


def _patch_rag_module(rag_mod, delta: dict) -> tuple[int, int]:
    if getattr(rag_mod, "_tingsong_delta_applied", False):
        return 0, 0

    delta_laws = delta.get("laws", [])
    delta_cases = delta.get("cases", [])

    def _append_delta_laws(retriever) -> int:
        docs = []
        added = 0
        for row in delta_laws:
            code = row["code"]
            if code in retriever.records:
                continue
            retriever.records[code] = row
            text = f"{row['title']} 第{row['number']}条 {row.get('keywords', '')} {row['summary']}"
            docs.append(rag_mod.Document(doc_id=code, text=text, meta=row))
            added += 1
        if docs:
            retriever.index.add_documents(docs)
            retriever._cache.clear()
        return added

    def _append_delta_cases(retriever) -> int:
        existing_ids = {d.doc_id for d in retriever.index.bm25.docs}
        docs = []
        added = 0
        for row in delta_cases:
            cid = row["id"]
            if cid in existing_ids:
                continue
            existing_ids.add(cid)
            text = f"{row['title']} {row.get('issue', '')} {row['rule']}"
            docs.append(rag_mod.Document(doc_id=cid, text=text, meta=row))
            added += 1
        if docs:
            retriever.index.add_documents(docs)
        return added

    orig_law_init = rag_mod.LawRetriever.__init__
    orig_law_search = rag_mod.LawRetriever.search
    orig_law_adv = rag_mod.LawRetriever.search_adversarial
    orig_case_init = rag_mod.CaseRetriever.__init__
    orig_case_search = rag_mod.CaseRetriever.search

    def _patched_law_init(self, path=rag_mod.LAW_CORPUS_PATH, embed_fn=None):
        orig_law_init(self, path=path, embed_fn=embed_fn)
        if Path(path).resolve() == rag_mod.LAW_CORPUS_PATH.resolve():
            _append_delta_laws(self)

    def _patched_law_search(self, query: str, kind: str = "general", top_k: int = 5):
        eff_query = expand_legal_query(query)
        pool_k = max(top_k * 4, 24)
        raw_hits = orig_law_search(self, eff_query, kind=kind, top_k=pool_k)
        tok_fn = getattr(rag_mod, "tokenize", standalone_tokenize)
        hit_cls = getattr(rag_mod, "Hit", StandaloneHit)
        return rerank_law_hits(
            eff_query,
            raw_hits,
            self.records,
            tok_fn,
            kind=kind,
            top_k=top_k,
            hit_factory=hit_cls,
        )

    def _patched_law_adv(self, query: str, primary_hits, kind: str = "general", role: str = "judge", top_k: int = 3):
        return orig_law_adv(self, expand_legal_query(query), primary_hits, kind=kind, role=role, top_k=top_k)

    def _patched_case_init(self, path=rag_mod.PRECEDENT_CORPUS_PATH, embed_fn=None):
        orig_case_init(self, path=path, embed_fn=embed_fn)
        if Path(path).resolve() == rag_mod.PRECEDENT_CORPUS_PATH.resolve():
            _append_delta_cases(self)

    def _patched_case_search(self, query: str, kind: str = "general", exclude_case_id: str = "", top_k: int = 2):
        return orig_case_search(self, expand_legal_query(query), kind=kind, exclude_case_id=exclude_case_id, top_k=top_k)

    rag_mod.LawRetriever.__init__ = _patched_law_init
    rag_mod.LawRetriever.search = _patched_law_search
    rag_mod.LawRetriever.search_adversarial = _patched_law_adv
    rag_mod.CaseRetriever.__init__ = _patched_case_init
    rag_mod.CaseRetriever.search = _patched_case_search

    if hasattr(rag_mod, "make_openai_embedder"):
        orig_make_embedder = rag_mod.make_openai_embedder

        def _cached_make_openai_embedder(base_url: str, model: str, api_key: str = "", timeout: int = 20):
            fn = orig_make_embedder(base_url, model, api_key=api_key, timeout=timeout)
            cache_dir = os.getenv("TINGSONG_EMBED_CACHE_DIR", "").strip() or DEFAULT_CACHE_DIR
            return wrap_embedder_with_cache(
                fn,
                namespace=f"openai_{model.strip()}",
                cache_dir=cache_dir,
            )

        rag_mod.make_openai_embedder = _cached_make_openai_embedder

    added_laws = 0
    added_cases = 0
    if rag_mod._DEFAULT_LAW_RETRIEVER is not None:
        added_laws = _append_delta_laws(rag_mod._DEFAULT_LAW_RETRIEVER)
    if rag_mod._DEFAULT_CASE_RETRIEVER is not None:
        added_cases = _append_delta_cases(rag_mod._DEFAULT_CASE_RETRIEVER)

    rag_mod._tingsong_delta_applied = True
    return added_laws, added_cases


def _patch_provider_module(provider_mod, law_mod) -> None:
    if getattr(provider_mod, "_tingsong_delta_applied", False):
        return

    def _dynamic_naturalize_text(value, materials):
        if not isinstance(value, str):
            return value
        text = provider_mod.plain_outcomes(value)
        codes = sorted(law_mod.LAWS.keys(), key=len, reverse=True)
        code_alt = "|".join(re.escape(c) for c in codes)
        pattern_parts = [r"E\d+"]
        if code_alt:
            pattern_parts.insert(0, code_alt)
        full_pat = "|".join(pattern_parts)

        def replace(match):
            return provider_mod.display_code(match.group(1), materials) or match.group(0)

        text = re.sub(rf"《\s*({full_pat})\s*》", replace, text)
        return re.sub(rf"(?<![A-Za-z0-9])({full_pat})(?![0-9A-Za-z])", replace, text)

    provider_mod.naturalize_text = _dynamic_naturalize_text

    if hasattr(provider_mod, "infer_citations"):
        orig_infer = provider_mod.infer_citations

        def _enhanced_infer_citations(text, ctx, materials):
            refs, laws = orig_infer(text, ctx, materials)
            for code in ctx.get("条文") or {}:
                if code in laws:
                    continue
                entry = law_mod.LAWS.get(code)
                if not entry:
                    continue
                title = str(entry.get("title", "")).strip("《》")
                number_str = str(entry.get("number", ""))
                if not (title and number_str and number_str.isdigit()):
                    continue
                target_num = int(number_str)
                aliases = TITLE_ALIASES.get(title, (title,))
                if not any(alias in text for alias in aliases):
                    continue
                if re.search(r"第\s*" + re.escape(number_str) + r"\s*条", text):
                    laws.append(code)
                    continue
                for m in re.finditer(r"第\s*([零〇一二两三四五六七八九十百千]+)\s*条", text):
                    if cn_to_int(m.group(1)) == target_num:
                        laws.append(code)
                        break
            return refs, laws

        provider_mod.infer_citations = _enhanced_infer_citations

    if hasattr(provider_mod, "_turn_event"):
        orig_turn_event = provider_mod._turn_event
        delta_code_re = re.compile(r"(?<![A-Za-z0-9])(?:HT|SJ|ZZ|NW|MM|MS|DB|DZ)\d+(?![0-9A-Za-z])")

        def _wrapped_turn_event(raw, ctx, history, require_verdict, reasoning, code_steps):
            event = orig_turn_event(raw, ctx, history, require_verdict, reasoning, code_steps)
            speech = raw.get("speech") if isinstance(raw, dict) else ""
            if isinstance(speech, str) and speech:
                valid = set(ctx.get("条文") or {})
                hallucinated = sorted(set(delta_code_re.findall(speech)) - valid)
                if hallucinated:
                    raise provider_mod.ProviderError(f"模型引用了案卷外的法条（{'、'.join(hallucinated[:8])}），已拦截。可重试。")
            return event

        provider_mod._turn_event = _wrapped_turn_event

    provider_mod._tingsong_delta_applied = True


class _OverlayImportFinder(importlib.abc.MetaPathFinder):
    """捕获后续才导入的 court.law / court.rag / court.provider，并在加载后完成内存挂接。"""

    TARGETS = {"court.law", "court.rag", "court.provider"}

    def __init__(self) -> None:
        self._guard = False

    def find_spec(self, fullname, path, target=None):
        if self._guard or fullname not in self.TARGETS:
            return None
        self._guard = True
        try:
            for finder in sys.meta_path:
                if isinstance(finder, _OverlayImportFinder):
                    continue
                spec = finder.find_spec(fullname, path, target)
                if spec is not None and spec.loader is not None:
                    orig_exec = spec.loader.exec_module

                    def _wrapped_exec(module, _orig=orig_exec, _name=fullname):
                        _orig(module)
                        delta = load_delta_pack()
                        if _name == "court.law":
                            _patch_law_module(module, delta)
                        elif _name == "court.rag":
                            if "court.law" in sys.modules:
                                _patch_law_module(sys.modules["court.law"], delta)
                            _patch_rag_module(module, delta)
                        elif _name == "court.provider":
                            import court.law as law_mod  # type: ignore

                            _patch_law_module(law_mod, delta)
                            _patch_provider_module(module, law_mod)

                    spec.loader.exec_module = _wrapped_exec  # type: ignore[assignment]
                    return spec
            return None
        finally:
            self._guard = False


def install_import_hook() -> None:
    if not any(isinstance(f, _OverlayImportFinder) for f in sys.meta_path):
        sys.meta_path.insert(0, _OverlayImportFinder())


def apply_overlay(project_dir: str | Path | None = None, *, in_process: bool = False) -> dict:
    """将增量 RAG 数据集动态挂载到当前 Python 进程中的 court 模块。"""
    if not in_process:
        target = find_project_dir(project_dir)
        if target is None:
            raise FileNotFoundError("未找到原项目目录（需包含 court/rag.py 与 court/law.py）。请通过 --project-dir 或 TINGSONG_PROJECT_DIR 指定。")
        if str(target) not in sys.path:
            sys.path.insert(0, str(target))
    else:
        target = find_project_dir(project_dir)

    install_import_hook()
    delta = load_delta_pack()
    import court.law as law_mod  # type: ignore
    import court.rag as rag_mod  # type: ignore

    added_to_laws = _patch_law_module(law_mod, delta)
    _patch_rag_module(rag_mod, delta)
    law_ret = rag_mod.get_law_retriever()
    case_ret = rag_mod.get_case_retriever()

    if "court.provider" in sys.modules:
        _patch_provider_module(sys.modules["court.provider"], law_mod)

    return {
        "project_dir": str(target) if target else "",
        "added_laws_to_table": added_to_laws,
        "total_laws_table": len(law_mod.LAWS),
        "total_law_corpus": len(law_ret.records),
        "total_case_precedents": len(case_ret.index.bm25.docs),
        "version_sources": sorted(law_mod._sources().keys()),
    }
