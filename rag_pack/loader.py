"""增量语料与版本窗口加载器（仅做只读加载与校验，不修改任何原项目文件）。"""

from __future__ import annotations

import json
from pathlib import Path
import zipfile

PACK_ROOT = Path(__file__).resolve().parents[1]
DELTA_DATA_DIR = PACK_ROOT / "data"
DELTA_LAWS_PATH = DELTA_DATA_DIR / "law_corpus_delta.jsonl"
DELTA_CASES_PATH = DELTA_DATA_DIR / "case_precedents_delta.jsonl"
DELTA_VERSIONS_PATH = DELTA_DATA_DIR / "law_versions_delta.json"
DELTA_BENCHMARK_PATH = DELTA_DATA_DIR / "rag_benchmark_delta.json"
DELTA_MANIFEST_PATH = DELTA_DATA_DIR / "sources_manifest.json"

REQUIRED_LAW_FIELDS = {
    "code",
    "title",
    "number",
    "version",
    "url",
    "domain",
    "keywords",
    "summary",
    "effective_from",
    "authority_level",
    "authority_score",
    "stance",
    "counter_codes",
}
REQUIRED_CASE_FIELDS = {"id", "domain", "case_id", "title", "issue", "rule"}


def parse_jsonl_text(raw: str) -> list[dict]:
    rows: list[dict] = []
    for line_no, line in enumerate(raw.splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            rows.append(json.loads(stripped))
        except json.JSONDecodeError as exc:
            raise ValueError(f"JSONL 第 {line_no} 行解析失败：{exc}") from exc
    return rows


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return parse_jsonl_text(path.read_text(encoding="utf-8"))


def validate_law_row(row: dict) -> None:
    missing = REQUIRED_LAW_FIELDS - row.keys()
    if missing:
        raise ValueError(f"法条条目 {row.get('code', '<unknown>')} 缺少字段：{sorted(missing)}")
    if not isinstance(row["domain"], list) or not row["domain"]:
        raise ValueError(f"法条条目 {row['code']} 的 domain 必须为非空列表")
    if row["stance"] not in {"claim", "defense", "neutral"}:
        raise ValueError(f"法条条目 {row['code']} 的 stance 无效：{row['stance']}")
    if not isinstance(row["counter_codes"], list):
        raise ValueError(f"法条条目 {row['code']} 的 counter_codes 必须为列表")


def validate_case_row(row: dict) -> None:
    missing = REQUIRED_CASE_FIELDS - row.keys()
    if missing:
        raise ValueError(f"类案条目 {row.get('id', '<unknown>')} 缺少字段：{sorted(missing)}")
    if not isinstance(row["domain"], list) or not row["domain"]:
        raise ValueError(f"类案条目 {row['id']} 的 domain 必须为非空列表")


def load_delta_pack() -> dict:
    laws = load_jsonl(DELTA_LAWS_PATH)
    cases = load_jsonl(DELTA_CASES_PATH)
    versions = json.loads(DELTA_VERSIONS_PATH.read_text(encoding="utf-8")) if DELTA_VERSIONS_PATH.exists() else {}
    benchmark = json.loads(DELTA_BENCHMARK_PATH.read_text(encoding="utf-8")) if DELTA_BENCHMARK_PATH.exists() else {}
    manifest = json.loads(DELTA_MANIFEST_PATH.read_text(encoding="utf-8")) if DELTA_MANIFEST_PATH.exists() else {}

    seen_laws: set[str] = set()
    for row in laws:
        validate_law_row(row)
        if row["code"] in seen_laws:
            raise ValueError(f"增量法条重复编号：{row['code']}")
        seen_laws.add(row["code"])

    seen_cases: set[str] = set()
    for row in cases:
        validate_case_row(row)
        if row["id"] in seen_cases:
            raise ValueError(f"增量类案重复编号：{row['id']}")
        seen_cases.add(row["id"])

    return {
        "laws": laws,
        "cases": cases,
        "versions": versions,
        "benchmark": benchmark,
        "manifest": manifest,
    }


def _read_zip_member(zf: zipfile.ZipFile, suffix: str) -> str:
    for name in zf.namelist():
        if name.endswith(suffix):
            return zf.read(name).decode("utf-8")
    raise FileNotFoundError(f"压缩包中未找到 {suffix}")


def load_base_corpus(source: Path) -> dict:
    """只读读取原项目（目录或 .zip）的基线语料，不做任何修改。"""
    source = Path(source)
    if source.is_file() and source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source, "r") as zf:
            laws = parse_jsonl_text(_read_zip_member(zf, "data/law_corpus.jsonl"))
            cases = parse_jsonl_text(_read_zip_member(zf, "data/case_precedents.jsonl"))
            versions = json.loads(_read_zip_member(zf, "data/law_versions.json"))
    elif source.is_dir():
        laws = load_jsonl(source / "data" / "law_corpus.jsonl")
        cases = load_jsonl(source / "data" / "case_precedents.jsonl")
        versions_path = source / "data" / "law_versions.json"
        versions = json.loads(versions_path.read_text(encoding="utf-8")) if versions_path.exists() else {}
    else:
        raise FileNotFoundError(f"未找到有效原项目目录或压缩包：{source}")
    return {"laws": laws, "cases": cases, "versions": versions}


def load_project_dockets(source: Path) -> list[dict]:
    """只读加载原项目内置案卷（examples / casebook / public_cases / practice_cases），用于检索覆盖评估。"""
    source = Path(source)
    dockets: list[dict] = []

    def _read_json(rel: str) -> list:
        if source.is_file() and source.suffix.lower() == ".zip":
            with zipfile.ZipFile(source, "r") as zf:
                return json.loads(_read_zip_member(zf, rel))
        p = source / rel
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []

    for item in _read_json("data/examples.json"):
        dockets.append({"id": f"EX:{item['title']}", "source": "examples", "docket": item})
    for rel, tag in (("data/casebook.json", "casebook"), ("data/public_cases.json", "public"), ("data/practice_cases.json", "practice")):
        for item in _read_json(rel):
            cid = item.get("id") or item.get("key") or item.get("label") or tag
            dockets.append({"id": cid, "source": tag, "docket": item["docket"]})
    return dockets


def merge_versions(base_versions: dict, delta_versions: dict) -> dict:
    merged: dict[str, list[dict]] = {}
    for source_map in (base_versions, delta_versions):
        for title, rows in source_map.items():
            existing = {r["from"]: r for r in merged.get(title, [])}
            for row in rows:
                existing[row["from"]] = dict(row)
            merged[title] = sorted(existing.values(), key=lambda r: r["from"], reverse=True)
    return merged


def merge_corpora(base: dict | None, delta: dict) -> dict:
    base = base or {"laws": [], "cases": [], "versions": {}}
    law_by_code = {row["code"]: dict(row) for row in base.get("laws", [])}
    added_laws = 0
    for row in delta.get("laws", []):
        if row["code"] not in law_by_code:
            law_by_code[row["code"]] = dict(row)
            added_laws += 1

    case_by_id = {row["id"]: dict(row) for row in base.get("cases", [])}
    added_cases = 0
    for row in delta.get("cases", []):
        if row["id"] not in case_by_id:
            case_by_id[row["id"]] = dict(row)
            added_cases += 1

    return {
        "laws": list(law_by_code.values()),
        "cases": list(case_by_id.values()),
        "versions": merge_versions(base.get("versions", {}), delta.get("versions", {})),
        "stats": {
            "base_laws": len(base.get("laws", [])),
            "added_laws": added_laws,
            "total_laws": len(law_by_code),
            "base_cases": len(base.get("cases", [])),
            "added_cases": added_cases,
            "total_cases": len(case_by_id),
        },
    }
