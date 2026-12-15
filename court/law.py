"""按争点查表。规则卡只是条文摘要，完整文本以来源页为准。"""
from dataclasses import asdict, dataclass
from datetime import date
from functools import lru_cache
import json
from pathlib import Path

VERSIONS_PATH = Path(__file__).resolve().parents[1] / "data" / "law_versions.json"

CIVIL = ("民法典", "2021-01-01 施行", "https://www.stats.gov.cn/gk/tjfg/xgfxfg/202503/t20250312_1958939.html")
PROCEDURE = ("民诉法解释", "2022 年修正", "https://www.court.gov.cn/fabu/xiangqing/353651.html")
LENDING = ("民间借贷司法解释", "2020 年第二次修正", "https://cicc.court.gov.cn/html/1/380/385/12844.html")
PROOF = ("民事诉讼证据规定", "2019 年修正", "https://www.court.gov.cn/zixun/xiangqing/212721.html")


def article(source, number, summary):
    title, version, url = source
    return dict(title=title, source=title, number=number, version=version, url=url, summary=summary)


COPYRIGHT = ("著作权法", "2020 年修正", "https://wb.flk.npc.gov.cn/flfg/PDF/3d00c03d87cf4863878081a3e1b54638.pdf")
LAWS = {
    "A3": article(COPYRIGHT, 3, "审查对象是否为有独创性、能以一定形式表现的智力成果。美术作品属于列举类型。"),
    "A10": article(COPYRIGHT, 10, "区分署名、复制、发行、信息网络传播等具体权利，并核对被诉行为对应的权利。"),
    "A11": article(COPYRIGHT, 11, "著作权一般归作者。应结合具体创作过程与法定例外，查明作者及主体资格。"),
    "A24": article(COPYRIGHT, 24, "法定限制情形须逐项核对，并审查署名、作品名称、正常使用及权利人的合法利益等条件。"),
    "A54": article(COPYRIGHT, 54, "核对实际损失、违法所得及权利使用费的证据。难以计算时还需结合侵权情节审查法定赔偿。"),
    "P90": article(PROCEDURE, 90, "原则上，提出请求或者反驳所依据的事实要有证据。证据不足的风险由负举证责任的一方承担，法律另有规定除外。"),
    "P91": article(PROCEDURE, 91, "主张法律关系存在的一方通常举证证明其基础事实。主张变更、消灭或权利受妨害的一方通常就相应事实举证。"),
    "P92": article(PROCEDURE, 92, "当事人在庭审或有关诉讼文书中明确承认对己不利的事实，可能影响对方的举证要求。须审查法定例外及是否与查明事实相符。模拟输入本身不产生这种效力。"),
    "P108": article(PROCEDURE, 108, "一般民事事实的认定要结合全案审查是否具有高度可能性。反驳致真伪不明及特别证明标准须单独考虑。"),
    "E93": article(PROOF, 93, "审查电子数据真实性要综合考虑系统条件、形成与保存过程、完整性、提取方式和经手主体等因素。"),
    "C667": article(CIVIL, 667, "借款关系包含借入款项及到期返还的安排。需要区分借贷与赠与、代付等其他资金往来。"),
    "C675": article(CIVIL, 675, "有还款期限的按约返还。期限不明且按第五百一十条仍不能确定时，出借人可以催告在合理期限内返还。"),
    "C679": article(CIVIL, 679, "自然人之间，借款合同在出借人提供借款时成立。"),
    "C680": article(CIVIL, 680, "不得高利放贷。未约定借期利息一般按无息处理。自然人之间约定不明且无法补充确定时，按本条审查。逾期利息另论。"),
    "L2": article(LENDING, 2, "出借人起诉时应提供债权凭证以及其他能够证明借贷关系的证据。结合具体案情判断证明力。"),
    "L15": article(LENDING, 15, "仅凭债权凭证起诉且对方主张已经还款时，先审查还款证据，再审查债权存续。若对方合理说明未实际借款，需结合交付等情况综合判断。"),
    "L16": article(LENDING, 16, "仅凭金融机构转账凭证起诉且对方称系清偿旧债或其他债务时，对方须为该抗辩举证，提供相应证据后原告仍须证明借贷成立。"),
}


def _merge_corpus():
    """把 data/law_corpus.jsonl 的条文并入规则表。已收录的条目保留本项目摘要。"""
    path = Path(__file__).resolve().parents[1] / "data" / "law_corpus.jsonl"
    try:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        return 0
    added = 0
    for row in rows:
        code = row.get("code")
        if not code or code in LAWS:
            continue
        LAWS[code] = dict(title=row["title"], source=row["title"], number=row["number"],
                          version=row["version"], url=row["url"], summary=row["summary"],
                          keywords=row.get("keywords", ""), domain=row.get("domain", []))
        added += 1
    return added


_merge_corpus()


@lru_cache
def _sources():
    """按法源汇总版本区间，最新的在前。缺失文件时返回空表，不阻断庭审。"""
    try:
        raw = json.loads(VERSIONS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {name: sorted(rows, key=lambda row: row["from"], reverse=True)
            for name, rows in raw.items()}


def source_of(entry):
    """把条文归到登记过的法源名。允许语料使用全称（如最高人民法院关于……的规定）。"""
    title = entry.get("source") or entry["title"]
    for name in _sources():
        for alias in {name, name.replace("司法解释", "")}:
            if alias and (alias == title or alias in title or title in alias):
                return name
    return title


def applicable(code, when=None):
    """按关键事实发生日判断条文适用版本。when 为空时只标注现行版本。"""
    entry = LAWS.get(code)
    if entry is None:
        raise KeyError(code)
    rows = _sources().get(source_of(entry)) or []
    base = dict(code=code, title=entry["title"], number=entry["number"], url=entry["url"])
    if not rows:
        return base | dict(version=entry["version"], status="unknown", effective_from=None,
                           note="未登记版本区间，请按来源页核实施行与失效时间。")
    latest = rows[0]
    if when is None:
        return base | dict(version=latest["version"], status="unknown", effective_from=latest["from"],
                           note="未填写关键事实发生日，先按现行版本展示。")
    day = when if isinstance(when, date) else date.fromisoformat(str(when))
    for index, row in enumerate(rows):
        start = date.fromisoformat(row["from"])
        end = date.fromisoformat(row["to"]) if row.get("to") else None
        if day >= start and (end is None or day < end):
            current = index == 0
            note = ("案件发生时适用该版本。" if current
                    else f"案件发生在{row['version']}期间，现行版本为{latest['version']}。")
            return base | dict(version=row["version"], status="current" if current else "superseded",
                               effective_from=row["from"], note=note)
    earliest = rows[-1]
    return base | dict(version=earliest["version"], status="not_yet", effective_from=earliest["from"],
                       note="发生日早于已登记的施行日期，请人工核对当时有效的文本。")


@dataclass(frozen=True)
class TopicSpec:
    title: str
    question: str
    owner: str
    laws: tuple[str, ...]
    ask: str
    check: str
    cues: str


TOPICS = {
    "creation": TopicSpec("作品与权属", "主张保护的表达由谁创作，权属如何证明？", "p", ("A3", "A11", "P91"),
        "核对创作底稿、修改记录、发布时间及署名。区分创作选择、通用素材和工具默认输出。",
        "哪些可观察的表达来自作者的具体取舍？发布账户与主张人如何对应？",
        r"创作|独创|生成|作品|作者|权属|署名|权利人|发布|提示词"),
    "publication": TopicSpec("被诉使用", "被诉行为是否使用了受保护的具体表达？", "p", ("A10", "P90"),
        "并列核对两份作品、首次发布及被诉页面，区分共同题材、相似细节与独立表达。",
        "请具体指出相同部分，区分题材与表达，并说明对应的使用行为和权利。", r"使用|配图|相似|传播|水印|转载|复制|画面|图案|侵权|销售"),
    "damages": TopicSpec("责任与损失", "请求的救济及其金额有哪些独立依据？", "p", ("A54", "P90"),
        "补充许可交易、损失或获利资料，区分权属证明与赔偿计算。未提供精确损失不等于不能请求赔偿。",
        "索赔数额基于什么交易、损失或使用范围？有无合理费用凭据？", r"请求|损失|赔偿|元|获利|道歉|许可费|报酬"),
    "license": TopicSpec("授权与例外", "是否有许可、法定限制或其他独立抗辩？", "d", ("A24", "P91"),
        "核对许可链条、目的、比例与署名情况，逐项检查是否满足所主张的例外。",
        "使用的具体依据是什么，范围与授权或法定情形如何对应？", r"授权|许可|合理使用|引用|来源|用途|商业|例外|非营利"),

    "agreement": TopicSpec("借款合意", "双方是否就借款和返还达成合意？", "p", ("C667", "L2", "P91"),
        "补充借条原件或借款前后的完整对话，标明收款人承诺返还的原话。",
        "收款人在哪一句明确同意返还？能否排除赠与、代付或其他往来？",
        r"借条|借据|借款|借给|出借|借钱|借了|周转|赠与|投资|货款|代付|旧债|借贷|借我"),
    "delivery": TopicSpec("实际交付", "出借款项是否实际交付给借款人？", "p", ("C679", "P90"),
        "补充双方账户对应关系、完整流水或现金交接记录，核对款项是否到账、撤回或退回。",
        "收款账户由谁控制？这笔交付款项能否与案涉约定逐笔对应？",
        r"转[账帐]|交付|收到|到账|收款|现金|打款|支付|汇款|回单|流水|微信支付"),
    "term": TopicSpec("期限届满", "还款义务是否已到期？", "p", ("C675", "P90"),
        "核对约定的还款日期及展期记录。期限仍不明时，补充催告送达和合理期限经过的材料。",
        "约定的还款日在哪里？是否另有展期，或尚需核对催告到达时间？",
        r"到期|期限|催[还收讨告款]|归还日期|展期|还款日|[日月号周天年]内.{0,4}还|[日月号]前.{0,4}还|届满|逾期"),
    "repaid": TopicSpec("已还款", "是否已全部或部分清偿这笔借款？", "d", ("P91", "P90"),
        "核对收款确认和还款流水，逐笔列明本金、利息、其他往来及尚欠余额。",
        "该笔付款对应哪一笔债务？有无对账记录说明是部分还款还是全部结清？",
        r"已.{0,5}还|还[了清过款]|清偿|结清|抵销|抵扣|归还|偿还|未还|没还|无力还"),
    "interest": TopicSpec("借期利息", "双方是否有明确的借期计息约定？", "p", ("C680", "P90"),
        "区分借期利息和逾期利息。补充利率、起止时间及原始约定，另核适用的利率上限。",
        "该约定指借期还是逾期？利率和计息区间由哪些原始记录支持？",
        r"利息|月息|年息|利率|无息|计息|利钱|付息|本息|还息"),
    "basis": TopicSpec("请求基础", "双方关系和请求所依据的事实能否对应？", "p", ("P90", "P91"),
        "补充协议、往来记录及主体信息，明确每项请求的事实基础。", "哪份材料能证明当事人的身份和具体约定？", r"合同|约定|签订|协议|委托|合作|关系|购买|请求|要求"),
    "breach": TopicSpec("责任事实", "主张对方承担责任的具体行为是否有材料支持？", "p", ("P90", "P108"),
        "按日期整理行为记录、履行凭证和通知，明确具体争议行为。", "材料能否对应到对方的特定行为和发生时间？", r"未|拒绝|行为|履行|违约|侵害|交付|拖欠|发生|损坏"),
    "loss": TopicSpec("请求范围", "请求范围及其与争议行为的联系是否有依据？", "p", ("P90", "P108"),
        "逐项列出请求内容、计算依据和关联材料。", "如何核对每项请求的范围和关联性，是否有重复计算？", r"损失|赔|金额|费用|价款|元|发票|支付|返还"),
    "excuse": TopicSpec("抗辩事实", "被告提出的独立抗辩事实是否有材料支持？", "d", ("P91", "P90"),
        "区分单纯否认和独立抗辩，补充支持权利变更、消灭等事实的记录。", "该抗辩如何影响原请求，是否有可核对的原件？", r"已|抗辩|免责|履行|结清|抵销|解除|退还|时效"),
}


def topics_for(kind):
    if kind == "copyright":
        return ("creation", "publication", "damages", "license")
    return ("agreement", "delivery", "term", "repaid", "interest") if kind == "loan" else ("basis", "breach", "loss", "excuse")


def cited_codes(kinds=("loan", "general", "copyright")):
    """某类案由会引用到的条文代码，供版本核对与界面展示。"""
    return sorted({code for kind in kinds for key in topics_for(kind) for code in TOPICS[key].laws})


def catalog():
    return dict(laws=LAWS, topics={k: asdict(v) for k, v in TOPICS.items()},
                groups={k: topics_for(k) for k in ("loan", "general", "copyright")})


_missing = {code for spec in TOPICS.values() for code in spec.laws} - set(LAWS)
if _missing:  # 争点引用了未登记的条文，说明语料与规则表脱节，导入即报错。
    raise RuntimeError("争点引用了未登记的条文：" + "、".join(sorted(_missing)))
