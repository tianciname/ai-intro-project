"""法律检索精排与引用解析器：字段加权、精确法条直达、口语同义词与窄范围条文精确降噪。"""

from __future__ import annotations

import re

TITLE_ALIASES: dict[str, tuple[str, ...]] = {
    "民法典": ("中华人民共和国民法典", "民法典"),
    "著作权法": ("中华人民共和国著作权法", "著作权法"),
    "民事诉讼法": ("中华人民共和国民事诉讼法", "民事诉讼法"),
    "电子签名法": ("中华人民共和国电子签名法", "电子签名法"),
    "民诉法解释": ("最高人民法院关于适用《中华人民共和国民事诉讼法》的解释", "民事诉讼法解释", "民诉法解释"),
    "民间借贷司法解释": ("最高人民法院关于审理民间借贷案件适用法律若干问题的规定", "民间借贷规定", "民间借贷司法解释"),
    "民事诉讼证据规定": ("最高人民法院关于民事诉讼证据的若干规定", "民事诉讼证据规定"),
    "合同编通则司法解释": (
        "最高人民法院关于适用《中华人民共和国民法典》合同编通则若干问题的解释",
        "最高人民法院关于适用〈中华人民共和国民法典〉合同编通则若干问题的解释",
        "合同编通则若干问题的解释",
        "合同编通则解释",
        "合同编通则司法解释",
    ),
    "民法典时间效力规定": (
        "最高人民法院关于适用《中华人民共和国民法典》时间效力的若干规定",
        "最高人民法院关于适用〈中华人民共和国民法典〉时间效力的若干规定",
        "时间效力的若干规定",
        "民法典时间效力规定",
    ),
    "担保制度司法解释": (
        "最高人民法院关于适用《中华人民共和国民法典》有关担保制度的解释",
        "最高人民法院关于适用〈中华人民共和国民法典〉有关担保制度的解释",
        "有关担保制度的解释",
        "担保制度解释",
        "担保制度司法解释",
    ),
    "著作权民事纠纷司法解释": (
        "最高人民法院关于审理著作权民事纠纷案件适用法律若干问题的解释",
        "著作权民事纠纷案件适用法律若干问题的解释",
        "著作权民事纠纷司法解释",
    ),
    "信息网络传播权规定": (
        "最高人民法院关于审理侵害信息网络传播权民事纠纷案件适用法律若干问题的规定",
        "侵害信息网络传播权民事纠纷案件",
        "信息网络传播权规定",
    ),
    "买卖合同司法解释": (
        "最高人民法院关于审理买卖合同纠纷案件适用法律问题的解释",
        "买卖合同纠纷案件适用法律问题的解释",
        "买卖合同司法解释",
    ),
}

LEGAL_SYNONYMS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("砍头息", "预先扣", "预扣利息"), "预先在本金中扣除利息 实际出借金额"),
    (("利滚利", "复利", "利息滚本"), "前期借款本息结算 利息计入后期本金 总本息上限"),
    (("先息后本", "抵充", "冲抵"), "清偿抵充 实现债权费用 利息 主债务"),
    (("霸王条款", "默认勾选", "弹窗条款", "免责条款"), "格式条款 提示义务 说明义务 电子合同"),
    (("老公借钱", "老婆不知道", "配偶借款", "共债"), "夫妻共同债务 共债共签 家庭日常生活需要 共同生产经营"),
    (("保人", "担保过期", "担保人免责", "脱保"), "保证期间 六个月 保证责任 借新还旧"),
    (("约稿", "画师", "委托画", "外包设计"), "受委托创作 委托作品 著作权归属 受托人"),
    (("盗图", "网图", "洗稿", "去水印"), "信息网络传播权 权利管理信息 著作权"),
    (("改期", "延期送货", "口头变更"), "合同变更 内容约定不明确 推定为未变更"),
    (("拒绝交出", "不交账本", "拒不提供", "藏匿证据"), "控制证据 无正当理由拒不提交 举证妨碍"),
    (("电子借条", "电子签章", "网签"), "数据电文原件 可靠电子签名 同等法律效力"),
    (("笔迹鉴定", "鉴定费", "不配合鉴定"), "申请鉴定 预交鉴定费用 举证不能"),
    (("第三人原因", "上游违约", "供应商延误"), "第三人的原因造成违约 承担违约责任"),
    (("定金", "订金", "押金"), "定金性质 违约定金 定金罚则 双倍返还"),
)

# 仅在特定窄适用情境下触发的特殊条款：若查询未命中任何触发词，精排阶段温和降噪，防止靠常见词（借款/作品/合同）挤占基础法条。
NARROW_SCOPE_TRIGGERS: dict[str, tuple[str, ...]] = {
    "C677": ("提前", "提前还", "提前返还", "实际期间"),
    "L31": ("提前", "提前还", "提前偿还", "实际期间"),
    "C678": ("展期", "宽限", "延期还款"),
    "C673": ("改变用途", "按约定用途", "挪用"),
    "A18": ("职务", "工作任务", "物质技术条件", "入职", "员工"),
    "A13": ("合作创作", "合作作者", "共同创作", "合著"),
    "A16": ("改编", "翻译", "汇编", "演绎"),
    "L12": ("集资", "职工", "内部筹资"),
    "L21": ("网贷", "贷款平台", "媒介服务"),
    "L24": ("买卖合同担保", "让与担保", "过户担保"),
    "DB68": ("让与担保", "形式上转移", "折价", "拍卖", "优先受偿"),
    "DB7": ("越权担保", "公司担保", "对外担保", "公司决议", "股东会"),
    "DB16": ("新贷", "旧贷", "借新还旧"),
    "C718": ("转租", "次承租"),
    "C712": ("维修", "修缮", "漏水"),
    "C590": ("不可抗力", "地震", "洪水", "自然灾害"),
    "C154": ("恶意串通",),
    "C147": ("重大误解",),
    "C148": ("欺诈",),
    "C150": ("胁迫",),
    "C151": ("显失公平", "危困"),
    "C535": ("代位权", "怠于行使"),
    "P115": ("单位证明", "单位出具", "公章"),
    "Z91": ("公文书证", "档案部门"),
    "C995": ("人格权", "名誉", "肖像", "姓名"),
    "C1000": ("消除影响", "恢复名誉", "赔礼道歉", "公告执行"),
}

_BOILERPLATE_TERMS = frozenset({
    "借款", "借款人", "出借人", "贷款人", "合同", "当事人", "人民法院", "法院",
    "应当", "规定", "作品", "著作权", "权利", "可以", "或者", "其他", "有关",
    "事实", "证据", "主张", "请求", "民事", "法律", "情形", "按照", "约定",
})

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}


def cn_to_int(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    if not text:
        return None
    total = 0
    current = 0
    has_unit = False
    for ch in text:
        if ch in _CN_DIGITS:
            current = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            has_unit = True
            unit = _CN_UNITS[ch]
            if current == 0:
                current = 1
            total += current * unit
            current = 0
        else:
            return None
    return total + current if (has_unit or current or text in ("零", "〇")) else None


def expand_legal_query(query: str) -> str:
    """将常见口语/实务表达无损扩展为法条标准检索词，保留原查询词。"""
    q = (query or "").strip()
    if not q:
        return ""
    extras: list[str] = []
    for triggers, expansion in LEGAL_SYNONYMS:
        if any(t in q for t in triggers):
            extras.append(expansion)
    return f"{q} {' '.join(extras)}" if extras else q


def extract_exact_citations(query: str, records: dict[str, dict]) -> list[str]:
    """识别查询中的精确法条代码（如 C568/HT65）或名称+条号（如《民法典》第五百六十八条）。"""
    if not query or not records:
        return []
    hits: list[str] = []
    for code in re.findall(r"(?<![A-Za-z0-9])([A-Za-z]{1,2}\d+)(?![0-9A-Za-z])", query):
        up = code.upper()
        if up in records and up not in hits:
            hits.append(up)

    # 匹配《名称》第X条 或 名称第X条（支持阿拉伯与中文数字）
    for code, rec in records.items():
        if code in hits:
            continue
        title = str(rec.get("title", "")).strip("《》")
        num_str = str(rec.get("number", ""))
        if not (title and num_str and num_str.isdigit()):
            continue
        target_num = int(num_str)
        aliases = TITLE_ALIASES.get(title, (title,))
        for alias in aliases:
            pos = query.find(alias)
            if pos == -1:
                continue
            window = query[pos : pos + len(alias) + 18]
            if re.search(r"第\s*" + re.escape(num_str) + r"\s*条", window):
                hits.append(code)
                break
            cn_match = re.search(r"第\s*([零〇一二两三四五六七八九十百千]+)\s*条", window)
            if cn_match and cn_to_int(cn_match.group(1)) == target_num:
                hits.append(code)
                break
    return hits


def _field_overlap_bonus(query_tokens: list[str], rec: dict) -> float:
    if not query_tokens:
        return 0.0
    q_distinct = [t for t in dict.fromkeys(query_tokens) if len(t) >= 2 and t not in _BOILERPLATE_TERMS]
    if not q_distinct:
        q_distinct = [t for t in dict.fromkeys(query_tokens) if len(t) >= 2]
    kw_text = str(rec.get("keywords", "")).lower()
    sum_text = str(rec.get("summary", "")).lower()
    kw_hits = sum(1 for t in q_distinct if t in kw_text)
    sum_hits = sum(1 for t in q_distinct if t in sum_text)
    return 0.14 * kw_hits + 0.04 * sum_hits


def rerank_law_hits(
    query: str,
    candidates: list,
    records: dict[str, dict],
    tokenize_fn,
    *,
    kind: str = "general",
    top_k: int = 5,
    hit_factory=None,
) -> list:
    """结合精确法条直达、关键词字段命中率、窄范围触发词门控与权威度进行精排。"""
    if not candidates and not records:
        return []
    exact_codes = extract_exact_citations(query, records)
    allowed = {kind, "procedure"}
    by_id: dict[str, object] = {h.doc_id: h for h in candidates}

    if hit_factory is None and candidates:
        hit_factory = type(candidates[0])

    # 将精确点名的法条注入候选池（仍遵守领域隔离）
    for code in exact_codes:
        if code in by_id or code not in records:
            continue
        rec = records[code]
        if not (set(rec.get("domain", [])) & allowed):
            continue
        if hit_factory is not None:
            by_id[code] = hit_factory(code, 1.0, rec["summary"], rec)

    if not by_id:
        return []

    max_base = max((h.score for h in by_id.values()), default=1.0) or 1.0
    q_tokens = tokenize_fn(query)
    scored: list[tuple[float, object]] = []
    q_lower = query.lower()

    for code, hit in by_id.items():
        rec = hit.meta or records.get(code, {})
        norm_base = hit.score / max_base
        kw_bonus = _field_overlap_bonus(q_tokens, rec)
        domain_bonus = 0.08 if kind in rec.get("domain", []) else 0.0
        auth_bonus = 0.03 * float(rec.get("authority_score", 0.9))
        score = norm_base + kw_bonus + domain_bonus + auth_bonus

        if code in exact_codes:
            score += 3.0
        elif code in NARROW_SCOPE_TRIGGERS:
            triggers = NARROW_SCOPE_TRIGGERS[code]
            if not any(tr in q_lower for tr in triggers):
                score *= 0.35

        scored.append((round(score, 4), hit))

    scored.sort(key=lambda item: item[0], reverse=True)
    result = []
    for final_score, hit in scored[:top_k]:
        if hit_factory is not None:
            result.append(hit_factory(hit.doc_id, round(final_score * max_base, 4), hit.text, hit.meta))
        else:
            result.append(hit)
    return result
