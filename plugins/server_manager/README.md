# server_manager

Neo-MoFox 插件，以 **Service** 形式对外提供多服务器远程管理能力。

## 定位

`server_manager` 不注册 Tool、Action 或其他 LLM 直接可见的组件，仅通过 `get_components()` 返回 `[ServerManagerService]`。

其他插件通过以下方式获取 Service 并调用：

```python
from src.app.plugin_system.api import service_api

service = service_api.get_service("server_manager:service:server_manager")
if service is not None:
    result = await service.list_files(server_id="srv-a", path="/home")
```

## 配置

配置文件路径：`config/plugins/server_manager/config.toml`

```toml
[plugin]
enabled = true

[client]
request_timeout = 30   # HTTP 请求超时（秒）
max_download_size = 104857600  # 远端文件转发到当前聊天时的最大字节数

[[servers]]
id = "srv-a"
name = "生产服务器 A"
description = "线上生产环境，运行正式业务服务"
base_url = "http://192.168.1.100:8421"
token = "secret-token-a"

[[servers]]
id = "srv-b"
name = "开发服务器 B"
description = "开发与联调环境，可用于测试变更"
base_url = "http://10.0.0.50:8421"
token = "secret-token-b"
```

### 使用 Docker Compose 后端

如果 `remote_agent_server` 由仓库根目录的 Compose 启动，Neo-MoFox 运行在宿主机时，将 `base_url` 设为 `http://127.0.0.1:8421`，`token` 填 Compose `.env` 中的 `RAS_AUTH_TOKEN`。如果 `.env` 修改了 `REMOTE_AGENT_PORT`，这里也要使用对应端口：

```toml
[[servers]]
id = "debian-agent"
name = "Debian 远程环境"
description = "Debian 容器，预装 GitHub CLI、Git、Python 和 npm"
base_url = "http://127.0.0.1:8421"
token = "与 .env 中 RAS_AUTH_TOKEN 相同"
```

如果 Neo-MoFox 也运行在 Docker 中，将其容器接入 `remote-agent_default` 网络，并使用 `base_url = "http://remote-agent-server:8421"`。`GH_TOKEN_FILE` 配置的 GitHub Token 供容器内的 `gh` 和 Git 使用，不能代替这里的 API Token。

## Service 方法

### 服务器管理

| 方法 | 说明 |
|------|------|
| `list_servers() -> list[ServerInfo]` | 列出所有已配置的服务器（包含用途描述，不含 token） |
| `get_server(server_id) -> ServerInfo \| None` | 获取指定服务器信息（包含用途描述，不含 token） |

每台服务器可在配置中填写 `description`，说明其用途、环境、已安装工具或与其他服务器的区别。Service 会在 `list_servers()` 和 `get_server()` 的 `ServerInfo` 中返回该字段，下游工具可据此帮助模型辨认服务器；不填写时默认为空字符串。

### 文件操作

| 方法 | 说明 |
|------|------|
| `list_files(server_id, path) -> FileListResult` | 列出目录内容 |
| `read_file(server_id, path, encoding) -> FileReadResult` | 读取文件 |
| `write_file(server_id, path, content, encoding) -> FileWriteResult` | 写入文件 |
| `edit_file(server_id, path, edits, encoding) -> FileEditResult` | diff 编辑文件 |
| `delete_file(server_id, path, recursive) -> FileDeleteResult` | 删除文件/目录 |
| `download_file(server_id, path, destination) -> FileTransferResult` | 用已配置的 Bearer 凭证下载二进制文件到 MoFox 本机临时路径并返回路径/字节数；默认上限 100 MiB |

### 终端操作

| 方法 | 说明 |
|------|------|
| `create_terminal(server_id, shell, cwd, env, remark) -> TerminalInfo` | 创建终端 |
| `list_terminals(server_id) -> list[TerminalInfo]` | 列出所有终端 |
| `exec_command(server_id, terminal_id, command, timeout, use_sudo) -> CommandResult` | 执行命令（use_sudo=true 时以 sudo 执行，需后端配置 sudo） |
| `get_terminal(server_id, terminal_id) -> TerminalInfo` | 获取终端信息 |
| `close_terminal(server_id, terminal_id) -> bool` | 关闭终端 |

## 错误处理

所有方法在失败时抛出 `ServerManagerError`，包含 `code`、`message`、`server_id` 字段：

```python
from plugins.server_manager.exceptions import ServerManagerError

try:
    result = await service.read_file("srv-a", "/nonexistent")
except ServerManagerError as exc:
    print(f"错误: [{exc.server_id}] {exc.code}: {exc.message}")
```

| code | 含义 |
|------|------|
| 404 | 服务器或资源不存在 |
| 401 | 鉴权失败 |
| 408 | 命令执行超时 |
| 413 | 请求体过大 |
| 429 | 终端数量超限 |
| 500 | 服务器内部错误 |
| 503 | 无法连接到服务器 |
| 504 | 请求超时 |

## 目录结构

```
plugins/server_manager/
├── __init__.py
├── manifest.json
├── plugin.py        # 插件入口
├── config.py        # 配置类
├── service.py       # ServerManagerService
├── models.py        # Pydantic 数据模型
├── client.py        # HTTP 客户端封装
├── exceptions.py    # 异常定义
├── README.md
└── examples/
    └── use_service.py
```

## 依赖

- `httpx`（异步 HTTP 客户端）
- Neo-MoFox 框架公开插件接口（`src.app.plugin_system`）

## 使用示例

参见 `examples/use_service.py`，展示了完整的文件操作与终端会话管理流程。
