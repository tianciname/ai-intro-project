"""案卷检索仅返回可回到输入的原文片段。方向与核验状态由录入人标注。"""
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .law import TOPICS, topics_for
from .schemas import Docket, Evidence

DATES = re.compile(r"(?<!\d)((?:19|20)\d{2})[./年-](\d{1,2})[./月-](\d{1,2})(?:日|号)?(?!\d)")
MONEY = re.compile(r"(?<![\d.])([\d,，]+(?:\.\d+)?)\s*(万?)元")
DIGITAL = re.compile("微信|聊天|短信|截图|视频|电子|支付宝|邮件|录屏|OCR|帧")
PAYMENT = re.compile(r"(?<!未)已(?:经)?(?:经由|通过)?[^，。；\n]{0,10}(?:偿还|归还|还了|还款|还清|还过|结清|清偿|还给|还\d)|(?<!没)(?<!没有)(?<!未)(?<!没有被)(?:还了|还过|还清|结清|抵销|还给了|转回|部分还款)")
DENY = {
    "agreement": r"不是借|并非借|没有借|未借|从未借|否认借|未约定返还|无借贷|仅为赠与|系赠与",
    "delivery": r"没(?:有)?收到|未收到|没到账|未到账|转账失败|未交付|未付款|已撤回",
    "term": r"没到期|未到期|尚未届满|尚未到期|未约定期限|已展期",
    "repaid": r"未还|没有还|没还|未归还|未偿还|尚未清偿|未还款|未结清",
    "interest": r"无息|没有约定利息|未约定利息|不计息|无利息",
}


def excerpt(text, pattern="", limit=90):
    start = 0
    if pattern and (match := re.search(pattern, text)):
        left = max(text.rfind(c, 0, match.start()) for c in "。！？\n；") + 1
        start = left if match.end() - left <= limit else max(left, match.start() - limit // 2)
        while start > left and text[start - 1].isalnum() and text[start - 1].isascii():
            start -= 1
    rest = text[start:].strip()
    if pattern:
        rest = re.split(r"(?<=[。！？；\n])", rest)[0]
    prefix = "…" if start and text[start - 1] not in "。！？\n；" else ""
    return prefix + (rest[:limit] + "…" if len(rest) > limit else rest.rstrip("。"))


def extract_dates(docket):
    entries = []
    for ref, content in [("P", docket.plaintiff), ("D", docket.defendant),
                         *((e.id, e.text) for e in docket.evidence)]:
        for m in DATES.finditer(content):
            try:
                when = date(*map(int, m.groups())).isoformat()
            except ValueError:
                continue
            context = content[max(0, m.start() - 30):m.end() + 55].strip()
            entries.append(dict(ref=ref, date=when, quote=context))
    return sorted(entries, key=lambda x: x["date"])[:120]


def amounts(text):
    values = set()
    for raw, unit in MONEY.findall(text):
        val = raw.replace(",", "").replace("，", "")
        if val and val[0].isdigit() and len(val) <= 16:
            values.add(Decimal(val) * (10000 if unit else 1))
    return values


@dataclass
class Issue:
    key: str
    quotes: dict[str, str]
    pro: list[Evidence]
    con: list[Evidence]
    laws: list[str]
    flags: list[str]
    arguments: dict[str, str]
    acknowledgment: str = ""
    ack_status: str = ""
    ack_quote: str = ""

    @property
    def spec(self):
        return TOPICS[self.key]

    @property
    def sources(self):
        return self.pro + self.con

    @property
    def checked(self):
        return [e for e in self.pro if e.status == "checked"]

    @property
    def contested(self):
        return [e for e in self.sources if e.status == "disputed"]

    @property
    def raised(self):
        if self.key == "repaid":
            return bool(self.pro or PAYMENT.search(self.quotes.get("d", "")) or "d" in self.arguments)
        if self.key in {"excuse", "license"}:
            return bool(self.pro or self.quotes.get("d") or "d" in self.arguments)
        return True


def issues_for(case: Docket):
    both = "\n".join((case.plaintiff, case.defendant, case.p_argument, case.d_argument))
    all_p = [e for e in case.evidence if e.side == "p"]
    for key in topics_for(case.kind):
        spec = TOPICS[key]
        linked = [e for e in case.evidence if key in e.topics]
        if key == "interest" and not linked and not re.search(spec.cues, both):
            continue
        quotes = {}
        for side, statement in [("p", case.plaintiff), ("d", case.defendant)]:
            pattern = PAYMENT if key == "repaid" and PAYMENT.search(statement) else spec.cues
            if re.search(pattern, statement):
                quotes[side] = excerpt(statement, pattern, 135)
        pro = [e for e in linked if e.direction == "support"]
        con = [e for e in linked if e.direction == "against"]
        laws = list(spec.laws)
        flags = []
        if key == "agreement" and all_p and all(re.search("银行|金融机构", e.name + e.text) and
                re.search("转账|回单|流水", e.name + e.text) for e in all_p) and re.search(
                    r"旧债|之前.{0,5}借款|偿还.{0,6}债|其他债务|还.{0,4}旧账", case.defendant):
            laws.append("L16")
            flags.append("若仅凭金融机构转账凭证起诉，须按第16条先审查旧债抗辩证据，再判断借贷成立的举证情况。")
        if key in {"delivery", "repaid"} and all_p and all(re.search("借条|借据|欠条|收据", e.name) for e in all_p):
            laws.append("L15")
        if any(DIGITAL.search(e.name + e.text + e.source) for e in linked):
            laws.append("E93")
        if key in DENY:
            opposite = case.defendant if spec.owner == "p" else case.plaintiff
            if pro and re.search(DENY[key], opposite):
                flags.append("对方陈述包含与该项主张不一致的表述，须结合上下文核实，不能只看原件核对标记。")
            for ev in pro:
                if re.search(DENY[key], ev.text):
                    flags.append(f"{ev.id} 的文字中有否定表述，需检查证明方向和完整语境。")
        if key == "delivery":
            figures = [(e.id, amounts(e.text)) for e in pro]
            single = [(eid, next(iter(nums))) for eid, nums in figures if len(nums) == 1]
            if len({num for _, num in single}) > 1:
                flags.append("交付材料所载金额不同，须核实是分笔支付还是记载冲突。")
            agreement = [e for e in case.evidence if "agreement" in e.topics and e.direction == "support"]
            if len(pro) == len(agreement) == len(single) == 1 and len(vals := amounts(agreement[0].text)) == 1:
                if single[0][1] not in vals:
                    flags.append(f"{agreement[0].id} 与 {single[0][0]} 所载金额不同，需核对实际本金。")
        if key == "agreement" and not pro and any("delivery" in e.topics for e in case.evidence):
            flags.append("交付材料只能说明资金往来的线索，仍需查清款项用途和返还约定。")
        if key == "term":
            for ev in pro:
                for m in DATES.finditer(ev.text):
                    try:
                        due = date(*map(int, m.groups()))
                    except ValueError:
                        continue
                    if due > date.today() and re.search(
                            r"还款|归还|到期|届满|偿还|还清", ev.text[max(0, m.start()-8):m.end()+10]):
                        flags.append(f"{ev.id} 中可能的还款日 {due} 尚未到来，请复核期限。")
                        break
        args = {}
        for side, argument in [("p", case.p_argument), ("d", case.d_argument)]:
            if argument and re.search(spec.cues, argument):
                args[side] = excerpt(argument, spec.cues, 150)
        acknowledgment = ""
        ack_status = ""
        ack_quote = ""
        if key in ("agreement", "delivery"):
            positive = (r"我(?:确实|的确)?(?:向.{1,8})?借了|我(?:确认|承认|确实|认可).{0,9}(?:借了|是借款|借款事实)|我收到过?[^。；，\n]{0,24}借款"
                        if key == "agreement" else r"我(?:的确|确实|已经|已|确认|承认)?(?:收到|收到了|收过|收了)")
            if re.search(positive, case.defendant) and not re.search(DENY[key], case.defendant):
                detected = excerpt(case.defendant, positive, 120)
                ack_quote = detected
                override = case.ack_overrides.get(key, "")
                if override == "rejected":
                    ack_status = "rejected"
                else:
                    acknowledgment = detected
                    ack_status = "confirmed" if override == "confirmed" else "pending"
                    quotes["d"] = detected
                    laws.append("P92")
        yield Issue(key, quotes, pro, con, laws, flags, args, acknowledgment, ack_status, ack_quote)
