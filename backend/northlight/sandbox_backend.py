"""DS4 的 OpenSandbox 沙箱后端（Phase 1：单例，无 per-user 隔离）。

参考 DEEPAGENT ``src/sandbox/backend.py``（opensandbox 0.1.9 同版本），
DS4 从简：单例连接 + ``execute`` / ``upload_files`` / ``download_bytes`` / ``list_files``
四原语，外加 ``run_script_in_sandbox`` 高层封装（上传工作区 → 执行 → 回传新文件），
镜像现有 Docker 路径 ``scripts/run-sandbox.sh`` 的语义。

Phase 2 再升级为 ``get_backend(user_id)`` 多用户沙箱（参考 DEEPAGENT ``manager.py``）。
"""

from __future__ import annotations

import logging
import shlex
import time
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from opensandbox import SandboxSync
from opensandbox.config import ConnectionConfigSync
from opensandbox.models import WriteEntry
from opensandbox.models.execd import RunCommandOpts

from northlight.settings import Settings, get_settings

logger = logging.getLogger(__name__)

# 传输层连接/网络抖动类异常的特征词（命中→判定"命令很可能未真正执行"，可安全重试）。
# 注意：不含 "timeout"——命令超时说明已在沙箱内跑过，重试会重复非幂等副作用。
_RETRYABLE_HINTS = (
    "connection",
    "connect",
    "refused",
    "reset",
    "broken pipe",
    "temporarily unavailable",
    "unreachable",
    "econn",
    "502",
    "503",
    "504",
)

# 非交互式 shell 不会 source /etc/profile，需注入 PATH 保证 python/pip 可用（与 DEEPAGENT 一致）。
SANDBOX_PATH = (
    "/opt/skills-venv/bin:"
    "/opt/python/versions/cpython-3.11.14-linux-x86_64-gnu/bin:"
    "/opt/go/1.25.5/bin:"
    "/opt/node/v22.2.0/bin:"
    "/usr/lib/jvm/java-21-openjdk-amd64/bin:"
    "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
)

WORKSPACE_DIR = "/workspace"


def _classify_error(error_msg: str) -> str:
    """把执行异常粗分类为 TIMEOUT / CONNECTION / UNKNOWN。"""
    low = error_msg.lower()
    if "timeout" in low or "timed out" in low:
        return "TIMEOUT"
    if any(hint in low for hint in _RETRYABLE_HINTS):
        return "CONNECTION"
    return "UNKNOWN"


@dataclass
class SandboxRunResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False


class OpenSandboxBackend:
    """OpenSandbox 沙箱后端封装（同步）。"""

    def __init__(self, sandbox: SandboxSync, *, settings: Settings) -> None:
        self._sandbox = sandbox
        self._settings = settings

    @property
    def id(self) -> str:
        return self._sandbox.id

    def execute(
        self,
        command: str,
        *,
        timeout: int | None = None,
        cwd: str = WORKSPACE_DIR,
    ) -> tuple[int, str, str]:
        """执行命令，返回 ``(exit_code, stdout, stderr)``。

        仅对 CONNECTION 类异常退避重试；TIMEOUT 返回 exit_code 124，不重试。
        """
        effective = timeout if timeout is not None else self._settings.training_timeout_seconds
        wrapped = f'export PATH="{SANDBOX_PATH}:$PATH" && {command}'
        opts = RunCommandOpts(working_directory=cwd, timeout=timedelta(seconds=effective))
        last_code = "UNKNOWN"
        last_err = ""
        for attempt in range(self._settings.sandbox_execute_retries + 1):
            try:
                result = self._sandbox.commands.run(wrapped, opts=opts)
                stdout = "\n".join(log.text for log in result.logs.stdout) if result.logs.stdout else ""
                stderr = "\n".join(log.text for log in result.logs.stderr) if result.logs.stderr else ""
                return result.exit_code or 0, stdout, stderr
            except Exception as exc:  # noqa: BLE001 —— 需分类决定是否重试
                last_err = str(exc)
                last_code = _classify_error(last_err)
                if last_code == "CONNECTION" and attempt < self._settings.sandbox_execute_retries:
                    backoff = self._settings.sandbox_retry_backoff * (2**attempt)
                    logger.warning("连接类错误，%.1fs 后重试（第 %d 次）：%s", backoff, attempt + 2, last_err)
                    time.sleep(backoff)
                    continue
                break
        if last_code == "TIMEOUT":
            return 124, "", f"[ERROR_CODE:TIMEOUT] 命令超时：{last_err}"
        if last_code == "CONNECTION":
            return 1, "", f"[ERROR_CODE:CONNECTION] 沙箱连接异常：{last_err}"
        return 1, "", f"[ERROR_CODE:UNKNOWN] 执行命令出错：{last_err}"

    def upload_files(self, files: list[tuple[str, bytes]]) -> None:
        """上传文件到沙箱。``files`` 为 ``(绝对路径, 内容字节)`` 列表。"""
        if not files:
            return
        entries = [WriteEntry(path=path, data=data, mode=0o644) for path, data in files]
        self._sandbox.files.write_files(entries)

    def download_bytes(self, path: str) -> bytes | None:
        """下载单个文件内容；不存在/失败返回 None。"""
        try:
            return self._sandbox.files.read_bytes(path)
        except Exception:  # noqa: BLE001 —— 单文件失败不应阻断整体回传
            return None

    def list_files(self, base: str = WORKSPACE_DIR) -> set[str]:
        """列出沙箱 ``base`` 下的所有文件，返回相对路径集合。"""
        _, stdout, _ = self.execute(f"find {base} -type f 2>/dev/null", timeout=60, cwd=base)
        prefix = base.rstrip("/") + "/"
        result: set[str] = set()
        for line in stdout.splitlines():
            line = line.strip()
            if line.startswith(prefix):
                result.add(line[len(prefix):])
        return result


# 模块级单例（Phase 1 单用户；Phase 2 换 get_backend(user_id)）
_backend: OpenSandboxBackend | None = None


def get_backend() -> OpenSandboxBackend:
    """获取（或惰性创建）OpenSandbox 沙箱后端单例。"""
    global _backend
    if _backend is not None:
        return _backend
    settings = get_settings()
    config = ConnectionConfigSync(
        domain=settings.sandbox_domain,
        api_key=settings.sandbox_api_key,
        use_server_proxy=True,
        request_timeout=timedelta(seconds=60),
    )
    sandbox = SandboxSync.create(
        settings.sandbox_image,
        entrypoint=["/opt/opensandbox/code-interpreter.sh"],
        env={"PYTHON_VERSION": "3.11"},
        resource={"cpu": "2", "memory": "4Gi"},
        timeout=timedelta(hours=2),
        connection_config=config,
    )
    _backend = OpenSandboxBackend(sandbox, settings=settings)
    logger.info("OpenSandbox 沙箱就绪，ID: %s", _backend.id)
    return _backend


def run_script_in_sandbox(root: Path, script_rel: Path, args: list[str]) -> SandboxRunResult:
    """在 OpenSandbox 沙箱中跑一个 Skill 脚本，镜像 ``run-sandbox.sh`` 语义。

    - 上传 ``<root>`` 下所有文件到 ``/workspace``（保持相对路径）；
    - 执行 ``python <script_rel> <args>``（cwd=/workspace，超时 min(training_timeout, 300)）；
    - 把沙箱中新产生的文件回传到 ``<root>``（Phase 1 简化：现有文件不回传）。
    """
    try:
        return _run_script_in_sandbox(root, script_rel, args)
    except Exception as exc:  # noqa: BLE001 —— 归一为失败结果，不让 run_script 抛异常
        logger.exception("OpenSandbox 执行 Skill 脚本失败")
        return SandboxRunResult(exit_code=1, stdout="", stderr=f"[ERROR_CODE:UNKNOWN] {exc}")


def _run_script_in_sandbox(root: Path, script_rel: Path, args: list[str]) -> SandboxRunResult:
    backend = get_backend()
    settings = get_settings()
    before = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}

    # 1. 上传工作区（保持相对路径，映射到 /workspace/<rel>）
    uploads = [
        (f"/workspace/{p.relative_to(root).as_posix()}", p.read_bytes())
        for p in sorted(root.rglob("*"))
        if p.is_file()
    ]
    backend.upload_files(uploads)

    # 2. 执行（脚本相对路径与 args 都经 shell 转义，避免注入）
    command = "python " + shlex.quote(script_rel.as_posix())
    if args:
        command += " " + " ".join(shlex.quote(a) for a in args)
    timeout = min(settings.training_timeout_seconds, 300)
    exit_code, stdout, stderr = backend.execute(command, timeout=timeout, cwd=WORKSPACE_DIR)

    # 3. 回传新文件（不在 before 中的即脚本产物）
    for rel in sorted(backend.list_files(WORKSPACE_DIR) - before):
        data = backend.download_bytes(f"/workspace/{rel}")
        if data is None:
            continue
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

    return SandboxRunResult(
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        timed_out=exit_code == 124 and stderr.startswith("[ERROR_CODE:TIMEOUT]"),
    )