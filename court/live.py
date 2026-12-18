"""一回合一次提交。真人席位没有自动代答，失败不前移，不在房间里存储模型配置。"""
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic
from typing import Literal
import secrets
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, ValidationError

from . import prompts
from .accounts import current_user
from .agent_tools import build_tool_steps
from .limits import hit
from .hearing import simulate, ROLES
from .law import TOPICS
from .provider import Provider, ProviderError, chat, generate, summarize_stages, OUTCOME_CN
from .moderation import close_repeated_focus, completed_debates, decide
from .rag import EvidenceRetriever, retrieve_for_turn, tokenize
from .schemas import Docket, Input, Evidence
from .skill_tools import check_record
from .evidence_policy import public_case, role_case, usable

router = APIRouter(prefix="/api")

HUMAN_ROLES = ("p_lawyer", "d_lawyer", "p", "d", "judge", "witness", "expert")
HumanSeat = Literal["p_lawyer", "d_lawyer", "p", "d", "judge", "witness", "expert"]


class Start(Input):
    docket: Docket
    seat: Literal["p_lawyer", "d_lawyer", "p", "d", "judge", "witness", "expert", "court"] = "p_lawyer"
    seats: list[HumanSeat] = Field(default_factory=list, max_length=1)
    rounds: int = Field(default=2, ge=1, le=4)
    rag: bool = True
    early_stop: bool = True
    swap_order: bool = False
    web_search: bool = False
    case_id: str = Field(default="", max_length=40)


class Move(Input):
    revision: int = Field(ge=0)
    speech: str = Field(default="", max_length=3000)
    topic: str = Field(default="", max_length=25)
    reply: int | None = Field(default=None, ge=1)
    refs: list[str] = Field(default_factory=list, max_length=40)
    evidence: list[Evidence] = Field(default_factory=list, max_length=8)
    provider: Provider | None = None


def schedule(rounds, source_roles=(), swap_order=False):
    """回合编排已外置到 data/roles.json，这里只保留调用入口。"""
    return prompts.schedule(rounds, source_roles, swap_order=swap_order)


def split_points(text, limit=5):
    """把一段发言拆成便于阅读的短句；模型返回 points 时优先使用模型的。"""
    chunks = [re.sub(r"^\s*(?:[-*·]|\d+[.、)])\s*", "", item).strip()
              for item in re.split(r"(?<=[。；！？])|\n+", text or "")]
    chunks = [item for item in chunks if item]
    if not chunks:
        return []
    if len(chunks) > limit:
        size = (len(chunks) + limit - 1) // limit
        chunks = ["".join(chunks[index:index + size]) for index in range(0, len(chunks), size)]
    return chunks[:limit]

def local_turn(case, step, history, report):
    role, action = step["role"], step["action"]
    fs = report["findings"]
    side = role[0]
    opponent = next((e for e in reversed(history) if e["role"][0] in ("p","d") and e["role"][0]!=side), None)
    last = history[-1]
    questions = [e for e in history if e["role"] == "judge" and not e.get("procedural")]
    covered = {e["topic"] for e in history if e["role"] == role}
    ranks = {"conflict":0,"pending":1,"missing":2,"covered":3,"idle":4}
    fs = sorted(fs, key=lambda f:(f["key"] in covered, ranks[f["state"]]))
    focus = fs[0]
    def get_topic(key):
        return next((f for f in fs if f["key"] == key), fs[0])
    reply = last["seq"]
    if action == "open":
        speech = "现在开庭。请先核对以下问题。" + " ".join(f["question"] for f in fs[:2]) + " 请原告陈述请求和依据。"
    elif action == "statement":
        return dict(content=case.plaintiff if side=="p" else case.defendant,
                    topic=None, refs=[side.upper()], laws=[], reply=reply)
    elif action == "debate":
        if opponent:
            reply = opponent["seq"]
            if opponent["topic"] and (opponent["origin"]=="human" or opponent["topic"] not in covered):
                focus = get_topic(opponent["topic"])
        if step.get("focus"):
            focus = get_topic(step["focus"])
        supporting = [e for e in case.evidence if focus["key"] in e.topics and e.side == side]
        lead = f"对方刚才提到“{opponent['content'][:60].rstrip('。')}”。" if opponent and opponent["origin"]=="human" else ""
        if supporting:
            e = supporting[0]
            lead += f"请看 {e.id}《{e.name}》，“{e.text[:70].rstrip('。')}”。"
        if focus["owner"] == side:
            speech = lead + (f"请对方具体说明对{focus['title']}的异议，是针对来源还是证明范围？"
                             if supporting else f"我方仍需补强{focus['title']}的依据。"+focus["next"])
        else:
            question = TOPICS[focus["key"]].check
            if "P92" in focus["laws"]:
                question = "请将已提及的借款或收款事实与余额分开核算，后续付款对应哪项往来？"
            speech = lead + question
    elif action == "ask":
        focus = get_topic(last["topic"])
        speech = f"双方在{focus['title']}上还有疑问。"+TOPICS[focus["key"]].check+" 请双方分别说明。"
    elif action == "source_review":
        items = [e for e in case.evidence if e.category == role]
        excerpt = " ".join(f"{e.id}《{e.name}》记载：“{e.text[:240]}”" for e in items[:3])
        speech = (excerpt + "。材料未交代的情况需要另行核实。") if items else "这次推演未提交该类材料。"
        return dict(content=speech, topic=None, refs=[e.id for e in items[:3]], laws=[], reply=reply)
    elif action == "present":
        own = [e for e in case.evidence if e.side == side]
        if own:
            speech = "我方举证：" + "；".join(
                f"{e.id}《{e.name}》，来源为{e.source or '卷内材料'}，证明{TOPICS[e.topics[0]].title if e.topics else '本案事实'}"
                for e in own[:4]) + "。请对方质证。"
        else:
            speech = "我方目前没有已登记的证据，相关事实以陈述为准。"
        return dict(content=speech, topic=(own[0].topics[0] if own and own[0].topics else None),
                    refs=[e.id for e in own], laws=[], reply=reply)
    elif action == "challenge":
        other = [e for e in case.evidence if e.side != side]
        if other:
            speech = "对对方证据逐项质证：" + "；".join(
                f"{e.id}《{e.name}》，{('已核对原件' if e.status == 'checked' else '尚未核对原件')}，"
                f"{'认可其真实性，但对证明目的有异议' if e.status == 'checked' else '不认可其单独证明待证事实'}"
                for e in other[:4]) + "。"
        else:
            speech = "对方目前没有已登记的证据，无需质证。"
        return dict(content=speech, topic=(other[0].topics[0] if other and other[0].topics else None),
                    refs=[e.id for e in other], laws=[], reply=reply)
    elif action == "supplement":
        requests = []
        for item in history:
            if item["role"][0] not in ("p", "d") or item.get("procedural"):
                continue
            for sentence in split_points(item.get("content", ""), 8):
                if re.search(r"申请补充|申请提交|庭后.{0,8}(提交|提供|补交)|补充证据|补充提交", sentence):
                    requests.append((item["role"], sentence))
        requests = requests[-2:]
        if requests:
            who = "、".join(dict.fromkeys("原告" if role == "p" else "被告" for role, _ in requests))
            ask = "；".join(sentence[:60] for _, sentence in requests)
            points = [f"本庭已收到{who}的庭后补充证据申请：{ask}。",
                      f"准许{who}在庭后三日内向书记员提交，并书面说明证据来源、形成时间和证明目的；逾期未提交的，视为没有该证据。",
                      "补充材料到卷后，本庭将副本送达对方，并在三日内组织书面质证；未经质证的材料不进入评议。",
                      "双方现在还有无新的辩论意见？没有则进入最后陈述。"]
            speech = "".join(points)
        else:
            points = ["双方均未提出庭后补充证据申请。",
                      "如庭后确需提交新证据，应在三日内书面说明理由；是否准许由本庭另行审查。",
                      "双方现在还有无新的辩论意见？没有则进入最后陈述。"]
            speech = "".join(points)
        return dict(content=speech, topic=None, refs=[], laws=[], reply=reply, points=points)
    elif action == "answer":
        question = questions[-1]
        reply = question["seq"]
        focus = get_topic(question["topic"])
        q = focus["quotes"].get(side)
        speech = (f"关于{focus['title']}，我之前的陈述是“{q}”。" if q else "我目前没有就这一问题补充的陈述。")
        own = [e.id for e in case.evidence if e.side==side and focus["key"] in e.topics]
        if own:
            speech += "请一并核对"+"、".join(own)+"。"
    elif action == "final":
        speech = ("最后陈述：我方坚持全部诉讼请求，请依法支持。" if side == "p"
                  else "最后陈述：请求驳回原告的诉讼请求。")
        speech += f"就{focus['title']}，我方以卷内已登记材料为准，未提交的部分请按举证责任处理。"
    else:
        speech = report["opinion"]
        human = next((e for e in reversed(history) if e["origin"]=="human"), None)
        if human and human["topic"]:
            focus = get_topic(human["topic"])
            reply = human["seq"]
            speech += f" 对第 {reply} 条发言涉及的{focus['title']}，{focus['reason']}"
    refs = focus["positive"] + focus["negative"]
    if action=="answer":
        refs = own
    return dict(content=speech, topic=focus["key"], refs=refs,
                laws=[] if action in {"answer", "final"} else focus["laws"], reply=reply)


def _trace_summary(bundle):
    """只保留可追溯的编号与评分，避免把整段条文和片段塞进每条事件。"""
    if not bundle:
        return None
    laws = [{"code": x["code"], "title": f"{x['title']} 第{x['number']}条", "score": x.get("score", 0),
             "temporal_status": x.get("temporal_status", "unverified")} for x in bundle.get("laws", [])]
    counter_laws = [{"code": x["code"], "title": f"{x['title']} 第{x['number']}条",
                     "reason": x.get("counter_reason", ""),
                     "temporal_status": x.get("temporal_status", "unverified")}
                    for x in bundle.get("counter_laws", [])]
    chunks = [{"chunk_id": x["chunk_id"], "name": x["name"], "score": x.get("score", 0)}
              for x in bundle.get("evidence_chunks", [])]
    cases = [{"id": x["id"], "title": x["title"], "score": x.get("score", 0)} for x in bundle.get("cases", [])]
    if not (laws or counter_laws or chunks or cases):
        return None
    return {"mode": bundle.get("mode", "bm25"), "case_date": bundle.get("case_date", ""),
            "cache_hit": bool(bundle.get("cache_hit")),
            "laws": laws, "counter_laws": counter_laws,
            "temporal_warnings": list(bundle.get("temporal_warnings", [])),
            "chunks": chunks, "cases": cases}


def _debate_novelty(message, role, history):
    """评估辩论回合是否引入实质新信息（新证据、新法条、新争点或低重复度论述）。"""
    prior = [e for e in history if e["role"].endswith("lawyer")]
    if not prior:
        return {"is_novel": True, "new_refs": list(message.get("refs", [])),
                "new_laws": list(message.get("laws", [])), "new_topic": bool(message.get("topic")),
                "similarity": 0.0}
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
    return {"is_novel": is_novel, "new_refs": new_refs, "new_laws": new_laws,
            "new_topic": new_topic, "similarity": round(max_sim, 3)}


@dataclass
class Room:
    case: Docket
    seat: str
    plan: list
    id: str = field(default_factory=lambda:secrets.token_urlsafe(24))
    events: list = field(default_factory=list)
    index: int = 0
    touched: float = field(default_factory=monotonic)
    lock: Lock = field(default_factory=Lock)
    final: dict | None = None
    adaptive: bool = False
    max_rounds: int | None = None
    debate_decisions: list = field(default_factory=list)
    summaries: dict = field(default_factory=dict)
    retriever: object = field(default=None, repr=False)
    rag_enabled: bool = True
    early_stop: bool = False
    swap_order: bool = False
    case_id: str = ""
    human_seats: list = field(default_factory=list)
    stale_debate_turns: int = 0
    converged: bool = False
    web_search: bool = False
    code_network: bool = False
    web_cache: dict = field(default_factory=dict, repr=False)

    def __post_init__(self):
        self.case = self.case.model_copy(update={"use_model":False})
        # 一段对话只绑定一个真人角色（或全部由 AI 演绎）；旧的多角色快照读取时归一化为第一个角色。
        roles = [role for role in dict.fromkeys(self.human_seats) if role in HUMAN_ROLES]
        self.human_seats = roles[:1]
        if self.human_seats:
            self.seat = self.human_seats[0]
        elif self.seat in HUMAN_ROLES:
            self.human_seats = [self.seat]
        else:
            self.seat = "court"
        if self.retriever is None:
            self.retriever = EvidenceRetriever()
        self.retriever.add_evidence(public_case(self.case).evidence)
        self.clerk(f"案卷《{self.case.title}》已登记，庭前材料 {len(self.case.evidence)} 份。按发言顺序记录。","开庭")

    def rebuild_retriever(self):
        """案卷增删证据后重建长材料切片索引，避免检索结果仍指向旧证据集合。"""
        self.retriever = EvidenceRetriever()
        self.retriever.add_evidence(public_case(self.case).evidence)

    def log(self, role, phase, origin, **message):
        if not message.get("procedural") and message.get("content"):
            message.setdefault("points", split_points(message["content"]))
        event = dict(seq=len(self.events)+1, phase=phase, role=role, origin=origin,
                     model=origin=="model", **message)
        self.events.append(event)

    def clerk(self, content, phase, refs=None):
        self.log("clerk",phase,"clerk",content=content,topic=None,refs=refs or [],laws=[],reply=None)

    def ensure_summaries(self, provider):
        """进入评议前压缩调查与辩论。记录增长后重新生成，避免旧小结覆盖新证据。"""
        if self.summaries.get("stamp") == len(self.events) and self.summaries.get("investigation"):
            return
        investigation = [event for event in self.events
                         if event["phase"] in {"开庭", "当事人陈述", "法庭调查"}
                         and event["role"] != "clerk" and not event.get("procedural")]
        debate = [event for event in self.events
                  if event["phase"].startswith("第 ") and "辩论" in event["phase"]
                  and event["role"] != "clerk" and not event.get("procedural")]
        self.summaries = {
            "stamp": len(self.events),
            **summarize_stages(provider, [
                ("investigation", "法庭调查", investigation),
                ("debate", "法庭辩论", debate),
            ]),
        }

    def view(self):
        step = self.plan[self.index] if self.index < len(self.plan) else None
        waiting = bool(step and step["role"] in self.human_seats)
        human_role = self.human_seats[0] if self.human_seats else None
        return dict(id=self.id, revision=self.index, total=len(self.plan), next=step, seat=self.seat,
                    human_role=human_role, seats=list(self.human_seats), active_seat=step["role"] if waiting else None,
                    rag=self.rag_enabled, early_stop=self.early_stop, converged=self.converged,
                    web_search=self.web_search, code_network=self.code_network, waiting=waiting,
                    docket=role_case(self.case, human_role or "judge"),
                    events=list(self.events), result=self.final, record_check=check_record(self.case, self.events),
                    adaptive=self.adaptive, max_rounds=self.max_rounds, summaries=self.summaries or None,
                    debated=len(completed_debates(self.events)))

    def _open_round(self, number):
        """在评议之前插入一轮辩论。judge 决定继续时才会扩张。"""
        phase = f"第 {number} 轮辩论"
        if any(entry["phase"] == phase for entry in self.plan):
            return
        at = next((index for index, entry in enumerate(self.plan)
                   if entry["action"] in {"supplement", "final", "review"}), len(self.plan))
        self.plan = self.plan[:at] + prompts.round_plan(number) + self.plan[at:]

    def moderate(self, provider, require_model=False):
        if not self.adaptive or self.index >= len(self.plan):
            return
        step = self.plan[self.index]
        last = self.plan[self.index - 1]
        at_boundary = (step["action"] in {"supplement", "review", "final"} or
                       step["action"] == "debate" and step["phase"] != last["phase"])
        if not at_boundary:
            return
        completed = len(completed_debates(self.events))
        applied = self.debate_decisions[-1]["rounds"] if self.debate_decisions else 0
        if not completed or applied == completed:
            return
        arguments = (self.events, simulate(self.case)["findings"], self.max_rounds, provider)
        decision = decide(*arguments, require_model=True) if require_model else decide(*arguments)
        decision = close_repeated_focus(self.debate_decisions, decision)
        self.debate_decisions.append(decision)
        origin = "model" if decision["source"] == "agent" else "local"
        if decision["action"] == "review" and "没有新增" in decision["reason"]:
            self.converged = True
        self.log("judge", "法官主持", origin, content=decision["reason"], topic=decision["focus"],
                 refs=[], laws=[], reply=None, procedural=True, direction=decision["action"])
        if decision["action"] == "review":
            # 提前收束时仍要保留最后陈述和评议，不能直接跳到判决。
            tail = [entry for entry in self.plan[self.index:]
                    if entry["action"] in {"supplement", "final", "review"}]
            self.plan = self.plan[:self.index] + tail
        else:
            number = completed + 1
            self._open_round(number)
            title = TOPICS[decision["focus"]].title
            phase = f"第 {number} 轮辩论"
            self.plan = [entry | {
                "focus": decision["focus"],
                "instruction": f"{entry['instruction']} 本轮优先回应争点「{title}」。",
            } if index >= self.index and entry["phase"] == phase else entry
                for index, entry in enumerate(self.plan)]

    def reconsider_after_evidence_change(self, moderator=None, require_model=False):
        """Re-evaluate a boundary when a fork changes the material at that point."""
        if not self.adaptive or not self.debate_decisions or self.index >= len(self.plan):
            return
        next_step = self.plan[self.index]
        last_step = self.plan[self.index - 1]
        completed = len(completed_debates(self.events))
        if self.debate_decisions[-1]["rounds"] != completed:
            return
        if next_step["action"] not in {"debate", "supplement", "final", "review"} or \
                next_step["phase"] == last_step["phase"]:
            return
        # 新证据可能让法官从继续改判为收束，因此收回未开始的门槛外回合，重新主持。
        closing = [entry for entry in self.plan[self.index:]
                   if entry["action"] in {"supplement", "final", "review"}]
        self.plan = self.plan[:self.index] + closing
        self.debate_decisions.pop()
        self.moderate(moderator, require_model=require_model)

    def human(self, step, move):
        if not move.speech:
            raise HTTPException(409, "轮到真人发言，请填写发言内容。")
        actor = step["role"]
        if move.reply and move.reply > len(self.events):
            raise HTTPException(422, "回应序号不在本轮记录中。")
        reply = move.reply or len(self.events)
        if actor in ("judge", "witness", "expert"):
            if move.evidence:
                raise HTTPException(422, "该角色不能当庭补交材料。")
            if not set(move.refs) <= {e.id for e in public_case(self.case).evidence}:
                raise HTTPException(422, "引用的材料没有登记。")
            findings = simulate(self.case)["findings"]
            if move.topic and not any(f["key"] == move.topic for f in findings):
                raise HTTPException(422, "所选争点不在本案范围内。")
            refs = list(dict.fromkeys(move.refs))
            topic = move.topic
            if not topic:
                linked = {key for ev in self.case.evidence if ev.id in refs for key in ev.topics}
                mentioned = {f["key"] for f in findings if re.search(TOPICS[f["key"]].cues, move.speech)}
                if len(linked) == 1:
                    topic = next(iter(linked))
                elif len(mentioned) == 1:
                    topic = next(iter(mentioned))
                elif move.reply or step["action"] == "answer":
                    prior = self.events[reply - 1] if 0 < reply <= len(self.events) else None
                    topic = prior["topic"] if prior else None
            return dict(content=move.speech, reply=reply, topic=topic or None, refs=refs, laws=[])
        side = actor[0]
        data = self.case.model_dump()
        for ev in move.evidence:
            if ev.side != side:
                raise HTTPException(422, "只能以自己的席位提交材料。")
            if not usable(ev):
                raise HTTPException(422, "当庭提交前必须确认文字并明确提交材料。")
            data["evidence"].append(ev.model_dump())
        if not set(move.refs) <= {e["id"] for e in data["evidence"]
                                   if e.get("submission_state", "submitted") == "submitted"
                                   and e.get("text_review", "confirmed") == "confirmed"}:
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
            raise HTTPException(422, "请检查发言总长度、争点与材料上限。") from None
        findings = simulate(candidate)["findings"]
        if move.topic and not any(f["key"]==move.topic for f in findings):
            raise HTTPException(422, "所选争点不在本案范围内。")
        added = [e.id for e in move.evidence]
        refs = list(dict.fromkeys(move.refs + added))
        # 优先采纳明确选择。仅在证据或用词唯一指向某一争点时自动关联。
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
            self.retriever.add_evidence([item for item in candidate.evidence if item.id in added and usable(item)])
            names = "、".join(f"《{item.name}》" for item in move.evidence)
            self.clerk(f"{ROLES[actor]}补交了 {len(added)} 份材料：{names}。", step["phase"],added)
        return dict(content=move.speech, reply=reply, topic=topic or None, refs=refs, laws=[])

    def advance(self, move, moderator=None, auto_play=False, require_model=False,
                cancel_event=None, progress=None):
        if move.revision != self.index or self.index >= len(self.plan):
            raise HTTPException(409, "该轮已完成，不能重复发言。")
        self.touched=monotonic()
        step = self.plan[self.index]
        role = step["role"]
        if progress is not None:
            try:
                progress({"stage": "preparing", "message": f"正在准备发言节点：{step.get('phase', '')} · {step['role']}"})
            except Exception:
                pass
        if step["action"] == "review":
            self.ensure_summaries(move.provider)
        if auto_play and (move.speech or move.topic or move.reply or move.refs or move.evidence):
            raise HTTPException(422, "自动模拟与手工发言不能同时提交。")
        if role in self.human_seats and not auto_play:
            message, origin = self.human(step, move), "human"
        else:
            if move.speech or move.evidence:
                raise HTTPException(409, "现在不是你的发言轮次。")
            report = simulate(self.case)
            bundle = None
            if self.rag_enabled and step["action"] != "source_review":
                bundle = retrieve_for_turn(self.case, step, self.events, report,
                                           evidence_retriever=self.retriever,
                                           exclude_case_id=self.case_id)
            steps, web_results = build_tool_steps(
                public_case(self.case), step, self.events, report, bundle,
                web_search=self.web_search, web_cache=self.web_cache)
            if move.provider and (require_model or step["action"] != "source_review"):
                message = generate(move.provider, step, self.case, self.events, report,
                                   require_verdict=require_model and step["action"] == "review",
                                   rag_bundle=bundle, summaries=self.summaries,
                                   web_results=web_results,
                                   allow_code_network=self.code_network,
                                   cancel_event=cancel_event, progress=progress,
                                   audit_context={"case_id": self.case_id})
                trace = _trace_summary(bundle)
                if trace:
                    message["rag"] = trace
                thinking = message.pop("thinking", "")
                if thinking:
                    steps.insert(0, {"kind": "reasoning", "title": "模型思考链（DeepSeek）",
                                     "detail": thinking, "status": "ok"})
                code_steps = message.pop("code_steps", [])
                if code_steps:
                    steps.extend(code_steps)
                message["trace"] = steps
                origin = "model"
                if not message["reply"] and step["action"]!="open":
                    message["reply"] = len(self.events)
            else:
                if require_model:
                    raise ProviderError("本轮需要模型发言，请检查服务配置后重试。")
                message, origin = local_turn(
                    role_case(self.case, role) if step["action"] == "statement" else public_case(self.case),
                    step, self.events, report), "local"
                message["trace"] = steps
        if role in ("p", "d") and step["action"] == "statement":
            key = "plaintiff" if role == "p" else "defendant"
            self.case = self.case.model_copy(update={key: message["content"], key + "_state": "submitted"})
        if auto_play and role in self.human_seats:
            message["automated_seat"] = True
        novelty = None
        if step["action"] == "debate":
            # 记录本席辩论是否引入新证据、新法条或新论点，供早停与界面提示。
            novelty = _debate_novelty(message, role, self.events)
            message["novelty"] = novelty
        self.log(role,step["phase"],origin,**message)
        self.index += 1
        # 固定轮数模式下的博弈收敛早停：第 2 轮起连续 2 次辩论无新信息时，跳过剩余辩论直达后续程序。
        # 自适应模式由下方 moderate() 在轮次边界依法官规则收束，避免重复触发。
        if (self.early_stop and not self.adaptive and novelty is not None
                and step["phase"] != "第 1 轮辩论"):
            self.stale_debate_turns = 0 if novelty["is_novel"] else self.stale_debate_turns + 1
            remaining = [i for i in range(self.index, len(self.plan)) if self.plan[i]["action"] == "debate"]
            closing = next((i for i in range(self.index, len(self.plan))
                            if self.plan[i]["action"] in {"supplement", "final", "review"}), len(self.plan))
            if self.stale_debate_turns >= 2 and remaining and closing < len(self.plan):
                self.index = closing
                self.converged = True
                self.clerk("连续 2 次辩论发言未引入新证据、新法条或新实质论点，双方观点已趋于收敛，提前结束辩论，进入最后陈述与归纳评议。",
                           self.plan[self.index]["phase"])
        self.moderate(moderator or move.provider, require_model=require_model)
        if self.index == len(self.plan):
            r = simulate(self.case)
            review = self.events[-1]
            human_review = review["origin"] == "human"
            verdict = None if human_review else review.get("verdict")
            if human_review:
                points = [review["content"]]
                closing_content = review["content"]
                closing_refs = list(review.get("refs", []))
                closing_laws = list(review.get("laws", []))
            elif verdict:
                points = [f"{item['claim']}：{OUTCOME_CN.get(item['outcome'], '暂无法判断')}。" for item in verdict[:4]]
                points.append("如不服本判决，可在判决书送达之日起十五日内向本院递交上诉状，并按对方当事人人数提出副本。")
                closing_content = "".join(points)
                closing_refs = list(dict.fromkeys(ref for item in verdict for ref in item.get("refs", [])))
                closing_laws = list(dict.fromkeys(law for item in verdict for law in item.get("laws", [])))
            else:
                points = [f"本庭宣判：{r['headline']}。",
                          "具体理由已记入评议，现予公开。",
                          "如不服本判决，可在判决书送达之日起十五日内提起上诉。"]
                closing_content = "".join(points)
                closing_refs, closing_laws = [], []
            self.log("judge", "宣判", "local", content=closing_content, topic=None,
                     refs=closing_refs, laws=closing_laws, reply=review["seq"], points=points,
                     verdict=verdict)
            self.clerk(f"已记录 {len(self.events)} 条发言及登记事项，案卷现有 {len(self.case.evidence)} 份材料。记录结束。","宣判")
            for f in r["findings"]:
                relevant = [e for e in self.events if e["topic"]==f["key"] and not e.get("procedural")]
                f["moves"] = [e["seq"] for e in relevant]
                challenge = next((e for e in reversed(relevant) if e["role"].endswith("lawyer")
                                  and e["role"][0]!=f["owner"]), None)
                f["check"] = challenge["content"] if challenge else "本轮未单独质证。建议复核　"+TOPICS[f["key"]].check
            r.update(events=list(self.events), model_moves=sum(e["model"] for e in self.events),
                     closing=self.events[-2]["content"], seat=self.seat, seats=list(self.human_seats),
                     live=True, converged=self.converged, rag=self.rag_enabled,
                     verdict_statement=review["content"] if human_review else self.events[-2]["content"])
            if review["origin"] in ("model", "human"):
                r["opinion"] = review["content"]
            if verdict:
                r["verdict"] = verdict
            self.final = r
        return self.view()


rooms: dict[str,Room] = {}
guard = Lock()


@router.post("/provider/test", dependencies=[Depends(current_user)])
def test_provider(provider: Provider, request: Request = None):
    if request is not None:
        hit(f"provider-test:{request.state.user['id']}", 10, 300, "连接测试过于频繁，请稍后再试。")
    try:
        return chat(provider,"只回答 OK。",{"message":"连接测试"},test=True)
    except ProviderError as exc:
        raise HTTPException(502,str(exc)) from None


def start(data: Start):
    role = data.seats[0] if data.seats else data.seat
    human_seats = [] if role == "court" else [role]
    room = Room(data.docket, role, schedule(data.rounds, swap_order=data.swap_order),
                rag_enabled=data.rag, early_stop=data.early_stop, swap_order=data.swap_order,
                web_search=data.web_search, case_id=data.case_id, human_seats=human_seats)
    with guard:
        for key in list(rooms):
            if monotonic()-rooms[key].touched > 7200:
                rooms.pop(key)
        if len(rooms)>=80:
            raise HTTPException(429,"本机等待的庭审过多，请先结束其他庭审。")
        rooms[room.id]=room
    return room.view()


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


@router.post("/live")
@router.post("/live/{key}")
def legacy_hearing(key: str | None = None):
    raise HTTPException(410, "请进入工作台开庭。公开案例页保留材料浏览。")


@router.post("/live/{key}/close")
def close(key: str, user=Depends(current_user)):
    with guard:
        rooms.pop(key,None)
    return {"ok":True}
