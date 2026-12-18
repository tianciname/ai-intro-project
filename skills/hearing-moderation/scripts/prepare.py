"""整理角色可见输入或检查已有笔录；不联网、不生成发言、不修改案卷。"""
import argparse
import json
import sys
from pathlib import Path


ROLES = ("judge",)
ACTIONS = ("open", "ask", "supplement")

def build(data, topics, evidence, history):
    def public_event(e):
        return {k: e.get(k) for k in ("seq", "role", "content", "topic", "refs")}
    groups = [{"topic": code, "question": question,
               "evidence_ids": [e["id"] for e in evidence if code in e["topics"]],
               "public_speeches": [public_event(e) for e in history if e.get("topic") == code and e["role"] != "clerk"]}
              for code, question in topics.items()]
    lawyers = [e for e in history if e["role"] in ("p_lawyer", "d_lawyer")]
    return {"role": "judge", "action": data["action"], "issues": groups,
            "latest_lawyer_speech": public_event(lawyers[-1]) if lawyers else None}


def prepare(data):
    if not isinstance(data, dict) or data.get("role") not in ROLES or data.get("action") not in ACTIONS:
        raise ValueError("当前 role 或 action 不适用于本技能")
    topics = data.get("topics")
    if not isinstance(topics, dict) or not topics or any(not isinstance(k, str) or not k or not isinstance(v, str) for k, v in topics.items()):
        raise ValueError("topics 必须是非空的争点代码到说明的映射")
    evidence, history, laws = data.get("evidence", []), data.get("history", []), data.get("laws", {})
    if not isinstance(evidence, list) or not isinstance(history, list) or not isinstance(laws, dict):
        raise ValueError("evidence/history 必须是数组，laws 必须是映射")
    ids = set()
    for ev in evidence:
        if not isinstance(ev, dict) or not isinstance(ev.get("id"), str) or not ev["id"] or ev["id"] in ids:
            raise ValueError("证据 id 缺失或重复")
        ids.add(ev["id"])
        if not all(isinstance(ev.get(k), str) for k in ("name", "text")) or ev.get("side") not in ("p", "d"):
            raise ValueError("证据需要 name/text 字符串和 p/d 提交方")
        if not isinstance(ev.get("topics"), list) or any(t not in topics for t in ev["topics"]):
            raise ValueError("证据关联了未知争点")
    seen = set()
    last = 0
    for event in history:
        if not isinstance(event, dict) or type(event.get("seq")) is not int or event["seq"] <= last:
            raise ValueError("发言序号必须是递增正整数，不得重复或重排")
        seq, role = event["seq"], event.get("role")
        if role not in ("p", "d", "p_lawyer", "d_lawyer", "judge", "clerk", "witness", "expert") or not isinstance(event.get("content"), str):
            raise ValueError("发言角色或内容无效")
        if event.get("topic") is not None and event["topic"] not in topics:
            raise ValueError("发言争点不存在")
        refs, codes = event.get("refs", []), event.get("laws", [])
        allowed_refs = ids | ({role.upper()} if role in ("p", "d") else set())
        if not isinstance(refs, list) or any(not isinstance(r, str) or r not in allowed_refs for r in refs):
            raise ValueError("发言引用未登记证据或使用不匹配的陈述标签")
        if not isinstance(codes, list) or any(not isinstance(c, str) or c not in laws for c in codes):
            raise ValueError("发言引用未知法条")
        reply = event.get("reply")
        if reply is not None and (type(reply) is not int or reply not in seen):
            raise ValueError("reply 必须引用此前已存在的发言")
        seen.add(seq)
        last = seq
    return build(data, topics, evidence, history)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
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
