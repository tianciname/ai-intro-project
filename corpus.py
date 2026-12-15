"""公开案例整理工具。网络采集仅处理显式列出的法院网页，输出隔离待审草稿。"""
import argparse
import hashlib
import json
from html.parser import HTMLParser
from pathlib import Path
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener
from urllib.robotparser import RobotFileParser

from court.model import NoRedirect

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "private" / "review"
BOT = "CourtStudyBot"
LIMIT = 2_000_000
MARKERS = re.compile(
    r"(?P<hold>本院认为|法院认为|经审理查明|本院查明|法院查明|审理查明|法院经审理|法院审理|经审查认定|"
    r"本院认定|裁判结果|判决如下|裁判理由|法官说法|法院裁判|法院判决|判决结果|经审理|裁判要旨|裁判摘要|本院判决|审理结果|判令被告)"
    r"|(?P<p>原告[^，。；\n]{0,35}?(?:诉称|提出诉讼请求|起诉称|请求判令|主张|向本院提出诉讼请求))"
    r"|(?P<d>被告[^，。；\n]{0,35}?(?:答辩称|答辩意见|辩称|抗辩称|辩解称|未答辩|未到庭))"
)


class ArticleParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "footer", "noscript"):
            self.skip += 1
        if tag in ("p", "div", "br", "li", "tr", "h1", "h2", "h3"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "footer", "noscript") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def plain(html):
    parser = ArticleParser()
    parser.feed(html)
    return "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())


def mask(text):
    text = re.sub(r"(?<!\d)(?:\d{17}[\dXx]|\d{15}|1[3-9]\d{9}|\d{16,19})(?!\d)", "[号码已隐去]", text)
    return re.sub(r"(?:住址|住所在|身份证号|家庭地址|联系电话)[^，。；\n]+", "[信息已隐去]", text)


def split_document(text):
    """只输出候选段落，裁判标记之后的内容永远不自动回流到当事人陈述。"""
    roles = {"p": [], "d": []}
    hits = list(MARKERS.finditer(text))
    hold = ""
    for i, match in enumerate(hits):
        if match.lastgroup == "hold":
            hold = text[match.start():]
            break
        stop = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        roles[match.lastgroup].append(text[match.start():stop].strip())
    outcome_first = bool(hold and not any(roles.values()))
    status = "报道先披露裁判结果，请人工重建双方材料" if outcome_first else (
        "检测到双方候选陈述，请逐段核实" if all(roles.values()) else "未定位到双方完整陈述，请手工整理")
    if not any(roles.values()):
        hold = text
    return {"review_required": True, "status": status, "role_candidates": roles, "withheld_for_evaluation": hold,
            "warning": "请人工复核脱敏、角色边界、证据原文、适用时间与答案泄漏。此草稿不可直接导入庭审。"}


def download(url):
    request = Request(url, headers={"User-Agent": BOT+"/1.0 (educational, single document)"})
    with build_opener(NoRedirect()).open(request, timeout=8) as response:
        data = response.read(LIMIT+1)
        if len(data) > LIMIT:
            raise ValueError("页面过大")
        return data.decode(response.headers.get_content_charset() or "utf-8-sig", errors="replace")


def fetch(url):
    u = urlsplit(url)
    if u.scheme != "https" or u.netloc not in {"www.sdcourt.gov.cn", "rmft.court.gov.cn",
                                                "www.court.gov.cn", "cicc.court.gov.cn"}:
        raise ValueError("仅支持指定法院公开网站的 HTTPS 文章")
    robots = RobotFileParser()
    try:
        rules = download(f"https://{u.netloc}/robots.txt")
    except HTTPError as exc:
        # 无 robots 文件时只读取用户指定的单篇，不递归。拒绝访问或限流则停止。
        if exc.code != 404:
            raise
        rules = "User-agent: *\nDisallow:"
    if not re.search(r"(?im)^\s*user-agent\s*:", rules):
        raise ValueError("未读到可解析的站点规则，改用获准的本地副本")
    robots.parse(rules.splitlines())
    if not robots.can_fetch(BOT, url):
        raise ValueError("站点未允许读取该地址")
    time.sleep(max(2, robots.crawl_delay(BOT) or 0))
    body = plain(download(url))
    if len(body) < 120 or any(word in body for word in ("验证码", "系统繁忙", "访问过于频繁", "安全验证")):
        raise ValueError("未读取到正常公开文章")
    return body


def prepare(text, source):
    if not text.strip():
        raise ValueError("内容为空")
    masked = mask(text)
    key = hashlib.sha256(masked.encode()).hexdigest()
    entry = {"source": source, "sha256": key, **split_document(masked)}
    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / (key[:20] + ".json")
    if not dest.exists():
        dest.write_text(json.dumps(entry, indent=2, ensure_ascii=False), encoding="utf-8")
    print(entry["status"])
    return dest


RAG_BENCHMARK = [
    ("loan", "民间借贷约定利率超过一年期 LPR 四倍司法保护上限", {"L25"}),
    ("loan", "借款人未按期返还借款，出借人主张逾期利息与资金占用损失", {"C676", "L28"}),
    ("loan", "仅凭银行转账凭证起诉，被告抗辩系清偿旧债或其他债务", {"L16"}),
    ("loan", "自然人之间借款合同何时成立，实际交付款项的证明", {"C679"}),
    ("copyright", "作品上署名的自然人是否推定为作者，署名与相反证明", {"A12"}),
    ("copyright", "未经许可在信息网络上传播他人作品并删除权利管理信息", {"A53", "A10"}),
    ("copyright", "使用他人作品订立许可使用合同的授权范围与付酬标准", {"A25"}),
    ("general", "一方不履行合同义务构成违约，请求继续履行或赔偿损失", {"C577"}),
    ("general", "约定的违约金过分高于实际损失，请求适当减少违约金", {"C585"}),
    ("general", "承租人无正当理由拖欠租金，经催告后出租人解除租赁合同", {"C722"}),
    ("general", "向人民法院请求保护民事权利的三年诉讼时效期间", {"C188"}),
    ("general", "无法与原件核对的复印件或存疑电子数据能否单独认定事实", {"Z90"}),
]


def evaluate_rag(top_k: int = 5) -> dict:
    """法条检索的 Recall@k 与 MRR，样本为人工挑选的典型问句。"""
    from court.rag import get_law_retriever

    retriever = get_law_retriever()
    hits_at_k = 0
    reciprocal_rank = 0.0
    details = []
    for kind, query, expected in RAG_BENCHMARK:
        codes = [hit.doc_id for hit in retriever.search(query, kind=kind, top_k=top_k)]
        rank = next((index for index, code in enumerate(codes, 1) if code in expected), None)
        if rank is not None:
            hits_at_k += 1
            reciprocal_rank += 1.0 / rank
        details.append({"kind": kind, "query": query, "expected": sorted(expected),
                        "top": codes, "rank": rank})
    total = len(RAG_BENCHMARK)
    return {"mode": retriever.index.mode, "total": total,
            "recall_at_k": round(hits_at_k / total, 4),
            "mrr": round(reciprocal_rank / total, 4), "details": details}


def main():
    parser = argparse.ArgumentParser(description="听讼 · 案例整理和回测")
    args = parser.add_mutually_exclusive_group(required=True)
    args.add_argument("--file", type=Path, help="获准使用的 UTF-8 TXT 或 HTML")
    args.add_argument("--url", help="单篇公开法院文章，先检查站点规则")
    args.add_argument("--evaluate", action="store_true", help="只运行已人工整理的样本")
    args.add_argument("--evaluate-rag", action="store_true", help="评估法条检索 Recall@5 与 MRR")
    cmd = parser.parse_args()
    if cmd.evaluate:
        from court.server import PUBLIC, replay
        for key in PUBLIC:
            r = replay(key)
            print(key, r["target"]["check"], "符合预设" if r["matched"] else "未匹配",
                  "\n  系统：", r["report"]["headline"], "\n  参照：", r["target"]["result"])
        return
    if cmd.evaluate_rag:
        res = evaluate_rag(top_k=5)
        print(f"RAG 模式: {res['mode']} | 样本 {res['total']} | Recall@5: {res['recall_at_k']:.2%} | MRR: {res['mrr']:.4f}")
        for item in res["details"]:
            mark = f"命中 #{item['rank']}" if item["rank"] else "未命中"
            print(f"  [{item['kind']}] {mark} | 期望 {item['expected']} | 召回 {item['top']} | {item['query']}")
        return
    try:
        if cmd.file:
            if cmd.file.stat().st_size > LIMIT or cmd.file.suffix.lower() not in (".html", ".htm", ".txt"):
                raise ValueError("仅处理 2 MB 内的 TXT / HTML")
            text = cmd.file.read_text(encoding="utf-8-sig")
            source = cmd.file.name
            if cmd.file.suffix.lower() != ".txt":
                text = plain(text)
        else:
            text, source = fetch(cmd.url), cmd.url
        print("待人工复核　", prepare(text, source))
    except (OSError, ValueError) as error:
        parser.exit(1, f"未整理材料。{error}\n")


if __name__ == "__main__":
    main()
