"""一回合一次提交。真人席位没有自动代答，失败不前移，不在房间里存储模型配置。"""
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic
from typing import Literal
import secrets
import re

from fastapi import APIRouter, HTTPException
from pydantic import Field, ValidationError

from .hearing import simulate, ROLES, URGENCY
from .law import TOPICS
from .provider import Provider, ProviderError, chat, generate
from .rag import EvidenceRetriever, retrieve_for_turn, tokenize
from .schemas import Docket, Input, Evidence

router = APIRouter(prefix="/api")


HumanSeat = Literal["p_lawyer", "d_lawyer", "p", "d"]


class Start(Input):
    docket: Docket
    seat: Literal["p_lawyer", "d_lawyer", "p", "d", "court"] = "p_lawyer"
    seats: list[HumanSeat] = Field(default_factory=list, max_length=4)
    rounds: int = Field(default=2, ge=1, le=4)
    rag: bool = True
    early_stop: bool = True
    swap_order: bool = False
    case_id: str = Field(default="", max_length=40)


class Move(Input):
    revision: int = Field(ge=0)
    speech: str = Field(default="", max_length=3000)
    topic: str = Field(default="", max_length=25)
    reply: int | None = Field(default=None, ge=1)
    refs: list[str] = Field(default_factory=list, max_length=40)
    evidence: list[Evidence] = Field(default_factory=list, max_length=8)
    provider: Provider | None = None


def schedule(rounds, swap_order: bool = False):
    def turn(role, phase, action, instruction):
        return dict(role=role, phase=phase, action=action, instruction=instruction)

    plan = [
        turn("judge","开庭","open","宣布审理范围，提出最需要核对的两项事实，请双方依次说明。不要透露结论。"),
        turn("p","当事人陈述","statement","直接陈述事实、诉求和依据。"),
        turn("d","当事人陈述","statement","回应对方陈述，列明承认与争议的部分。"),
    ]
    for i in range(rounds):
        phase = f"第 {i+1} 轮辩论"
        first_p = (i % 2 == 0) if not swap_order else (i % 2 == 1)
        for s in (("p", "d") if first_p else ("d", "p")):
            plan.append(turn(s+"_lawyer", phase, "debate",
                             f"第 {i+1} 轮。结合上一位发言作实质回应，选择有价值的争点举证、质疑或让步，并提出一个具体问题。"))
        if not i:
            plan.extend([
                turn("judge","法庭询问","ask","依据双方律师实际分歧，向两名当事人提出一个能澄清关键事实的问题。"),
                turn("p","法庭询问","answer","回应法官的具体问题，可说明材料局限或补充证据。"),
                turn("d","法庭询问","answer","回应法官及原告的补充意见，可说明材料局限或补充证据。"),
            ])
    plan.append(turn("judge","归纳与评议","review",
                     "总结真实发生的攻防，说明哪些主张被动摇、哪些疑点仍未回答，列明材料与理由，给出有条件的模拟参考意见。"))
    return plan


STATUS_RANK = {"checked": 0, "pending": 1, "disputed": 2}


def argument_materials(case, issue_key, side, owner_side):
    """按发言立场挑选本方材料：为己方争点举证优先支持方向，质证对方争点优先反驳方向，并优先已核对原件的材料。"""
    items = [e for e in case.evidence if issue_key in e.topics and e.side == side]
    want = "support" if owner_side == side else "against"
    preferred = [e for e in items if e.direction == want] or items
    return sorted(preferred, key=lambda e: STATUS_RANK.get(e.status, 1))


def local_turn(case, step, history, report):
    role, action = step["role"], step["action"]
    fs = report["findings"]
    side = role[0]
    opponent = next((e for e in reversed(history) if e["role"][0] in ("p","d") and e["role"][0]!=side), None)
    last = history[-1]
    questions = [e for e in history if e["role"] == "judge"]
    covered = {e["topic"] for e in history if e["role"] == role}
    ranks = URGENCY
    fs = sorted(fs, key=lambda f:(f["key"] in covered, ranks[f["state"]]))
    focus = fs[0]
    def get_topic(key):
        return next((f for f in fs if f["key"] == key), fs[0])
    reply = last["seq"]
    if action == "open":
        speech = ("现在开庭。本席只归纳卷内材料与双方意见，不代替任何一方举证。请先核对以下问题。"
                  + " ".join(f["question"] for f in fs[:2]) + " 请原告陈述请求和依据。")
    elif action == "statement":
        return dict(content=case.plaintiff if side=="p" else case.defendant,
                    topic=None, refs=[side.upper()], laws=[], reply=reply)
    elif action == "debate":
        if opponent:
            reply = opponent["seq"]
            if opponent["topic"] and (opponent["origin"]=="human" or opponent["topic"] not in covered):
                focus = get_topic(opponent["topic"])
        supporting = argument_materials(case, focus["key"], side, focus["owner"])
        lead = f"对方刚才提到“{opponent['content'][:60].rstrip('。')}”。" if opponent and opponent["origin"]=="human" else ""
        if supporting:
            e = supporting[0]
            lead += f"请看 {e.id}《{e.name}》，“{e.text[:70].rstrip('。')}”。"
        if focus["owner"] == side:
            speech = lead + (f"该材料用于证明{focus['title']}，请对方说明对真实性、关联性及证明范围有无异议？"
                             if supporting else f"我方仍需补强{focus['title']}的依据。"+focus["next"])
        else:
            question = TOPICS[focus["key"]].check
            if "P92" in focus["laws"]:
                question = "请将已提及的借款或收款事实与余额分开核算，后续付款对应哪项往来？"
            speech = lead + question
    elif action == "ask":
        focus = get_topic(last["topic"])
        speech = f"双方在{focus['title']}上还有疑问。"+TOPICS[focus["key"]].check+" 请双方分别说明。"
    elif action == "answer":
        question = questions[-1]
        reply = question["seq"]
        focus = get_topic(question["topic"])
        q = focus["quotes"].get(side)
        speech = (f"关于{focus['title']}，我之前的陈述是“{q}”。" if q else "我目前没有就这一问题补充的陈述。")
        own = [e.id for e in case.evidence if e.side==side and focus["key"] in e.topics]
        if own:
            speech += "请一并核对"+"、".join(own)+"。"
    else:
        speech = report["opinion"]
        unresolved = [f["title"] for f in report["findings"] if f["state"] in ("conflict", "missing", "pending")]
        if unresolved:
            speech += " 尚待核实的争点：" + "、".join(unresolved) + "。请结合原件与举证责任继续核对。"
        human = next((e for e in reversed(history) if e["origin"]=="human"), None)
        if human and human["topic"]:
            focus = get_topic(human["topic"])
            reply = human["seq"]
            speech += f" 对第 {reply} 条发言涉及的{focus['title']}，{focus['reason']}"
    refs = focus["positive"] + focus["negative"]
    if action=="answer":
        refs = own
    return dict(content=speech, topic=focus["key"], refs=refs, laws=focus["laws"] if action!="answer" else [], reply=reply)


def _trace_summary(bundle: dict | None) -> dict | None:
    if not bundle:
        return None
    laws = [{"code": x["code"], "title": f"{x['title']} 第{x['number']}条", "score": x["score"],
             "temporal_status": x.get("temporal_status", "unverified")} for x in bundle.get("laws", [])]
    counter_laws = [{"code": x["code"], "title": f"{x['title']} 第{x['number']}条",
                     "reason": x.get("counter_reason", ""), "temporal_status": x.get("temporal_status", "unverified")}
                    for x in bundle.get("counter_laws", [])]
    chunks = [{"chunk_id": x["chunk_id"], "name": x["name"], "score": x["score"]} for x in bundle.get("evidence_chunks", [])]
    cases = [{"id": x["id"], "title": x["title"], "score": x["score"]} for x in bundle.get("cases", [])]
    warnings = list(bundle.get("temporal_warnings", []))
    if not (laws or counter_laws or chunks or cases):
        return None
    return {"mode": bundle.get("mode", "bm25"), "case_date": bundle.get("case_date", ""),
            "laws": laws, "counter_laws": counter_laws, "temporal_warnings": warnings,
            "chunks": chunks, "cases": cases}


def _debate_novelty(message: dict, role: str, history: list[dict]) -> dict:
    """评估辩论回合是否引入实质新信息（新证据、新法条、新争点或低重复度论述）。"""
    prior = [e for e in history if e["role"].endswith("lawyer")]
    if not prior:
        return {"is_novel": True, "new_refs": list(message.get("refs", [])),
                "new_laws": list(message.get("laws", [])), "similarity": 0.0}
    seen_refs = {r for e in prior for r in e.get("refs", [])}
    seen_laws = {law for e in prior for law in e.get("laws", [])}
    seen_topics_self = {e.get("topic") for e in prior if e["role"] == role and e.get("topic")}

    new_refs = [r for r in message.get("refs", []) if r not in seen_refs]
    new_laws = [law for law in message.get("laws", []) if law not in seen_laws]
    new_topic = bool(message.get("topic") and message["topic"] not in seen_topics_self)

    cur_toks = set(tokenize(message.get("content", "")))
    max_sim = 0.0
    if cur_toks:
        for prev in prior[-4:]:
            prev_toks = set(tokenize(prev.get("content", "")))
            if prev_toks:
                sim = len(cur_toks & prev_toks) / len(cur_toks | prev_toks)
                if sim > max_sim:
                    max_sim = sim

    is_novel = bool(new_refs or new_laws or new_topic or max_sim < 0.55)
    return {
        "is_novel": is_novel,
        "new_refs": new_refs,
        "new_laws": new_laws,
        "new_topic": new_topic,
        "similarity": round(max_sim, 3),
    }


@dataclass
class Room:
    case: Docket
    seat: str
    plan: list
    rag_enabled: bool = True
    early_stop: bool = False
    case_id: str = ""
    human_seats: list[str] = field(default_factory=list)
    id: str = field(default_factory=lambda:secrets.token_urlsafe(24))
    events: list = field(default_factory=list)
    index: int = 0
    touched: float = field(default_factory=monotonic)
    lock: Lock = field(default_factory=Lock)
    final: dict | None = None
    stale_debate_turns: int = 0
    converged: bool = False
    evidence_retriever: EvidenceRetriever = field(default_factory=EvidenceRetriever)

    def __post_init__(self):
        self.case = self.case.model_copy(update={"use_model":False})
        if self.human_seats:
            self.human_seats = list(dict.fromkeys(self.human_seats))
        elif self.seat != "court":
            self.human_seats = [self.seat]
        self.evidence_retriever.add_evidence(self.case.evidence)
        rag_note = "（已开启 RAG 混合检索）" if self.rag_enabled else "（未开启 RAG）"
        seat_note = f"本机热座席位：{'、'.join(ROLES[s] for s in self.human_seats)}。" if len(self.human_seats) > 1 else ""
        self.clerk(f"案卷《{self.case.title}》已登记，庭前材料 {len(self.case.evidence)} 份{rag_note}。{seat_note}按发言顺序记录。","开庭")

    def log(self, role, phase, origin, **message):
        event = dict(seq=len(self.events)+1, phase=phase, role=role, origin=origin,
                     model=origin=="model", **message)
        self.events.append(event)

    def clerk(self, content, phase, refs=None):
        self.log("clerk",phase,"clerk",content=content,topic=None,refs=refs or [],laws=[],reply=None)

    def view(self):
        step = self.plan[self.index] if self.index < len(self.plan) else None
        is_waiting = bool(step and step["role"] in self.human_seats)
        return dict(id=self.id, revision=self.index, total=len(self.plan), next=step, seat=self.seat,
                    seats=list(self.human_seats), active_seat=step["role"] if is_waiting else None,
                    rag=self.rag_enabled, early_stop=self.early_stop, converged=self.converged,
                    waiting=is_waiting, docket=self.case,
                    events=list(self.events), result=self.final)

    def human(self, step, move):
        if not move.speech:
            raise HTTPException(409, "轮到真人发言，请填写发言内容。")
        actor = step["role"]
        side = actor[0]
        if move.reply and move.reply > len(self.events):
            raise HTTPException(422, "回应序号不在本轮记录中。")
        data = self.case.model_dump()
        for ev in move.evidence:
            if ev.side != side:
                raise HTTPException(422, "只能以自己的席位提交材料。")
            data["evidence"].append(ev.model_dump())
        if not set(move.refs) <= {e["id"] for e in data["evidence"]}:
            raise HTTPException(422, "引用的材料没有登记。")
        if step["action"] == "statement":
            data["plaintiff" if side == "p" else "defendant"] = move.speech
        elif step["action"] == "answer":
            key = "plaintiff" if side == "p" else "defendant"
            data[key] += "\n" + move.speech
        else:
            key = side + "_argument"
            data[key] = (data[key]+"\n"+move.speech)[-1200:]
        try:
            candidate = Docket.model_validate(data)
        except ValidationError:
            raise HTTPException(422, "请检查发言总长度、证据编号、争点与材料上限。") from None
        findings = simulate(candidate)["findings"]
        if move.topic and not any(f["key"]==move.topic for f in findings):
            raise HTTPException(422, "所选争点不在本案范围内。")
        reply = move.reply or len(self.events)
        added = [e.id for e in move.evidence]
        refs = list(dict.fromkeys(move.refs + added))
        topic = move.topic
        if not topic:
            linked = {key for ev in candidate.evidence if ev.id in refs for key in ev.topics}
            mentioned = {f["key"] for f in findings if re.search(TOPICS[f["key"]].cues, move.speech)}
            if len(linked) == 1:
                topic = next(iter(linked))
            elif len(mentioned) == 1:
                topic = next(iter(mentioned))
            elif move.reply or step["action"] == "answer":
                topic = self.events[reply - 1]["topic"]
        self.case = candidate
        if added:
            self.evidence_retriever.add_evidence(move.evidence)
            self.clerk(f"{ROLES[actor]}补交了 {len(added)} 份材料，登记为 "+"、".join(added)+"。", step["phase"],added)
        return dict(content=move.speech, reply=reply, topic=topic or None, refs=refs, laws=[])

    def advance(self, move):
        if move.revision != self.index or self.index >= len(self.plan):
            raise HTTPException(409, "该轮已完成，不能重复发言。")
        self.touched=monotonic()
        step = self.plan[self.index]
        role = step["role"]
        if role in self.human_seats:
            message, origin = self.human(step, move), "human"
        else:
            if move.speech or move.evidence:
                raise HTTPException(409, "现在不是你的发言轮次。")
            report = simulate(self.case)
            rag_bundle = None
            if self.rag_enabled:
                rag_bundle = retrieve_for_turn(
                    self.case, step, self.events, report,
                    evidence_retriever=self.evidence_retriever,
                    exclude_case_id=self.case_id,
                )
            if move.provider:
                message, origin = generate(move.provider,step,self.case,self.events,report,rag_bundle=rag_bundle), "model"
                if not message["reply"] and step["action"]!="open":
                    message["reply"] = len(self.events)
            else:
                message, origin = local_turn(self.case,step,self.events,report), "local"
            trace = _trace_summary(rag_bundle)
            if trace:
                message["retrieved"] = trace

        novelty = None
        if step["action"] == "debate":
            novelty = _debate_novelty(message, role, self.events)
            message["novelty"] = novelty

        self.log(role,step["phase"],origin,**message)
        self.index += 1

        # 博弈收敛早停：第 2 轮及之后连续 2 次辩论无实质新信息时，跳过剩余辩论直达评议
        if self.early_stop and novelty is not None and step["phase"] != "第 1 轮辩论":
            if novelty["is_novel"]:
                self.stale_debate_turns = 0
            else:
                self.stale_debate_turns += 1
            remaining_debates = [i for i in range(self.index, len(self.plan)) if self.plan[i]["action"] == "debate"]
            if self.stale_debate_turns >= 2 and remaining_debates:
                review_idx = next((i for i in range(self.index, len(self.plan)) if self.plan[i]["action"] == "review"), len(self.plan))
                self.index = review_idx
                self.converged = True
                self.clerk("连续 2 次辩论发言未引入新证据、新法条或新实质论点，双方观点已趋于收敛，提前进入归纳与评议阶段。", "归纳与评议")

        if self.index == len(self.plan):
            self.clerk(f"已记录 {len(self.events)} 条发言及登记事项，案卷现有 {len(self.case.evidence)} 份材料。记录结束。","归纳与评议")
            r = simulate(self.case)
            for f in r["findings"]:
                relevant = [e for e in self.events if e["topic"]==f["key"]]
                f["moves"] = [e["seq"] for e in relevant]
                challenge = next((e for e in reversed(relevant) if e["role"].endswith("lawyer")
                                  and e["role"][0]!=f["owner"]), None)
                f["check"] = challenge["content"] if challenge else "本轮未单独质证。建议复核　"+TOPICS[f["key"]].check
            r.update(events=list(self.events), model_moves=sum(e["model"] for e in self.events),
                     closing=self.events[-2]["content"], seat=self.seat, seats=list(self.human_seats),
                     rag=self.rag_enabled, converged=self.converged, live=True)
            self.final = r
        return self.view()


rooms: dict[str,Room] = {}
guard = Lock()


@router.post("/provider/test")
def test_provider(provider: Provider):
    try:
        return chat(provider,"只回答 OK。",{"message":"连接测试"},test=True)
    except ProviderError as exc:
        raise HTTPException(502,str(exc)) from None


@router.post("/live")
def start(data: Start):
    human_seats = list(dict.fromkeys(data.seats)) if data.seats else ([] if data.seat == "court" else [data.seat])
    primary_seat = human_seats[0] if human_seats else data.seat
    room = Room(
        data.docket, primary_seat, schedule(data.rounds, swap_order=data.swap_order),
        rag_enabled=data.rag, early_stop=data.early_stop, case_id=data.case_id,
        human_seats=human_seats,
    )
    with guard:
        for key in list(rooms):
            if monotonic()-rooms[key].touched > 7200:
                rooms.pop(key)
        if len(rooms)>=80:
            raise HTTPException(429,"本机等待的庭审过多，请先结束其他庭审。")
        rooms[room.id]=room
    return room.view()


@router.post("/live/{key}")
def advance(key: str, data: Move):
    with guard:
        room=rooms.get(key)
    if not room or monotonic()-room.touched > 7200:
        raise HTTPException(404,"庭审已结束或已过期，请从案卷重新开庭。")
    with room.lock:
        try:
            return room.advance(data)
        except ProviderError as exc:
            raise HTTPException(502,str(exc)) from None


@router.post("/live/{key}/close")
def close(key: str):
    with guard:
        rooms.pop(key,None)
    return {"ok":True}
