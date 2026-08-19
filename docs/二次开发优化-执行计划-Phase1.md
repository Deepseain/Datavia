# DS4-AI数据分析系统 · 执行计划（Phase 1 沙箱切换 OpenSandbox）

> 状态：Phase 1 已实施完成（2026-08-19 验证通过） ｜ 日期：2026-08-19 ｜ 依据：`docs/二次开发优化方案.md`（v2 决策已拍板）

---

## ✅ 实施结果（2026-08-19）

- 依赖：`opensandbox==0.1.9` 已装进 `.venv`，`pyproject.toml` 已加声明；
- 配置：`settings.py` 加 6 项沙箱配置；`.env` 写入 `opensandbox` 后端 + 远程 <SERVER_IP>:8080 + key `***`；
- 新增：`backend/northlight/sandbox_backend.py`（单例 + execute/upload/files/download + 错误分类重试 + `run_script_in_sandbox`）；
- 分流：`skill_service.py run_script` 按 `sandbox_backend` 走 opensandbox / docker 两路，docker 路径原样保留；
- 测试：`test_skill_sandbox_integration.py` 适配 guard（docker 硬化断言测试仅 docker 下跑）；
- 验证：远程沙箱 1.6s 冷启动、`echo` 通；集成测试 `test_custom_analysis_skill_produces_project_output` PASSED；全量 59 passed / 1 skipped / 1 failed（1 failed 为既有 Windows POSIX 权限测试 bug，与本阶段无关）。

**回退**：`.env` 把 `NORTHLIGHT_SANDBOX_BACKEND` 改回 `docker` 即一键回退。

---

## 0. 侦察结论（2026-08-19 实测）

### 0.1 服务器现状（<SERVER_IP>）— Phase 1 **无需新增部署**

| 项 | 实测状态 |
|---|---|
| opensandbox-server | ✅ 已运行，监听 `:8080`（宿主机进程，systemd 单元名 `opensandbox`，conda env `sandbox`，Python 3.11，版本 0.1.14） |
| code-interpreter 镜像 | ✅ 已 pull（`sandbox-registry.cn-zhangjiakou.cr.aliyuncs.com/opensandbox/code-interpreter:v1.0.2`，9.43GB；`execd:v1.0.16`） |
| API key | `***`（6 位演示 key，DEEPAGENT backend 容器 env 同值） |
| 8080 端口可达性 | ✅ 本地直连返回 `HTTP 401`（需 key，证明端口通），**无需 SSH 隧道** |
| 其余服务 | DEEPAGENT（backend/frontend/postgres）、Milvus、redis、mongodb、lamp_mysql 均在跑 |

**结论**：Phase 1 在服务器端**零改动**。所有工作都在本地 DS4 代码 + 配置（DS4 采用「客户端直连远程 opensandbox-server」架构，见方案-2 决策 #3）。

### 0.2 本地现状

| 项 | 实测状态 | 影响 |
|---|---|---|
| DS4 `.venv` Python | 3.12.13（✅ 匹配 `requires-python >=3.12,<3.13`） | 直接用，**跳过 conda** |
| conda | ❌ 损坏（`anaconda-cloud-auth` 报 `pydantic_core` 错误） | 方案-2「conda 建 Python 3.12」不适用 |
| 参考环境 `E:\Anacoda\envs\agentLang` | 含 `opensandbox==0.1.9` + `deepagents==0.6.12` + 全套 langgraph backend | **SDK 版本与写法照它对齐** |
| 本机 opensandbox SDK | 未装（将在 DS4 `.venv` 安装 0.1.9） | — |
| `.gitignore` | 已忽略 `.env` / `.env.*`（保留 `.env.example`） | API key 不泄漏 |

### 0.3 参考实现（已读源码）

- **DEEPAGENT** `src/sandbox/backend.py` + `manager.py`（opensandbox 0.1.9 同版本）：`ConnectionConfigSync` → `SandboxSync.create/connect` → `commands.run` / `files.write_files` / `files.read_file`，含错误分类重试（TIMEOUT/CONNECTION/UNKNOWN）。
- **DS4 分流点**：`skill_service.py:510-611` `run_script`，现状 `subprocess.run(scripts/run-sandbox.sh)` 走本地 Docker。

---

## 1. 关键决策修正（相对方案-2，均向"从简"靠拢）

| # | 方案-2 原案 | 本次修正 | 理由 |
|---|---|---|---|
| D1 | conda 建 Python 3.12 | **直接用现有 `.venv`（3.12.13）** | conda 已损坏；`.venv` 已满足版本要求 |
| D2 | 沙箱直连 `<SERVER_IP>:8080` | 维持，**实测端口通、无需隧道** | curl 返回 401 证明可达 |
| D3 | API key 从 env 取 | `.env` 写 `SANDBOX_API_KEY=***`（演示 key） | 与 DEEPAGENT 现网一致 |
| D4 | 单例封装 | 维持：`get_backend()` 单例（Phase 2 才升级 `get_backend(user_id)`） | 分模块、低风险 |

---

## 2. Phase 1 文件级实施步骤（5 步）

> 原则：每步独立、可回滚；`sandbox_backend` 默认值 `docker`，任何 opensandbox 问题一键切回。

### 步骤 1 — `pyproject.toml` 加依赖

```toml
dependencies = [
  ...
  "opensandbox==0.1.9",   # 新增
]
```

执行：`uv pip install opensandbox==0.1.9`（装进现有 `.venv`）。

### 步骤 2 — `backend/northlight/settings.py` 加沙箱配置

```python
# 沙箱后端（Phase 1）
sandbox_backend: str = "docker"          # docker | opensandbox
sandbox_domain: str = "http://<SERVER_IP>:8080"
sandbox_api_key: str = ""
sandbox_image: str = (
    "sandbox-registry.cn-zhangjiakou.cr.aliyuncs.com/opensandbox/code-interpreter:v1.0.2"
)
sandbox_execute_retries: int = 2
sandbox_retry_backoff: float = 0.5
```

### 步骤 3 — 新增 `backend/northlight/sandbox_backend.py`

参考 DEEPAGENT `backend.py`（同 0.1.9 SDK），DS4 版做**单例 + 三原语**：

- `OpenSandboxBackend`：`execute()/upload_files()/download_file()` + `_classify_error()` 重试；
- `get_backend()`：模块级单例，`ConnectionConfigSync(domain, api_key, use_server_proxy=True)` → `SandboxSync.create(image, entrypoint=["/opt/opensandbox/code-interpreter.sh"], env={"PYTHON_VERSION":"3.11"}, resource={"cpu":"2","memory":"4Gi"}, timeout=2h)`；
- `run_script_in_sandbox(root, script_rel, args)`：镜像 docker 语义——**上传工作区 → 执行 `cd /workspace && python <script_rel> <args>` → 下载回新文件**。

### 步骤 4 — `skill_service.py:541-560` 分流

```python
# 现状：command = [...] + subprocess.run(...)  ← docker 分支
# 改为：
if get_settings().sandbox_backend == "opensandbox":
    from northlight.sandbox_backend import run_script_in_sandbox
    result = run_script_in_sandbox(root, staged_script.relative_to(root), args)
    status = "succeeded" if result.exit_code == 0 else "failed"
    stdout, stderr, return_code = result.stdout[-50_000:], result.stderr[-50_000:], result.exit_code
else:
    # 保留原 subprocess + run-sandbox.sh 路径（Docker 回退）
```

`before_files`/`output_paths`/record 逻辑（535 行、561-611 行）**完全不动**——opensandbox 下载回的新文件会自然被现有 diff 逻辑捕获。

### 步骤 5 — `.env` 写入沙箱配置（已被 gitignore，安全）

```
NORTHLIGHT_SANDBOX_BACKEND=opensandbox
NORTHLIGHT_SANDBOX_DOMAIN=http://<SERVER_IP>:8080
NORTHLIGHT_SANDBOX_API_KEY=***
NORTHLIGHT_SANDBOX_IMAGE=sandbox-registry.cn-zhangjiakou.cr.aliyuncs.com/opensandbox/code-interpreter:v1.0.2
```

---

## 3. 验证（步骤 6）

1. **单元冒烟**：`.venv` 内 `python -c "from northlight.sandbox_backend import get_backend; b=get_backend(); print(b.execute('echo ok'))"` 确认能连上远程沙箱并执行。
2. **集成测试**：`uv run pytest backend/tests/test_skill_sandbox_integration.py -v`
   - 现有两条测试用 `@skipif(shutil.which("docker"))` guard 判 docker，需改为：`sandbox_backend==docker` 时跳过、`opensandbox` 时走新路径（**测试适配是本步唯一额外改动**）。
3. **回退验证**：`.env` 改回 `docker`（或删 key），原 Docker 路径仍通过。

---

## 4. 风险与注意

| 风险 | 缓解 |
|---|---|
| code-interpreter 镜像的 Python 包版本 ≠ DS4 Dockerfile（pandas 3.0.5 / polars 1.43.2 等） | 首个脚本 Skill 实测；若缺 polars/sklearn，评估「镜像内 pip 装」或「保留 docker 对该 skill」 |
| 首次 `SandboxSync.create` 冷启动慢（创建 + health check） | 单例常驻；DEEPAGENT 同架构已接受 |
| 大工作区全量上传/下载耗时 | Phase 2 升级 per-user + 增量同步；Phase 1 单用户小工作区可接受 |
| API key 为演示值 `***` | 上线前（Phase 4）换正式 key / 加鉴权 |

---

## 5. 后续阶段（概览，非本次执行）

- **Phase 2**：User 表 + JWT + 数据隔离（`get_backend(user_id)`、`.runtime/projects/` 按 user 组织）
- **Phase 3**：PostgreSQL 迁移（`database.py` 切 `DB_URL`、`langgraph-checkpoint-postgres` 替换 SqliteSaver）
- **Phase 4**：部署上线 —— **此阶段才需要在服务器新增** docker-compose 栈（postgres + backend + nginx（SSE `proxy_buffering off`）+ `host.docker.internal:8080` 访问沙箱）