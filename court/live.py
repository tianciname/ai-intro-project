"""一回合一次提交。真人席位没有自动代答，失败不前移，不在房间里存储模型配置。"""
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic
from typing import Literal
import secrets
import re

from fastapi import APIRouter, HTTPException
from pydantic import Field, ValidationError

from . import prompts
from .hearing import simulate, ROLES
from .law import TOPICS
from .provider import Provider, ProviderError, chat, generate, summarize_stages, OUTCOME_CN
from .moderation import close_repeated_focus, completed_debates, decide
from .rag import EvidenceRetriever, retrieve_for_turn
from .schemas import Docket, Input, Evidence

router = APIRouter(prefix="/api")


class Start(Input):
    docket: Docket
    seat: Literal["p_lawyer", "d_lawyer", "p", "d", "court"]
    rounds: int = Field(default=2, ge=1, le=4)


class Move(Input):
    revision: int = Field(ge=0)
    speech: str = Field(default="", max_length=3000)
    topic: str = Field(default="", max_length=25)
    reply: int | None = Field(default=None, ge=1)
    refs: list[str] = Field(default_factory=list, max_length=40)
    evidence: list[Evidence] = Field(default_factory=list, max_length=8)
    provider: Provider | None = None


def schedule(rounds, source_roles=()):
    """回合编排已外置到 data/roles.json，这里只保留调用入口。"""
    return prompts.schedule(rounds, source_roles)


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

    def __post_init__(self):
        self.case = self.case.model_copy(update={"use_model":False})
        if self.retriever is None:
            self.retriever = EvidenceRetriever()
        self.retriever.add_evidence(self.case.evidence)
        self.clerk(f"案卷《{self.case.title}》已登记，庭前材料 {len(self.case.evidence)} 份。按发言顺序记录。","开庭")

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
        return dict(id=self.id, revision=self.index, total=len(self.plan), next=step, seat=self.seat,
                    waiting=bool(step and step["role"] == self.seat), docket=self.case,
                    events=list(self.events), result=self.final, adaptive=self.adaptive,
                    max_rounds=self.max_rounds, summaries=self.summaries or None,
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
        side = self.seat[0]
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
            self.retriever.add_evidence([item for item in candidate.evidence if item.id in added])
            self.clerk(f"{ROLES[self.seat]}补交了 {len(added)} 份材料，登记为 "+"、".join(added)+"。", step["phase"],added)
        return dict(content=move.speech, reply=reply, topic=topic or None, refs=refs, laws=[])

    def advance(self, move, moderator=None, auto_play=False, require_model=False):
        if move.revision != self.index or self.index >= len(self.plan):
            raise HTTPException(409, "该轮已完成，不能重复发言。")
        self.touched=monotonic()
        step = self.plan[self.index]
        role = step["role"]
        if step["action"] == "review":
            self.ensure_summaries(move.provider)
        if auto_play and (move.speech or move.topic or move.reply or move.refs or move.evidence):
            raise HTTPException(422, "自动模拟与手工发言不能同时提交。")
        if role == self.seat and not auto_play:
            message, origin = self.human(step, move), "human"
        else:
            if move.speech or move.evidence:
                raise HTTPException(409, "现在不是你的发言轮次。")
            report = simulate(self.case)
            if move.provider and (require_model or step["action"] != "source_review"):
                bundle = retrieve_for_turn(self.case, step, self.events, report,
                                           evidence_retriever=self.retriever)
                message = generate(move.provider, step, self.case, self.events, report,
                                   require_verdict=require_model and step["action"] == "review",
                                   rag_bundle=bundle, summaries=self.summaries)
                # 只留可追溯的编号，避免把整段条文和片段塞进每条事件。
                message["rag"] = {"mode": bundle["mode"],
                                  "laws": [item["code"] for item in bundle["laws"]],
                                  "chunks": [item["chunk_id"] for item in bundle["evidence_chunks"]],
                                  "cases": [item["title"] for item in bundle["cases"]]}
                origin = "model"
                if not message["reply"] and step["action"]!="open":
                    message["reply"] = len(self.events)
            else:
                if require_model:
                    raise ProviderError("本轮需要模型发言，请检查服务配置后重试。")
                message, origin = local_turn(self.case,step,self.events,report), "local"
        if auto_play and role == self.seat:
            message["automated_seat"] = True
        self.log(role,step["phase"],origin,**message)
        self.index += 1
        self.moderate(moderator or move.provider, require_model=require_model)
        if self.index == len(self.plan):
            r = simulate(self.case)
            review = self.events[-1]
            verdict = review.get("verdict")
            if verdict:
                points = [f"{item['claim']}：{OUTCOME_CN.get(item['outcome'], '暂无法判断')}。" for item in verdict[:4]]
                points.append("如不服本判决，可在判决书送达之日起十五日内向本院递交上诉状，并按对方当事人人数提出副本。")
            else:
                points = [f"本庭宣判：{r['headline']}。",
                          "具体理由已记入评议，现予公开。",
                          "如不服本判决，可在判决书送达之日起十五日内提起上诉。"]
            self.log("judge", "宣判", "local", content="".join(points), topic=None,
                     refs=list(dict.fromkeys(ref for item in (verdict or []) for ref in item.get("refs", []))),
                     laws=list(dict.fromkeys(law for item in (verdict or []) for law in item.get("laws", []))),
                     reply=review["seq"], points=points, verdict=verdict)
            self.clerk(f"已记录 {len(self.events)} 条发言及登记事项，案卷现有 {len(self.case.evidence)} 份材料。记录结束。","宣判")
            for f in r["findings"]:
                relevant = [e for e in self.events if e["topic"]==f["key"] and not e.get("procedural")]
                f["moves"] = [e["seq"] for e in relevant]
                challenge = next((e for e in reversed(relevant) if e["role"].endswith("lawyer")
                                  and e["role"][0]!=f["owner"]), None)
                f["check"] = challenge["content"] if challenge else "本轮未单独质证。建议复核　"+TOPICS[f["key"]].check
            r.update(events=list(self.events), model_moves=sum(e["model"] for e in self.events),
                     closing=self.events[-2]["content"], seat=self.seat, live=True,
                     verdict_statement=self.events[-2]["content"])
            if review["origin"] == "model":
                r["opinion"] = review["content"]
            if verdict:
                r["verdict"] = verdict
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


def start(data: Start):
    room = Room(data.docket, data.seat, schedule(data.rounds))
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
def close(key: str):
    with guard:
        rooms.pop(key,None)
    return {"ok":True}
