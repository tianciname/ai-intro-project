# -*- coding: utf-8 -*-
"""生成「听讼」演示用合成材料（非真实凭证）。

运行：.venv\\Scripts\\python.exe scripts\\generate_demo_assets.py
输出：demo/借条.png、银行转账电子回单.png、微信聊天记录.png、催款函.png、转账记录.csv
"""
from __future__ import annotations

import csv
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "demo"
OUT.mkdir(exist_ok=True)

FONT_DIR = Path("C:/Windows/Fonts")
SANS = FONT_DIR / "msyh.ttc"
SANS_BOLD = FONT_DIR / "msyhbd.ttc"
SERIF = FONT_DIR / "STZHONGS.TTF"
if not SANS.exists():
    SANS = FONT_DIR / "NotoSansSC-VF.ttf"
if not SANS_BOLD.exists():
    SANS_BOLD = SANS
if not SERIF.exists():
    SERIF = SANS_BOLD

INK = (28, 35, 49)
MUTED = (102, 112, 128)
LINE = (214, 210, 200)
PAPER = (252, 251, 247)
NAVY = (27, 45, 73)
BRASS = (146, 112, 65)
RED = (164, 52, 44)


def font(path: Path, size: int):
    return ImageFont.truetype(str(path), size)


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: int):
    lines, buffer = [], ""
    for char in text:
        if char == "\n":
            lines.append(buffer)
            buffer = ""
            continue
        if draw.textlength(buffer + char, font=fnt) > max_width and buffer:
            lines.append(buffer)
            buffer = char
        else:
            buffer += char
    if buffer:
        lines.append(buffer)
    return lines


def paragraph(draw, xy, text, fnt, fill=INK, max_width=900, line_h=None, spacing=0):
    x, y = xy
    line_h = line_h or int(fnt.size * 1.65)
    for raw in text.split("\n\n"):
        for line in wrap(draw, raw, fnt, max_width):
            draw.text((x, y), line, font=fnt, fill=fill)
            y += line_h
        y += spacing
    return y


def watermark(draw, width, height):
    fnt = font(SANS, 24)
    label = "演示合成材料 · 非真实凭证"
    tw = draw.textlength(label, font=fnt)
    draw.text(((width - tw) / 2, height - 50), label, font=fnt, fill=(150, 144, 132))


def paper_background(width, height, color=PAPER):
    img = Image.new("RGB", (width, height), color)
    draw = ImageDraw.Draw(img)
    # 极浅的纸张纹理与边框
    for y in range(0, height, 6):
        draw.line([(0, y), (width, y)], fill=(color[0] - 2, color[1] - 2, color[2] - 2), width=1)
    draw.rectangle([(34, 34), (width - 34, height - 34)], outline=(226, 221, 210), width=2)
    return img, draw


def make_iou():
    W, H = 1240, 1110
    img, draw = paper_background(W, H)
    draw.text((W // 2, 86), "借  条", font=font(SERIF, 68), fill=INK, anchor="mt")
    draw.line([(W // 2 - 100, 176), (W // 2 + 100, 176)], fill=BRASS, width=3)

    body = font(SANS, 34)
    y = 226
    lines = [
        ("借款人：", "陈凯（身份证号：3205**********4816）"),
        ("出借人：", "周明（身份证号：3201**********2719）"),
    ]
    for label, value in lines:
        draw.text((120, y), label, font=font(SANS_BOLD, 34), fill=INK)
        draw.text((232, y), value, font=body, fill=INK)
        y += 64

    text = (
        "今因经营周转需要，借款人陈凯向出借人周明借款人民币"
        "壹拾万元整（¥100,000.00）。上述款项已于2024年3月15日"
        "通过银行转账方式全额交付借款人指定账户。\n\n"
        "借款期限为6个月，自2024年3月15日起至2024年9月15日止。"
        "借款年利率为12%，到期一次性还本付息。借款人应按期足额"
        "偿还借款本金及利息；逾期未还的，出借人有权依法主张权利。\n\n"
        "本借条系双方真实意思表示，一式两份，双方各执一份。"
    )
    y = paragraph(draw, (120, y + 16), text, body, max_width=1000, line_h=60, spacing=18)

    draw.text((570, y + 40), "借款人（签名）：", font=font(SANS, 32), fill=MUTED)
    draw.text((846, y + 20), "陈凯", font=font(SERIF, 54), fill=RED)
    draw.line([(830, y + 88), (1060, y + 88)], fill=LINE, width=2)
    draw.text((620, y + 124), "日期：2024年3月15日", font=font(SANS, 31), fill=INK)
    watermark(draw, W, H)
    img.save(OUT / "借条.png", quality=96)


def make_receipt():
    W, H = 1240, 790
    img = Image.new("RGB", (W, H), (248, 250, 252))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(36, 36), (W - 36, H - 36)], outline=(205, 214, 226), width=2)
    draw.rectangle([(36, 36), (W - 36, 142)], fill=NAVY)
    draw.text((72, 62), "银行电子转账回单（演示合成）", font=font(SANS_BOLD, 44), fill=(255, 255, 255))
    draw.text((72, 116), "交易回单 · 客户留存联", font=font(SANS, 24), fill=(196, 208, 226))

    fields = [
        ("付款人", "周明", "收款人", "陈凯"),
        ("付款账号", "6222 **** **** 3812", "收款账号", "6217 **** **** 9076"),
        ("交易金额", "人民币 100,000.00 元", "币种", "人民币（CNY）"),
        ("交易日期", "2024-03-15 10:26:18", "交易状态", "交易成功"),
        ("附言 / 用途", "借款", "流水号", "20240315092618371205"),
    ]
    y = 188
    row_h = 84
    left, mid, right = 78, 250, 650
    col2 = 840
    for label1, val1, label2, val2 in fields:
        draw.rectangle([(64, y), (W - 64, y + row_h)], outline=(218, 225, 236), width=1)
        draw.rectangle([(64, y), (mid, y + row_h)], fill=(239, 244, 250))
        draw.rectangle([(620, y), (col2, y + row_h)], fill=(239, 244, 250))
        draw.text((left, y + 25), label1, font=font(SANS, 25), fill=MUTED)
        draw.text((mid + 22, y + 24), val1, font=font(SANS_BOLD, 27), fill=INK)
        draw.text((640, y + 25), label2, font=font(SANS, 25), fill=MUTED)
        draw.text((col2 + 22, y + 27 if len(val2) > 18 else y + 24), val2,
                  font=font(SANS_BOLD, 22 if len(val2) > 18 else 27), fill=INK)
        y += row_h

    # 电子回单章（简化图形）
    cx, cy, r = 1000, y + 86, 82
    draw.ellipse([(cx - r, cy - r), (cx + r, cy + r)], outline=(178, 61, 52), width=4)
    draw.ellipse([(cx - r + 12, cy - r + 12), (cx + r - 12, cy + r - 12)], outline=(178, 61, 52), width=2)
    draw.text((cx, cy - 26), "电子回单", font=font(SANS_BOLD, 24), fill=(178, 61, 52), anchor="mt")
    draw.text((cx, cy + 8), "专用章", font=font(SANS_BOLD, 24), fill=(178, 61, 52), anchor="mt")
    draw.text((78, y + 38), "验证码：DEMO-2024-0315-100000", font=font(SANS, 23), fill=MUTED)
    draw.text((78, y + 78), "提示：本回单为教学演示合成材料，不具有真实银行凭证效力。", font=font(SANS, 22), fill=(151, 92, 72))
    watermark(draw, W, H)
    img.save(OUT / "银行转账电子回单.png", quality=96)


def bubble(draw, x, y, width, lines, fill, text_fill, fnt, tail_right=False):
    line_h = 42
    pad_x, pad_y = 24, 18
    height = pad_y * 2 + line_h * len(lines)
    box = [(x, y), (x + width, y + height)]
    draw.rounded_rectangle(box, radius=18, fill=fill)
    ty = y + pad_y
    for line in lines:
        draw.text((x + pad_x, ty), line, font=fnt, fill=text_fill)
        ty += line_h
    return height


def make_chat():
    W, H = 1080, 1600
    img = Image.new("RGB", (W, H), (238, 241, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(0, 0), (W, 132)], fill=(250, 250, 249))
    draw.line([(0, 132), (W, 132)], fill=(215, 220, 226), width=2)
    draw.text((W // 2, 38), "陈凯", font=font(SANS_BOLD, 38), fill=INK, anchor="mt")
    draw.text((W // 2, 88), "聊天记录（演示合成）", font=font(SANS, 23), fill=MUTED, anchor="mt")

    fnt = font(SANS, 30)
    fnt_time = font(SANS, 22)
    y = 162

    def time_label(text):
        nonlocal y
        tw = draw.textlength(text, font=fnt_time)
        draw.rounded_rectangle([(W // 2 - tw / 2 - 18, y), (W // 2 + tw / 2 + 18, y + 36)],
                               radius=8, fill=(214, 219, 226))
        draw.text((W // 2, y + 5), text, font=fnt_time, fill=(104, 112, 124), anchor="mt")
        y += 62

    def left(name, text):
        nonlocal y
        draw.ellipse([(42, y), (106, y + 64)], fill=BRASS)
        draw.text((74, y + 15), name[:1], font=font(SANS_BOLD, 30), fill="white", anchor="mt")
        lines = wrap(draw, text, fnt, 640)
        h = bubble(draw, 126, y, max(170, min(700, int(max(draw.textlength(s, font=fnt) for s in lines)) + 50)),
                   lines, (255, 255, 255), INK, fnt)
        y += h + 34

    def right(name, text, color=(149, 236, 105)):
        nonlocal y
        draw.ellipse([(W - 106, y), (W - 42, y + 64)], fill=NAVY)
        draw.text((W - 74, y + 15), name[:1], font=font(SANS_BOLD, 30), fill="white", anchor="mt")
        lines = wrap(draw, text, fnt, 640)
        width = max(170, min(700, int(max(draw.textlength(s, font=fnt) for s in lines)) + 50))
        bubble(draw, W - 126 - width, y, width, lines, color, INK, fnt)
        y += (18 * 2 + 42 * len(lines)) + 34

    time_label("2024年9月16日 09:12")
    right("周", "陈凯，借条约定9月15日到期，10万元本金什么时候安排？")
    left("陈", "最近货款压着，缓我两个月。利息按借条约定算，本金我尽快安排。")
    time_label("2024年11月2日 15:40")
    left("陈", "我先还你2万元本金，剩8万元年底前一定还清。")
    draw.rounded_rectangle([(126, y), (510, y + 86)], radius=14, outline=(201, 209, 220), width=2, fill=(246, 248, 251))
    draw.text((154, y + 14), "微信转账  ¥20,000.00", font=font(SANS_BOLD, 27), fill=INK)
    draw.text((154, y + 52), "附言：先还本金2万元", font=font(SANS, 22), fill=MUTED)
    y += 116
    right("周", "收到2万元本金，还剩8万元。请按你承诺的时间结清本金和利息。")
    left("陈", "嗯，剩8万元本金我年底前还清。")
    time_label("2024年12月20日 11:05")
    right("周", "我已向你发送《催款函》，请于2024年12月31日前结清剩余本金8万元及按借条约定计算的利息。")
    draw.rounded_rectangle([(660, y), (954, y + 92)], radius=12, fill=(255, 255, 255), outline=(205, 213, 224), width=2)
    draw.rectangle([(680, y + 16), (722, y + 76)], outline=BRASS, width=2)
    draw.text((736, y + 18), "催款函.pdf", font=font(SANS_BOLD, 24), fill=INK)
    draw.text((736, y + 52), "演示合成 · 已送达", font=font(SANS, 20), fill=MUTED)
    y += 124
    left("陈", "收到。我尽快想办法。")
    watermark(draw, W, H)
    img.save(OUT / "微信聊天记录.png", quality=96)


def make_letter():
    W, H = 1120, 1680
    img, draw = paper_background(W, H)
    draw.text((W // 2, 82), "催  款  函", font=font(SERIF, 62), fill=INK, anchor="mt")
    draw.line([(W // 2 - 90, 166), (W // 2 + 90, 166)], fill=BRASS, width=3)

    fnt = font(SANS, 30)
    y = 214
    draw.text((94, y), "致：陈凯先生", font=font(SANS_BOLD, 32), fill=INK)
    y += 70
    y = paragraph(
        draw, (94, y),
        "本人周明与您于2024年3月15日签订《借条》，约定您向本人借款人民币壹拾万元整（¥100,000.00），"
        "借款期限自2024年3月15日至2024年9月15日，年利率12%，到期一次性还本付息。本人已于当日通过银行转账"
        "向您指定账户足额交付上述款项。",
        fnt, max_width=930, line_h=54, spacing=18,
    )
    y += 22
    y = paragraph(
        draw, (94, y),
        "借款到期后，您未按期还本付息。2024年11月2日，您通过微信向本人归还本金人民币20,000.00元，"
        "并确认剩余借款本金为人民币80,000.00元。截至本函发出之日，您仍欠付剩余本金人民币80,000.00元"
        "及相应利息。",
        fnt, max_width=930, line_h=54, spacing=18,
    )
    y += 22
    y = paragraph(
        draw, (94, y),
        "现正式函告：请您于2024年12月31日前，向本人结清剩余借款本金人民币80,000.00元，并支付"
        "按年利率12%计算的利息。如逾期仍未履行，本人将依法向人民法院提起诉讼，并就借款本息、"
        "实现债权的合理费用及诉讼费用一并主张。",
        fnt, max_width=930, line_h=54, spacing=18,
    )
    y += 22
    y = paragraph(
        draw, (94, y),
        "请予重视，及时履行还款义务，以免讼累。",
        fnt, max_width=930, line_h=54,
    )
    y += 70
    draw.text((620, y), "债权人（签名）：周明", font=font(SANS, 32), fill=INK)
    draw.text((620, y + 56), "日期：2024年12月20日", font=font(SANS, 32), fill=INK)
    y += 128
    draw.line([(94, y), (W - 94, y)], fill=LINE, width=2)
    draw.text((94, y + 26), "送达方式：微信发送 + EMS 邮寄（单号：1234 5678 9012）", font=font(SANS, 25), fill=MUTED)
    draw.text((94, y + 70), "备注：本文件为教学演示合成材料，非真实法律文书。", font=font(SANS, 24), fill=(151, 92, 72))
    watermark(draw, W, H)
    # 底部保留安全留白，避免正文与页脚重叠
    draw.text((94, y + 114), "债权人留存联 · 教学演示使用", font=font(SANS, 22), fill=(172, 165, 152))
    img.save(OUT / "催款函.png", quality=96)


def make_csv():
    rows = [
        ["交易日期", "交易对手", "收付方向", "金额（元）", "摘要/附言", "交易渠道", "流水号"],
        ["2024-03-15 10:26:18", "陈凯", "转出", "100000.00", "借款", "网上银行", "20240315092618371205"],
        ["2024-11-02 15:42:07", "陈凯", "转入", "20000.00", "先还本金2万元", "即时通讯转账", "20241102154207310988"],
        ["2024-09-16 09:20:00", "陈凯", "—", "0.00", "到期催告（微信）", "即时通讯", "CHAT-20240916-0912"],
        ["2024-12-20 11:08:00", "陈凯", "—", "0.00", "发送催款函（微信/EMS）", "即时通讯/邮寄", "EMS-123456789012"],
    ]
    with (OUT / "转账记录.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerows(rows)


if __name__ == "__main__":
    make_iou()
    make_receipt()
    make_chat()
    make_letter()
    make_csv()
    print("已生成演示材料：", ", ".join(p.name for p in sorted(OUT.glob("*"))))