ALLOWED_ROLES = ("p_lawyer", "d_lawyer")

def build(data, topics, evidence, history):
    groups = []
    for topic, question in topics.items():
        materials = [{k: e[k] for k in ("id", "name", "text")} for e in evidence if topic in e["topics"]]
        groups.append({"topic": topic, "question": question, "materials": materials,
                       "speech_sequences": [e["seq"] for e in history if e.get("topic") == topic],
                       "no_linked_materials": not materials})
    return {"role": data["role"], "issues": groups}

"""整理已提供的庭审数据；不调用模型、不判断证据真实性。"""
import argparse
import json
import sys
from pathlib import Path


def prepare(data):
    if not isinstance(data, dict):
        raise ValueError("输入必须是 JSON 对象")
    topics = data.get("topics")
    if not isinstance(topics, dict) or not topics or any(
        not isinstance(k, str) or not k or not isinstance(v, str) for k, v in topics.items()
    ):
        raise ValueError("topics 必须是非空的争点代码到说明的映射")
    if data.get("role") not in ALLOWED_ROLES:
        raise ValueError("当前角色不适用于本技能")
    evidence = data.get("evidence", [])
    history = data.get("history", [])
    if not isinstance(evidence, list) or not isinstance(history, list):
        raise ValueError("evidence 和 history 必须是数组")
    ids = set()
    for item in evidence:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            raise ValueError("证据必须有非空字符串 id")
        if item["id"] in ids:
            raise ValueError("证据编号重复")
        ids.add(item["id"])
        if not isinstance(item.get("topics"), list) or any(t not in topics for t in item["topics"]):
            raise ValueError("证据的 topics 必须属于允许争点")
        if not all(isinstance(item.get(k), str) for k in ("name", "text")):
            raise ValueError("证据必须包含字符串 name 和 text")
    seqs = set()
    for event in history:
        if not isinstance(event, dict) or type(event.get("seq")) is not int or event["seq"] < 1:
            raise ValueError("历史发言必须有正整数 seq")
        if event["seq"] in seqs:
            raise ValueError("历史发言序号重复")
        seqs.add(event["seq"])
        if event.get("role") not in {"p", "d", "p_lawyer", "d_lawyer", "judge", "clerk", "witness", "expert"}:
            raise ValueError("历史发言角色无效")
        if not isinstance(event.get("content"), str):
            raise ValueError("历史发言必须包含字符串 content")
        if event.get("topic") is not None and event["topic"] not in topics:
            raise ValueError("历史发言的争点不在允许范围")
        refs = event.get("refs", [])
        if not isinstance(refs, list) or any(not isinstance(r, str) or r not in (ids | ({event["role"].upper()} if event["role"] in ("p", "d") else set())) for r in refs):
            raise ValueError("历史发言引用了未登记的证据")
    return build(data, topics, evidence, sorted(history, key=lambda e: e["seq"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="JSON 输入文件；结构见 assets/example-input.json")
    args = parser.parse_args()
    try:
        result = prepare(json.loads(args.input.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, TypeError) as exc:
        print("输入错误：" + str(exc), file=sys.stderr)
        return 2
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
