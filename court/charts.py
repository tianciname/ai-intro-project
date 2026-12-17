"""庭审分析用的纯 SVG 图表，不依赖绘图库，服务端和浏览器都能直接渲染。"""
from html import escape


STATE_COLORS = {
    "covered": "#3f7d5c",
    "conflict": "#b8863c",
    "pending": "#b8863c",
    "missing": "#a44a45",
    "idle": "#8a93a8",
}


def short(value, limit):
    value = str(value or "")
    return value if len(value) <= limit else value[: limit - 1] + "…"


def score_chart(report, caption="争点证据力评估"):
    """把各争点的证据力分值画成横向条形图。"""
    findings = [item for item in (report.get("findings") or []) if item.get("evidence_score")]
    if not findings:
        return ""
    width, row_h, top = 720, 46, 58
    height = top + row_h * len(findings) + 26
    bar_x, bar_w = 190, 430
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="18" y="30" font-size="19" font-weight="700" fill="#202638">{escape(caption)}</text>',
        f'<text x="18" y="49" font-size="12" fill="#606a80">横条为单项争点的证据力参考分（0–100），不代表全案胜负</text>',
    ]
    for index, finding in enumerate(findings[:8]):
        score = finding["evidence_score"]
        value = max(0, min(100, int(score.get("score", 0))))
        state = finding.get("state", "idle")
        color = STATE_COLORS.get(state, "#8a93a8")
        y = top + index * row_h
        title = escape(short(finding.get("title") or finding.get("key") or "争点", 11))
        label = escape(str(score.get("level") or ""))
        parts.extend([
            f'<text x="18" y="{y + 22}" font-size="13" fill="#202638">{title}</text>',
            f'<rect x="{bar_x}" y="{y + 6}" width="{bar_w}" height="22" rx="6" fill="#eef1f8"/>',
            f'<rect x="{bar_x}" y="{y + 6}" width="{round(bar_w * value / 100, 1)}" height="22" rx="6" fill="{color}"/>',
            f'<text x="{bar_x + bar_w + 14}" y="{y + 22}" font-size="13" font-weight="700" fill="{color}">{value} 分 · {label}</text>',
        ])
    parts.append("</svg>")
    return "".join(parts)