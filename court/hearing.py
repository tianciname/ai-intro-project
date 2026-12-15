"""六个角色通过书记员事件簿交流。事实材料、质证策略和意见分层。"""
from dataclasses import dataclass, field

from .law import LAWS, applicable
from .model import Strategist
from .reading import Issue, excerpt, extract_dates, issues_for
from .schemas import Docket

ROLES = {"judge": "法官", "clerk": "书记员", "p": "原告", "d": "被告",
         "p_lawyer": "原告律师", "d_lawyer": "被告律师"}
STATES = {"missing": "缺少材料", "pending": "待核原件", "conflict": "存在争议",
          "covered": "有材料支持", "idle": "未见明确主张"}
PHASES = ["开庭", "当事人陈述", "举证与质证", "法庭辩论", "归纳与评议"]


def ids(items):
    return [e.id for e in items]


def label(items):
    return "、".join(ids(items))


def other(side):
    return "d" if side == "p" else "p"


@dataclass
class Clerk:
    events: list = field(default_factory=list)

    def log(self, phase, role, content, topic=None, refs=(), laws=(), reply=None, **extra):
        assert all(law in LAWS for law in laws)
        event = dict(seq=len(self.events) + 1, phase=PHASES[phase], role=role, content=content,
                     topic=topic, refs=list(refs), laws=list(laws), reply=reply, **extra)
        self.events.append(event)
        return event

    def open(self, case):
        n = len(case.evidence)
        p = sum(e.side == "p" for e in case.evidence)
        return self.log(0, "clerk", f"案名为《{case.title}》。已登记双方陈述各 1 份，"
                        f"原告提交 {p} 份材料，被告提交 {n - p} 份材料。现开始记录。")

    def close(self, findings):
        self.log(4, "clerk", f"本次模拟庭审结束。记录双方陈述、{len(findings)} 项争点及相应发言。"
                 "发言顺序、证据编号和条文索引均已归档至本次记录。")


@dataclass(frozen=True)
class Party:
    side: str
    statement: str
    context: str

    def speak(self, book):
        # 首次陈述只能读取本方信息，背景与主张分列。
        return book.log(1, self.side, self.statement, refs=[self.side.upper()], context=self.context)


@dataclass(frozen=True)
class Counsel:
    side: str

    @property
    def role(self):
        return self.side + "_lawyer"

    def propose(self, issue: Issue):
        quote = issue.quotes.get(self.side)
        intro = f"我方陈述中提到“{quote}”。" if quote else ""
        if self.side in issue.arguments:
            intro += f"我方代理意见提出“{issue.arguments[self.side]}”。"
        if issue.pro:
            ev = (issue.checked or issue.pro)[0]
            return (intro + f"请审查 {label(issue.pro)}。{ev.id} 记载“{excerpt(ev.text, issue.spec.cues, 85)}”。"
                    f"请结合该材料判断“{issue.spec.title}”是否成立。")
        if not issue.raised:
            return f"现有陈述中尚未识别到明确的{issue.spec.title}主张，请当事人确认是否提出这项抗辩。"
        return intro + f"就{issue.spec.title}，目前卷内还没有标作正向支持的证据。请允许补充举证。"

    def options(self, issue: Issue):
        """质证选项按案卷中的实际薄弱点生成。第一项为离线优先策略。"""
        choices = {}
        if issue.con:
            ev = issue.con[0]
            choices["counter"] = (f"请同时核对{label(issue.con)}。其中 {ev.id} 记载“{excerpt(ev.text, issue.spec.cues, 70)}”。"
                                  "这与待证主张如何相容？")
        if issue.acknowledgment and self.side == "d":
            choices["scope"] = ("我方陈述提到了借款。请将借款约定与尚欠金额分开，核实后续还款对应的债务。"
                                if issue.key == "agreement" else
                                "我方陈述提到了收款。请核对该笔入账与原告所称本金是否一一对应，区分其他往来款。")
        if other(self.side) in issue.arguments:
            choices["strategy"] = (f"对方提出“{issue.arguments[other(self.side)]}”。"
                                   "请指明这项主张与卷内哪段原文对应。" + issue.spec.check)
        if issue.contested:
            choices["auth"] = f"{label(issue.contested)} 的真实性有争议。能否展示原件并说明形成、保管和提取过程？"
        if issue.flags:
            choices["check"] = issue.flags[0] + "对方有何说明？"
        if not issue.pro:
            choices["missing"] = f"未见与{issue.spec.title}直接对应的支持材料。{issue.spec.check}"
        if issue.pro and not issue.checked:
            choices["original"] = f"{label(issue.pro)} 尚无完成核对的支持材料，如何核实来源和上下文？"
        if "E93" in issue.laws:
            choices["digital"] = "请说明账号与本人如何对应。能否出示完整会话、原始设备和提取记录？"
        if "scope" in choices:
            if "strategy" in choices:
                choices["strategy"] = f"对方提出“{issue.arguments[other(self.side)]}”。" + choices["scope"]
                choices = {"strategy": choices.pop("strategy"), **choices}
            return choices
        choices["link"] = issue.spec.check
        return choices

    def challenge(self, issue, proposal, choice, book, by_model):
        quote = issue.quotes.get(self.side)
        lead = f"关于第 {proposal['seq']} 条发言，"
        if self.side in issue.arguments:
            lead += f"我方代理意见提出“{issue.arguments[self.side]}”。"
        if quote and issue.raised:
            lead += f"我方陈述为“{quote}”。"
        if not issue.raised:
            lead += "若后续提出该抗辩，"
        refs = ids(issue.con + issue.pro)
        if quote:
            refs.insert(0, self.side.upper())
        return book.log(2, self.role, lead + self.options(issue)[choice], issue.key, refs,
                        issue.laws, proposal["seq"], move=choice, model=by_model)

    def reply(self, issue, challenge, book):
        move = challenge["move"]
        answer = {
            "scope": "同意分别核对款项性质、实付金额以及是否清偿，不能从一次收款直接推断现有余额。",
            "strategy": "我方代理意见是待检验的主张，证据能支持到何种程度，应逐项说明。",
            "counter": "请将反向材料与我方材料按日期和当事人逐项核对，不能只截取其中一段。",
            "auth": "对真实性异议，申请核对原件，在核对完成前保留争议。",
            "check": "对方指出的疑点需要解释，不能以材料数量消除。",
            "missing": "这一举证缺口仍然存在，我方申请补交相应材料。",
            "original": "我方可以指明现有材料的出处，原件一致性仍待核验。",
            "digital": "请核对电子记录的原始载体和双方账号，单独摘录不足以还原全部语境。",
            "link": "关联性需要结合双方陈述和材料原文判断。",
        }[move]
        if issue.checked:
            ev = issue.checked[0]
            answer += f"可先核对 {ev.id}《{ev.name}》的记载“{excerpt(ev.text, issue.spec.cues, 55)}”。"
        elif not issue.raised:
            answer = "现阶段不追加未经当事人确认的抗辩事实。"
        if issue.raised:
            answer += ("下一步将" + issue.spec.ask) if not issue.checked else "仍请核对完整原件及相邻记录。"
        return book.log(3, self.role, answer, issue.key, ids(issue.pro), issue.laws, challenge["seq"])


class Judge:
    def call(self, book, case, issues):
        kind = {"loan":"自然人之间的民间借贷纠纷", "copyright":"著作权争议", "general":"一般民事争议的材料整理"}[case.kind]
        book.log(0, "judge", f"本次按{kind}进行模拟。围绕{'、'.join(i.spec.title for i in issues)}展开。"
                 "双方请区分亲历事实与推测，逐项说明证据所能证明的内容。", laws=["P90", "P91"])

    def review(self, issue, debate, book):
        start, attack, response = debate
        assert start["seq"] == attack["reply"] and response["reply"] == attack["seq"]
        pro, con = issue.pro, issue.con
        if not issue.raised and not con:
            state, reason = "idle", "未定位到明确的独立抗辩或对应支持材料。不能据此推定对方承认了请求。"
        elif not pro:
            state = "missing"
            reason = f"尚无材料被标为支持“{issue.spec.title}”。仅凭当前陈述无法在本轮核实这一事实。"
            if con:
                reason += f"另有反向材料 {label(con)}，也需审查。"
        elif con or issue.contested or issue.flags:
            state = "conflict"
            reason = f"支持材料有 {label(pro)}。"
            if con:
                reason += f"反向材料 {label(con)} 指向不同结论。"
            if issue.contested:
                reason += f"{label(issue.contested)} 的真实性仍有异议。"
            reason += "双方回应尚未消除疑点，本轮保留争议。"
        elif not issue.checked:
            state = "pending"
            reason = f"{label(pro)} 已列入支持材料，但尚未标记为核对过原件，暂不将其作为确定事实。"
        else:
            state = "covered"
            reason = f"录入人已标记 {label(issue.checked)} 核对过原件，该项有材料可供审查。仍须核实真实性、合法性和关联性。"
        if issue.flags:
            reason += "".join(issue.flags)
        if issue.key == "interest":
            reason += "借期内若未约定利息，通常按无息处理。逾期利息须另行判断。"
        if issue.key == "repaid" and state == "covered":
            reason += "有还款记录不等于债务全部消灭。"
        if issue.key == "delivery" and state == "missing":
            reason += "借款约定本身不能替代对实际提供款项的审查。"
        if issue.acknowledgment:
            reason += "被告陈述可能认可该项事实。须核对原话、范围及法定例外，不能将模拟陈述直接当作诉讼自认，也不能仅因缺少附件否定该事实。"
        if issue.arguments:
            reason += "代理意见仅用于确定争议，不作为独立证据。"
        refs = (["D"] if issue.acknowledgment else []) + ids(issue.sources)
        laws = list(dict.fromkeys([*issue.laws, "P108"]))
        note = book.log(4, "judge", reason, issue.key, refs, laws, response["seq"])
        return dict(key=issue.key, title=issue.spec.title, question=issue.spec.question,
                    owner=issue.spec.owner, state=state, status=STATES[state], reason=reason, arguments=issue.arguments,
                    positive=ids(pro), negative=ids(con), laws=laws, quotes=issue.quotes,
                    check=attack["content"], next=issue.spec.ask,
                    moves=[start["seq"], attack["seq"], response["seq"], note["seq"]])

    def opinion(self, case, findings):
        by_key = {f["key"]: f for f in findings}
        if case.kind == "copyright":
            use = by_key["publication"]
            ownership = by_key["creation"]
            if not use["positive"] and use["negative"]:
                title = "作品比对有分歧，需核实具体表达"
            elif ownership["state"] in ("missing", "conflict"):
                title = "作品独创性与权属仍需核查"
            elif by_key["damages"]["state"] == "missing":
                title = "创作与使用有线索，赔偿依据待补"
            else:
                title = "分项审查权属、使用与赔偿范围"
            reasoning = "应先核实权利人的具体创作贡献，再将被诉使用与受保护的表达逐项比较。"
            if use["negative"]:
                reasoning += "共同题材及不同构图均需纳入比对，不能直接从题材相同推定复制。"
            if by_key["damages"]["state"] != "covered":
                reasoning += "现有摘录不足以确定具体赔偿金额。损失难以计算时另核法定赔偿条件。"
            return title, reasoning
        if case.kind != "loan":
            return ("仅整理争议事实，暂不判断责任归属",
                    "本轮适用一般举证审查框架。请先确认案由、主体、请求权基础和适用的特别规则，再判断责任。")
        core = [by_key[k] for k in ("agreement", "delivery", "term")]
        gaps = [f["title"] for f in core if f["state"] != "covered"]
        paid = by_key["repaid"]
        if gaps:
            absent = [f["title"] for f in core if f["state"] == "missing"]
            disputed = [f["title"] for f in core if f["state"] == "conflict"]
            pending = [f["title"] for f in core if f["state"] == "pending"]
            if absent:
                title = "、".join(absent) + "缺少支持材料"
            elif disputed:
                title = "、".join(disputed) + "存在争议"
            elif by_key.get("interest", {}).get("state") == "missing":
                title = "本金材料待核，借期利息缺少约定依据"
            else:
                title = "、".join(pending) + "待核原件"
            content = "现有记录不足以完整支持到期返还本金的请求。"
            if pending:
                content += "关于" + "、".join(pending) + "，已提交材料，还需核对原件。"
            if disputed:
                content += "关于" + "、".join(disputed) + "，需要核实相互冲突的记载或表述。"
            if "借款合意" in gaps:
                content += "应先区分借款和其他款项往来。"
            if "实际交付" in gaps:
                content += "须查清出借人是否实际提供款项。"
            if "期限届满" in gaps:
                content += "须核实还款日，必要时审查催告及合理期限。"
        elif paid["state"] in {"covered", "pending", "conflict"}:
            title = "本金请求有材料支持，余额需对账"
            content = "借款约定、交付和到期均有已标核对的材料。若相关证据被采信，仍应扣除查明的清偿部分，全部清偿则无剩余本金。"
        else:
            title = "本金返还请求有初步材料支持"
            content = "若合意、实际交付和期限材料经审查可信，且无有效抗辩，可考虑支持已到期的未清偿本金。"
        if paid["state"] == "missing":
            content += "已还款的抗辩也需要相应凭证，不能据此直接扣减。"
        if "interest" in by_key:
            content += "借期利息单独审查，本轮不核算利息金额。"
        return title, content


def simulate(case: Docket):
    book = Clerk()
    judge = Judge()
    strategist = Strategist(case.use_model)
    issues = list(issues_for(case))
    lawyers = {s: Counsel(s) for s in ("p", "d")}
    book.open(case)
    judge.call(book, case, issues)
    Party("p", case.plaintiff, case.p_context).speak(book)
    Party("d", case.defendant, case.d_context).speak(book)
    for side, argument in [("p", case.p_argument), ("d", case.d_argument)]:
        if argument:
            book.log(1, lawyers[side].role, "提交的代理意见（待质证）　" + argument)
    proposals, attacks, responses = {}, {}, {}
    briefs = {"p": {}, "d": {}}
    for i in issues:
        owner = i.spec.owner
        proposals[i.key] = book.log(2, lawyers[owner].role, lawyers[owner].propose(i), i.key,
                                    ([owner.upper()] if owner in i.quotes else []) + ids(i.pro), i.laws)
        if i.raised:
            briefs[other(owner)][i.key] = {
                "争点": i.spec.question, "对方发言": proposals[i.key]["content"],
                "本方原话": i.quotes.get(other(owner), ""),
                "选项": lawyers[other(owner)].options(i),
            }
    plans = {s: strategist.select(s, briefs[s]) for s in lawyers}
    for i in issues:
        challenger = other(i.spec.owner)
        agent = lawyers[challenger]
        plan = plans[challenger]
        choice = plan.get(i.key, next(iter(agent.options(i))))
        attacks[i.key] = agent.challenge(i, proposals[i.key], choice, book, i.key in plan)
    for i in issues:
        responses[i.key] = lawyers[i.spec.owner].reply(i, attacks[i.key], book)
    findings = [judge.review(i, (proposals[i.key], attacks[i.key], responses[i.key]), book) for i in issues]
    for finding in findings:
        # 版本信息单列，避免改写评议理由，界面与模型上下文各自取用。
        finding["law_versions"] = [applicable(code, case.occurred) for code in finding["laws"]]
    headline, opinion = judge.opinion(case, findings)
    book.log(4, "judge", opinion, laws=list(dict.fromkeys(law for f in findings for law in f["laws"])))
    book.close(findings)
    warnings = list(strategist.warnings)
    for s, arg in [("p", case.p_argument), ("d", case.d_argument)]:
        if arg and not any(s in issue.arguments for issue in issues):
            warnings.append(ROLES[s] + "代理意见已记录，未匹配具体争点，请人工核查。")
    unlinked = [e.id for e in case.evidence if not e.topics]
    if unlinked:
        warnings.append("、".join(unlinked) + " 未关联争点，不参与判断。")
    if case.kind == "loan" and not any(word in case.plaintiff + case.defendant for word in ("借", "贷", "欠", "还款")):
        warnings.append("未识别到明显的借贷表述，请检查案由，其他纠纷建议使用通用模式。")
    return dict(headline=headline, opinion=opinion, findings=findings, events=book.events,
                timeline=extract_dates(case), model_moves=strategist.used, warnings=warnings,
                occurred=case.occurred.isoformat() if case.occurred else None,
                limitation="本报告仅供模拟和复核。系统依据摘要和人工标注整理，未验证事实真伪。请另核诉讼时效、管辖、适用法和合同效力，勿将结果用作裁判文书或胜诉预测。")
