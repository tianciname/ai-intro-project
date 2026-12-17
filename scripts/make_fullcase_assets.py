"""生成「全功能演示案」的合成演示素材（图片 / PDF / CSV / TXT）。

所有素材均为本机合成的教学演示数据，不对应真实人物或真实案件。
运行：.venv\\Scripts\\python.exe scripts\\make_fullcase_assets.py
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "web" / "exhibits"
OUT.mkdir(parents=True, exist_ok=True)
FONT = "C:/Windows/Fonts/msyh.ttc"
BOLD = "C:/Windows/Fonts/msyhbd.ttc" if Path("C:/Windows/Fonts/msyhbd.ttc").exists() else FONT


def font(size, bold=False):
    return ImageFont.truetype(BOLD if bold else FONT, size)


def centered(draw, box, text, size, fill="#1b2440", bold=False):
    f = font(size, bold)
    x0, y0, x1, y1 = box
    b = draw.textbbox((0, 0), text, font=f)
    draw.text((x0 + (x1 - x0 - (b[2] - b[0])) / 2, y0 + (y1 - y0 - (b[3] - b[1])) / 2),
              text, font=f, fill=fill)


def page(title, lines, footer="本素材为教学演示合成件，不对应真实案件"):
    img = Image.new("RGB", (1000, 1320), "#f4f1e8")
    d = ImageDraw.Draw(img)
    d.rectangle((36, 36, 964, 1284), outline="#b9ad94", width=2)
    d.rectangle((36, 36, 964, 150), fill="#253252")
    d.text((78, 68), title, font=font(42, True), fill="white")
    y = 205
    for line in lines:
        if isinstance(line, tuple):
            text, size, color, gap = line
        else:
            text, size, color, gap = line, 31, "#222b3a", 58
        if text.startswith("## "):
            d.text((82, y), text[3:], font=font(34, True), fill="#1f3b75")
            y += 62
        else:
            d.text((82, y), text, font=font(size), fill=color)
            y += gap
            if y > 1200:
                break
    d.text((70, 1245), footer, font=font(22), fill="#7c7364")
    return img


def save_jpg(img, name):
    img.save(OUT / name, "JPEG", quality=92)


# E02 借条照片
iou = page("借  条", [
    "出借人：周明（身份证号略）",
    "借款人：林海（身份证号略）",
    "",
    "今因经营周转需要，向出借人周明借款人民币",
    ("壹拾万元整（¥100,000.00）。", 35, "#8a1f1f", 72),
    "",
    "借款期限：自 2024 年 1 月 5 日起至 2025 年 1 月 4 日止。",
    "借期内年利率：6%。到期一次性归还本金及利息。",
    "本金分三笔支付，以出借人银行转账记录为准。",
    "",
    "借款人（签名）：林海",
    "日期：2024 年 1 月 5 日",
])
d = ImageDraw.Draw(iou)
d.ellipse((740, 905, 910, 1010), outline="#b33a3a", width=4)
centered(d, (740, 905, 910, 1010), "林海", 32, "#b33a3a", True)
save_jpg(iou, "fullcase-iou.jpg")

# E03 银行转账回单截图
receipt = Image.new("RGB", (1000, 1320), "#eef2f8")
d = ImageDraw.Draw(receipt)
d.rectangle((48, 48, 952, 1272), fill="white", outline="#c8d4e8", width=2)
d.rectangle((48, 48, 952, 168), fill="#1e4d8c")
d.text((84, 86), "网上银行电子回单（演示合成）", font=font(40, True), fill="white")
rows = [
    ("付款人", "周明"), ("收款人", "林海"), ("交易时间", "2024-01-05 10:12"),
    ("转账金额", "¥50,000.00"), ("附言", "借款（合同项下第一笔）"),
    ("交易状态", "交易成功"), ("流水号", "DEMO202401050001"),
]
y = 220
for k, v in rows:
    d.text((88, y), k, font=font(28), fill="#6b7890")
    d.text((300, y), v, font=font(32, True), fill="#1b2440")
    d.line((84, y + 56, 916, y + 56), fill="#e3e9f2", width=2)
    y += 76
d.text((88, 800), "同一账户其他交易日汇总（演示）：", font=font(30, True), fill="#1f3b75")
for i, line in enumerate([
    "2024-02-10  周明 → 林海  ¥30,000.00  附言：借款（第二笔）",
    "2024-03-15  周明 → 林海  ¥20,000.00  附言：借款（第三笔）",
    "2024-06-30  林海 → 周明  ¥10,000.00  附言：还款",
    "2024-09-30  林海 → 周明  ¥5,000.00   附言：还款",
]):
    d.text((96, 868 + i * 66), line, font=font(27), fill="#26324a")
d.text((80, 1220), "本回单为教学演示合成件，不具真实银行凭证效力", font=font(22), fill="#8a94a8")
save_jpg(receipt, "fullcase-transfer-receipt.jpg")

# E05 微信催款聊天截图
chat = Image.new("RGB", (1000, 1320), "#e9edf4")
d = ImageDraw.Draw(chat)
d.rectangle((48, 48, 952, 168), fill="#2f3b52")
centered(d, (48, 48, 952, 168), "周明与林海的聊天记录（演示合成）", 34, "white", True)
msgs = [
    ("2024-12-20 19:42", "林海", "周哥，今年生意回款慢，剩下的本金再宽限我一段时间。", "left"),
    ("2024-12-20 19:50", "周明", "合同 1 月 4 日就到期了。你只还了 1 万 5，还差 8 万 5 本金和利息。", "right"),
    ("2024-12-20 20:03", "林海", "1 万 5 我认，流水里都有。3 月那 2 万不是借款，是之前货款抵扣。", "left"),
    ("2024-12-20 20:10", "周明", "3 月 15 日转账附言写的是借款第三笔，聊天里你也确认过。", "right"),
    ("2024-12-20 20:18", "林海", "现金还的 1 万你要给我算上，我有收条。", "left"),
    ("2024-12-20 20:25", "周明", "收条签名跟你平时签的不一样，而且你电话里只说还过 1 万 5。", "right"),
]
y = 230
for time_text, who, body, side in msgs:
    d.text((76 if side == "left" else 520, y), who + " · " + time_text, font=font(21), fill="#7a869c")
    bubble = "#ffffff" if side == "left" else "#c9f0c4"
    f = font(28)
    # simple 3-line wrap
    lines, cur = [], ""
    for ch in body:
        if len(cur) >= 18:
            lines.append(cur); cur = ""
        cur += ch
    if cur: lines.append(cur)
    h = 28 + len(lines) * 38
    x0 = 70 if side == "left" else 355
    x1 = 645 if side == "left" else 930
    d.rounded_rectangle((x0, y + 32, x1, y + 32 + h), radius=16, fill=bubble, outline="#d8dfea")
    yy = y + 44
    for line in lines:
        d.text((x0 + 18, yy), line, font=f, fill="#1c2538")
        yy += 38
    y += h + 76
d.text((80, 1244), "截图为教学演示合成件，完整原始数据以 CSV 流水与录音为准", font=font(22), fill="#7c8799")
save_jpg(chat, "fullcase-wechat.jpg")

# E07 现金还款收条
cash = page("收  条", [
    "今收到林海现金还款人民币",
    ("壹万元整（¥10,000.00）。", 36, "#8a1f1f", 78),
    "",
    "收款人：周明（签名处字迹为“周明”）",
    "日期：2024 年 12 月 20 日",
    "",
    "## 被告主张",
    "该 1 万元为额外现金还款，应从尚欠本金中扣除。",
    "## 原告质证意见",
    "签名笔迹与原告平时签名差异明显，且原告否认出具；",
    "被告亦未能提供取现记录或见证人。",
])
save_jpg(cash, "fullcase-cash-receipt.jpg")

# E01 借款合同 PDF（用图片页生成 PDF，保证中文正常显示）
contract = page("借款合同（演示合成）", [
    "甲方（出借人）：周明        乙方（借款人）：林海",
    "",
    "## 第一条  借款金额与交付",
    "甲方向乙方出借人民币 100,000.00 元，分三笔转入乙方账户：",
    "2024-01-05 50,000 元；2024-02-10 30,000 元；2024-03-15 20,000 元。",
    "",
    "## 第二条  借款期限",
    "借期自 2024 年 1 月 5 日至 2025 年 1 月 4 日。",
    "",
    "## 第三条  利息",
    "借期内年利率 6%，到期一次性还本付息。逾期按同期一年期",
    "贷款市场报价利率（LPR）计算逾期利息。",
    "",
    "## 第四条  还款与争议解决",
    "乙方还款应用于冲抵到期利息及本金；发生争议由合同签订地",
    "人民法院管辖。",
    "",
    "甲方签字：周明        乙方签字：林海",
    "签订日期：2024 年 1 月 5 日",
])
contract.save(OUT / "fullcase-loan-contract.pdf", "PDF", resolution=140)

# E04 银行流水 CSV（UTF-8 BOM，支持代码分析 transfers / timeline）
csv_text = """id,amount,date,event,note
T001,50000.00,2024-01-05,原告向被告转账,合同项下第一笔
T002,30000.00,2024-02-10,原告向被告转账,合同项下第二笔
T003,20000.00,2024-03-15,原告向被告转账,合同项下第三笔
T001,50000.00,2024-01-05,同一笔流水重复导出,银行导出重复行不重复计入
R001,-10000.00,2024-06-30,被告向原告转账还款,被告第一次还款
R002,-5000.00,2024-09-30,被告向原告转账还款,被告第二次还款
,0.00,2024-12-20,现金还款待核对,仅有被告单方备注无银行记录
"""
(OUT / "fullcase-bank-statement.csv").write_text(csv_text, encoding="utf-8-sig")

# E08 对账说明 TXT
recon = """对账说明（教学演示合成件）

一、借款交付
合同约定借款本金 100,000.00 元，分三笔转入被告账户：
1. 2024-01-05  50,000.00 元（流水号 T001）
2. 2024-02-10  30,000.00 元（流水号 T002）
3. 2024-03-15  20,000.00 元（流水号 T003）
以上合计 100,000.00 元。

二、银行流水中的异常
1. T001 在导出文件中出现两次，属于银行系统重复导出，不应重复计入交付金额。
2. 最后一行没有流水号且金额为 0.00 元，备注为“现金还款待核对”，
   只是被告单方登记，不能证明现金实际交付。

三、已归还金额
2024-06-30 被告转账 10,000.00 元；2024-09-30 被告转账 5,000.00 元。
银行流水可确认的还款合计 15,000.00 元，尚欠本金 85,000.00 元。

四、争点
1. 2024-03-15 的 20,000.00 元是借款交付还是货款抵扣？
2. 被告主张的 2024-12-20 现金还款 10,000.00 元是否真实？
3. 借期内利息及逾期利息应如何计算？
"""
(OUT / "fullcase-reconciliation.txt").write_text(recon, encoding="utf-8")
print("generated:", sorted(p.name for p in OUT.glob("fullcase-*")))