"""角色智能体自由编写 Python 的受控执行器。

代码在独立子进程中运行，工作目录为一次性临时目录；上下文 JSON 写入工作目录的
input.json，同时通过 stdin 传入。允许使用当前虚拟环境的依赖、标准库、文件读写；
默认禁止联网，只有案件显式开启时才允许访问网络。服务端密钥类环境变量不会暴露
给子进程。执行有超时、内存、输出与进程树清理限制，结果连同源码回流到模型上下文
和前端工作轨迹。
"""
import ctypes
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MAX_CODE_CHARS = 20_000
MAX_OUTPUT_CHARS = 12_000
MAX_FILES = 12
MAX_MEMORY_MB = 512
MAX_PROCESSES = 32
TEXT_SUFFIXES = {".txt", ".json", ".csv", ".md", ".svg", ".xml", ".html", ".log", ".py"}
INTERNAL_FILES = {
    "main.py", "input.json", "sitecustomize.py", ".court-network.log",
    ".court-stdout", ".court-stderr",
}
NETWORK_LOG = ".court-network.log"

NETWORK_GUARD = """import os
import socket

_log = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".court-network.log")


def _deny(*args, **kwargs):
    try:
        with open(_log, "a", encoding="utf-8") as handle:
            handle.write("1\\n")
    except OSError:
        pass
    raise PermissionError("角色代码联网已被当前案件策略禁止。")


socket.socket.connect = _deny
socket.socket.connect_ex = _deny
socket.create_connection = _deny
socket.getaddrinfo = _deny
socket.gethostbyname = _deny
socket.gethostbyname_ex = _deny
"""


def _env(workdir: Path, input_path: Path, allow_network: bool):
    keep = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in keep if os.environ.get(key)}
    env.update({
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PYTHONPATH": str(workdir),
        "HOME": str(workdir),
        "USERPROFILE": str(workdir),
        "TEMP": str(workdir),
        "TMP": str(workdir),
        "COURT_INPUT_FILE": str(input_path),
        "COURT_WORKDIR": str(workdir),
        "COURT_CODE_NETWORK": "allowed" if allow_network else "blocked",
    })
    return env


def _clip(text, limit):
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…（已截断，共 {len(text)} 字符）"


def _read_output(path: Path):
    """只读取上限附近的内容，避免子进程用超长输出撑爆内存。"""
    max_bytes = MAX_OUTPUT_CHARS * 4 + 64
    try:
        with path.open("rb") as handle:
            data = handle.read(max_bytes + 1)
    except OSError:
        return ""
    text = data[:max_bytes].decode("utf-8", errors="replace")
    if len(data) > max_bytes:
        text += "\n…（输出过长，已截断）"
    return _clip(text, MAX_OUTPUT_CHARS)


def _collect_files(workdir: Path):
    files = []
    svg = ""
    for path in sorted(workdir.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(workdir).as_posix()
        if relative in INTERNAL_FILES or "__pycache__" in path.parts:
            continue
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


def _network_attempts(workdir: Path):
    try:
        with (workdir / NETWORK_LOG).open("r", encoding="utf-8") as handle:
            return sum(1 for line in handle if line.strip())
    except OSError:
        return 0


def _windows_job(proc):
    """把子进程加入带内存/进程数上限的 Job Object，超时或结束时整棵进程树一并终止。"""
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimits),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            return None
        info = ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = 0x2000 | 0x8 | 0x100 | 0x200
        info.BasicLimitInformation.ActiveProcessLimit = MAX_PROCESSES
        memory = MAX_MEMORY_MB * 1024 * 1024
        info.ProcessMemoryLimit = memory
        info.JobMemoryLimit = memory
        if not kernel32.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            kernel32.CloseHandle(handle)
            return None
        if not kernel32.AssignProcessToJobObject(handle, int(proc._handle)):
            kernel32.CloseHandle(handle)
            return None
        return {"handle": handle, "kernel32": kernel32}
    except Exception:
        return None


def _terminate_job(job):
    if not job:
        return
    try:
        job["kernel32"].TerminateJobObject(job["handle"], 1)
    except Exception:
        pass


def _close_job(job):
    if not job:
        return
    try:
        job["kernel32"].CloseHandle(job["handle"])
    except Exception:
        pass


def _kill_tree(proc, job):
    if os.name == "nt":
        if job:
            _terminate_job(job)
        else:
            try:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                               capture_output=True, timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _posix_limits(timeout):
    def apply():
        os.setsid()
        import resource
        cpu = max(1, int(timeout) + 1)
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        memory = MAX_MEMORY_MB * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        file_size = 20 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_FSIZE, (file_size, file_size))
    return apply


def run_python(code, context=None, timeout=20, *, allow_network=False, cancel_event=None):
    """运行一段任意 Python 源码并返回可追溯结果。

    参数 context 会写到工作目录 input.json 并作为 stdin 输入；默认禁止联网。
    返回字段：status（ok/error/timeout/cancelled）、exit_code、stdout、stderr、
    duration_ms、files、svg、network、network_attempts。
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
        if not allow_network:
            (workdir / "sitecustomize.py").write_text(NETWORK_GUARD, encoding="utf-8")
        stdout_path = workdir / ".court-stdout"
        stderr_path = workdir / ".court-stderr"
        job = None
        popen_kwargs = {}
        if os.name != "nt":
            popen_kwargs["preexec_fn"] = _posix_limits(timeout)
        try:
            with input_path.open("rb") as stdin_file, stdout_path.open("wb") as out_file, \
                    stderr_path.open("wb") as err_file:
                proc = subprocess.Popen(
                    [sys.executable, str(workdir / "main.py")],
                    cwd=workdir,
                    stdin=stdin_file,
                    stdout=out_file,
                    stderr=err_file,
                    env=_env(workdir, input_path, allow_network),
                    **popen_kwargs,
                )
                job = _windows_job(proc)
                timed_out = cancelled = False
                try:
                    while proc.poll() is None:
                        if cancel_event is not None and cancel_event.is_set():
                            cancelled = True
                            _kill_tree(proc, job)
                            break
                        if time.monotonic() - started > timeout:
                            timed_out = True
                            _kill_tree(proc, job)
                            break
                        time.sleep(0.05)
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        _kill_tree(proc, job)
                        proc.wait(timeout=3)
                finally:
                    if os.name == "nt":
                        # KILL_ON_JOB_CLOSE：主进程结束后清理仍存活的子进程。
                        _close_job(job)
                    else:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except (OSError, ProcessLookupError):
                            pass
        except OSError as exc:
            return {
                "status": "error",
                "exit_code": None,
                "stdout": "",
                "stderr": str(exc),
                "duration_ms": int((time.monotonic() - started) * 1000),
                "files": [],
                "svg": "",
                "network": "allowed" if allow_network else "blocked",
                "network_attempts": 0,
                "error": "无法启动 Python 解释器。",
            }
        stdout = _read_output(stdout_path)
        stderr = _read_output(stderr_path)
        duration_ms = int((time.monotonic() - started) * 1000)
        attempts = _network_attempts(workdir)
        if cancelled:
            return {
                "status": "cancelled",
                "exit_code": None,
                "stdout": stdout,
                "stderr": stderr,
                "duration_ms": duration_ms,
                "files": [],
                "svg": "",
                "network": "allowed" if allow_network else "blocked",
                "network_attempts": attempts,
                "error": "代码执行已按要求取消。",
            }
        if timed_out:
            return {
                "status": "timeout",
                "exit_code": None,
                "stdout": stdout,
                "stderr": stderr,
                "duration_ms": duration_ms,
                "files": [],
                "svg": "",
                "network": "allowed" if allow_network else "blocked",
                "network_attempts": attempts,
                "error": f"代码运行超过 {timeout} 秒已终止，并已清理子进程。",
            }
        files, svg = _collect_files(workdir)
        if not svg:
            svg = _stdout_svg(stdout)
        result = {
            "status": "ok" if proc.returncode == 0 else "error",
            "exit_code": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
            "duration_ms": duration_ms,
            "files": files,
            "svg": svg,
            "network": "allowed" if allow_network else "blocked",
            "network_attempts": attempts,
        }
        if proc.returncode != 0 and not stderr:
            result["error"] = f"代码以退出码 {proc.returncode} 结束。"
        return result