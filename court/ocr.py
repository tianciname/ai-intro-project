"""使用本机 Windows OCR，原附件只经内存管道传递。"""
import base64
import io
import os
from pathlib import Path
import re
import subprocess
from threading import BoundedSemaphore

from PIL import Image, ImageOps

LOCK = BoundedSemaphore(1)
MAX_BYTES = 10 * 1024 * 1024


def available():
    return os.name == "nt" and powershell().is_file()


def powershell():
    return Path(os.getenv("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"


def read_material(data: bytes):
    if not data or len(data) > MAX_BYTES:
        raise ValueError("附件为空或超过 10 MB。")
    if not available():
        raise ValueError("当前平台没有 Windows OCR，请手工输入材料摘录。")
    if not data.startswith(b"%PDF-"):
        try:
            with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP", "BMP")) as img:
                if img.width * img.height > 16_000_000:
                    raise ValueError("图片过大，请裁剪到 1600 万像素以内。")
                img.thumbnail((3200, 3200))
                out = io.BytesIO()
                ImageOps.exif_transpose(img).convert("RGB").save(out, format="PNG")
                data = out.getvalue()
        except (Image.DecompressionBombError, OSError) as exc:
            raise ValueError("无法识别文件，请使用 PNG、JPEG、WebP、BMP 或 PDF。") from exc
    with LOCK:
        result = subprocess.run(
            [str(powershell()), "-NoLogo", "-NonInteractive", "-NoProfile", "-File",
             str(Path(__file__).with_suffix(".ps1"))],
            input=base64.b64encode(data), capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=45, check=True,
        )
    raw = result.stdout.decode("utf-8", "replace").strip()
    text = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", raw)
    if not text:
        raise ValueError("没有识别到文字，请换用清晰截图或手工录入。")
    return {"text": text[:8000], "truncated": len(text) > 8000}
