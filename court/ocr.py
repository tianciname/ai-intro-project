"""文字识别：Windows 本机使用系统 OCR；Linux 云端使用 Tesseract + pdftoppm 兜底。"""
import base64
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from threading import BoundedSemaphore

from PIL import Image, ImageOps

LOCK = BoundedSemaphore(1)
MAX_BYTES = 10 * 1024 * 1024


def powershell():
    return Path(os.getenv("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"


def windows_ocr_ready():
    return os.name == "nt" and powershell().is_file()


def available():
    return windows_ocr_ready() or bool(shutil.which("tesseract"))


def _clean_text(raw):
    text = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", raw)
    return text.strip()


def _tesseract_image(png_bytes):
    exe = shutil.which("tesseract")
    if not exe:
        raise ValueError("当前环境未配置图片文字识别，请上传 txt/csv 或直接打字描述材料。")
    language = os.getenv("COURT_TESSERACT_LANG", "chi_sim+eng")
    proc = subprocess.run([exe, "stdin", "stdout", "-l", language, "--psm", "6"],
                          input=png_bytes, capture_output=True, timeout=60)
    if proc.returncode != 0:
        raise ValueError("没有识别到文字，请换用清晰截图或手工录入。")
    return proc.stdout.decode("utf-8", "replace")


def _tesseract_pdf(data):
    poppler = shutil.which("pdftoppm")
    if not poppler:
        raise ValueError("当前环境暂不支持 PDF 识别，请上传图片或直接打字描述材料。")
    with tempfile.TemporaryDirectory(prefix="court-ocr-") as folder:
        source = Path(folder) / "input.pdf"
        source.write_bytes(data)
        prefix = Path(folder) / "page"
        subprocess.run([poppler, "-r", "160", "-png", "-f", "1", "-l", "6", str(source), str(prefix)],
                       capture_output=True, timeout=90, check=True)
        chunks = []
        for page in sorted(Path(folder).glob("page-*.png")):
            chunks.append(_tesseract_image(page.read_bytes()))
        return "\n".join(chunk for chunk in chunks if chunk.strip())


def _to_png(data):
    try:
        with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP", "BMP")) as img:
            if img.width * img.height > 16_000_000:
                raise ValueError("图片过大，请裁剪到 1600 万像素以内。")
            img.thumbnail((3200, 3200))
            out = io.BytesIO()
            ImageOps.exif_transpose(img).convert("RGB").save(out, format="PNG")
            return out.getvalue()
    except (Image.DecompressionBombError, OSError) as exc:
        raise ValueError("无法识别文件，请使用 PNG、JPEG、WebP、BMP 或 PDF。") from exc


def _read_tesseract(data):
    if data.startswith(b"%PDF-"):
        raw = _tesseract_pdf(data)
    else:
        raw = _tesseract_image(_to_png(data))
    text = _clean_text(raw)
    if not text:
        raise ValueError("没有识别到文字，请换用清晰截图或手工录入。")
    return {"text": text[:8000], "truncated": len(text) > 8000}


def read_material(data: bytes):
    if not data or len(data) > MAX_BYTES:
        raise ValueError("附件为空或超过 10 MB。")
    if not windows_ocr_ready():
        if shutil.which("tesseract"):
            return _read_tesseract(data)
        raise ValueError("当前平台没有 Windows OCR，请手工输入材料摘录。")
    if not data.startswith(b"%PDF-"):
        data = _to_png(data)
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
