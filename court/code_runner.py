"""角色智能体自由编写 Python 的受控执行器。

代码在独立子进程中运行，工作目录为一次性临时目录；上下文 JSON 写入工作目录的
input.json，同时通过 stdin 传入。允许使用当前虚拟环境的依赖、标准库、文件读写
和网络，但不把服务端密钥类环境变量暴露给子进程。执行有超时与输出上限，结果
连同源码回流到模型上下文和前端工作轨迹。
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MAX_CODE_CHARS = 20_000
MAX_OUTPUT_CHARS = 12_000
MAX_FILES = 12
TEXT_SUFFIXES = {".txt", ".json", ".csv", ".md", ".svg", ".xml", ".html", ".log", ".py"}


def _env(workdir: Path, input_path: Path):
    keep = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in keep if os.environ.get(key)}
    env.update({
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "HOME": str(workdir),
        "USERPROFILE": str(workdir),
        "TEMP": str(workdir),
        "TMP": str(workdir),
        "COURT_INPUT_FILE": str(input_path),
        "COURT_WORKDIR": str(workdir),
    })
    return env


def _clip(text, limit):
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…（已截断，共 {len(text)} 字符）"


def _collect_files(workdir: Path):
    files = []
    svg = ""
    for path in sorted(workdir.rglob("*")):
        if not path.is_file() or path.name in {"main.py", "input.json"}:
            continue
        if "__pycache__" in path.parts:
            continue
        relative = path.relative_to(workdir).as_posix()
        size = path.stat().st_size
        item = {"name": relative, "size": size}
        suffix = path.suffix.lower()
        if suffix in TEXT_SUFFIXES and size <= 120_000 and len(files) < MAX_FILES:
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                content = ""
            if content:
                item["text"] = _clip(content, 6000)
                if suffix == ".svg" and "<svg" in content and not svg:
                    svg = content[:200_000]
        files.append(item)
        if len(files) >= MAX_FILES:
            break
    return files, svg


def _stdout_svg(stdout):
    start = stdout.find("<svg")
    if start == -1:
        return ""
    end = stdout.find("</svg>", start)
    if end == -1:
        return ""
    return stdout[start:end + 6][:200_000]


def run_python(code, context=None, timeout=20):
    """运行一段任意 Python 源码并返回可追溯结果。

    参数 context 会写到工作目录 input.json 并作为 stdin 输入；返回字段：
    status（ok/error/timeout）、exit_code、stdout、stderr、duration_ms、files、svg。
    """
    if not isinstance(code, str) or not code.strip():
        raise ValueError("Python 代码不能为空。")
    if len(code) > MAX_CODE_CHARS:
        raise ValueError(f"Python 代码超过 {MAX_CODE_CHARS} 字符上限。")
    timeout = max(1, min(60, int(timeout or 20)))
    payload = json.dumps(context or {}, ensure_ascii=False, indent=2)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="court-code-") as tmp:
        workdir = Path(tmp)
        input_path = workdir / "input.json"
        input_path.write_text(payload, encoding="utf-8")
        (workdir / "main.py").write_text(code, encoding="utf-8")
        try:
            run = subprocess.run(
                [sys.executable, str(workdir / "main.py")],
                cwd=workdir,
                input=payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=_env(workdir, input_path),
            )
        except subprocess.TimeoutExpired as exc:
            return {
                "status": "timeout",
                "exit_code": None,
                "stdout": _clip(exc.stdout or "", MAX_OUTPUT_CHARS) if isinstance(exc.stdout, str) else "",
                "stderr": _clip(exc.stderr or "", MAX_OUTPUT_CHARS) if isinstance(exc.stderr, str) else "",
                "duration_ms": int((time.monotonic() - started) * 1000),
                "files": [],
                "svg": "",
                "error": f"代码运行超过 {timeout} 秒已终止。",
            }
        except OSError as exc:
            return {
                "status": "error",
                "exit_code": None,
                "stdout": "",
                "stderr": str(exc),
                "duration_ms": int((time.monotonic() - started) * 1000),
                "files": [],
                "svg": "",
                "error": "无法启动 Python 解释器。",
            }
        stdout = _clip(run.stdout, MAX_OUTPUT_CHARS)
        stderr = _clip(run.stderr, MAX_OUTPUT_CHARS)
        files, svg = _collect_files(workdir)
        if not svg:
            svg = _stdout_svg(run.stdout)
        return {
            "status": "ok" if run.returncode == 0 else "error",
            "exit_code": run.returncode,
            "stdout": stdout,
            "stderr": stderr,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "files": files,
            "svg": svg,
        }