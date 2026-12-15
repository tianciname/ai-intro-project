"""Generate reproducible Python from a fixed set of trusted analysis recipes."""
import csv
import io
import json
import re
import subprocess
import sys


RECIPES = {
    "transfers": """
from decimal import Decimal

groups, included, pending, duplicates = {}, [], [], []
for row in rows:
    if row["id"]:
        groups.setdefault(row["id"], []).append(row)
    else:
        pending.append(row["line"])
for matches in groups.values():
    if len({row["amount"] for row in matches}) > 1:
        pending.extend(row["line"] for row in matches)
    else:
        included.append(matches[0])
        duplicates.extend(row["line"] for row in matches[1:])
result = {"included": included, "pending": sorted(pending), "duplicates": sorted(duplicates),
          "total": str(sum((Decimal(row["amount"]) for row in included), Decimal(0)))}
""",
    "timeline": """
from datetime import date

dated, pending = [], []
for row in rows:
    try:
        day = date.fromisoformat(row["date"])
    except ValueError:
        pending.append(row)
    else:
        dated.append({"date": day.isoformat(), "line": row["line"], "event": row["event"]})
result = {"events": sorted(dated, key=lambda row: (row["date"], row["line"])), "pending": pending}
""",
}


def calculate(kind, content):
    reader = csv.DictReader(io.StringIO(content))
    required = {"id", "amount"} if kind == "transfers" else {"date", "event"}
    if not required <= set(reader.fieldnames or []):
        raise ValueError("CSV 缺少列：" + "、".join(sorted(required)))
    rows = []
    for line, row in enumerate(reader, 2):
        if line > 501:
            raise ValueError("单次分析最多处理 500 条记录。")
        normalized = {key: (row.get(key) or "").strip() for key in required}
        if kind == "transfers":
            amount = normalized["amount"]
            if not re.fullmatch(r"-?[0-9]{1,15}(?:\.[0-9]{1,2})?", amount):
                raise ValueError(f"第 {line} 行金额格式不正确。")
            from decimal import Decimal
            normalized["amount"] = str(Decimal(amount).quantize(Decimal("0.01")))
        rows.append({"line": line, **normalized})
    # Only server-owned source is executable. CSV is serialized as data on stdin.
    source = "import json, sys\nrows = json.load(sys.stdin)\n" + RECIPES[kind]
    source += "\nprint(json.dumps(result, ensure_ascii=True))\n"
    try:
        run = subprocess.run([sys.executable, "-I", "-c", source], input=json.dumps(rows),
                             capture_output=True, text=True, timeout=5, check=True)
        output = json.loads(run.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ValueError("分析执行失败，请核对数据后重试。") from None
    return {"recipe": kind, "code": source, "input": rows, "output": output}
