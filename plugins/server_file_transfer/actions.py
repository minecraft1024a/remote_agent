"""远程服务器与 QQ 群文件传输动作。"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, urlsplit

import httpx

from src.app.plugin_system.api import adapter_api, service_api
from src.app.plugin_system.api.log_api import get_logger
from src.core.components.base.action import BaseAction

from .config import ServerFileTransferConfig

logger = get_logger("server_file_transfer")
SERVER_MANAGER = "server_manager:service:server_manager"
_HTTP_TRANSFER_LOCK = asyncio.Lock()


def _config(action: BaseAction) -> ServerFileTransferConfig | None:
    return action.plugin.config if isinstance(action.plugin.config, ServerFileTransferConfig) else None


def _safe_name(name: str) -> str:
    safe = Path(name).name.replace("\\", "_").replace("/", "_").strip()
    if not safe or safe in {".", ".."}:
        raise ValueError("文件名无效")
    return safe[:240]


def _allowed_group(config: ServerFileTransferConfig, group_id: str) -> bool:
    return bool(group_id) and (not config.access.group_ids or group_id in config.access.group_ids)


async def _get_group_file_url(config: ServerFileTransferConfig, group_id: int, file_id: str) -> str:
    result = await adapter_api.send_adapter_command(
        adapter_sign=config.adapter.signature,
        command_name="get_group_file_url",
        command_data={"group_id": group_id, "file_id": file_id},
        timeout=30.0,
    )
    if result.get("status") != "ok":
        raise RuntimeError(f"获取 QQ 群文件 URL 失败: {result}")
    url = (result.get("data") or {}).get("url")
    if not url:
        raise RuntimeError("OneBot 返回中没有文件 URL")
    return str(url)


async def _download_url(url: str, target: Path, max_bytes: int) -> int:
    size = 0
    timeout = httpx.Timeout(120.0, connect=15.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            content_length = response.headers.get("content-length")
            if content_length and int(content_length) > max_bytes:
                raise ValueError("QQ 文件超过插件大小限制")
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("wb") as handle:
                async for chunk in response.aiter_bytes(1024 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        raise ValueError("QQ 文件超过插件大小限制")
                    handle.write(chunk)
    return size


async def _start_temporary_file_server(
    config: ServerFileTransferConfig,
    file_path: Path,
    file_name: str,
) -> tuple[asyncio.Server, str, asyncio.Event]:
    """Temporarily expose one local file at a tokenized URL NapCat can fetch."""
    transfer = config.http_transfer
    public_base_url = transfer.public_base_url.strip().rstrip("/")
    parsed = urlsplit(public_base_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "server_file_transfer.http_transfer.public_base_url 必须是 NapCat 可访问的 HTTP(S) 地址前缀，"
            "例如 http://192.168.1.10:8765"
        )

    token = secrets.token_urlsafe(32)
    route = f"/{token}"
    public_url = f"{public_base_url}{route}"
    served = asyncio.Event()
    size = file_path.stat().st_size
    safe_ascii_name = "".join(
        char if 32 <= ord(char) < 127 and char not in {'"', "\\"} else "_"
        for char in file_name
    ) or "download.bin"
    content_disposition = (
        f'attachment; filename="{safe_ascii_name}"; '
        f"filename*=UTF-8''{quote(file_name, safe='')}"
    )

    async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw_headers = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=15)
            request_line = raw_headers.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
            parts = request_line.split(" ", 2)
            if len(parts) != 3:
                status, reason, body = 400, "Bad Request", b"bad request"
            else:
                method, target, _version = parts
                request_path = urlsplit(target).path
                if request_path != route:
                    status, reason, body = 404, "Not Found", b"not found"
                elif method not in {"GET", "HEAD"}:
                    status, reason, body = 405, "Method Not Allowed", b"method not allowed"
                else:
                    headers = (
                        f"HTTP/1.1 200 OK\r\n"
                        f"Content-Type: application/octet-stream\r\n"
                        f"Content-Length: {size}\r\n"
                        f"Content-Disposition: {content_disposition}\r\n"
                        f"Cache-Control: no-store\r\n"
                        f"Connection: close\r\n\r\n"
                    )
                    writer.write(headers.encode("utf-8"))
                    await writer.drain()
                    if method == "GET":
                        with file_path.open("rb") as source:
                            while chunk := await asyncio.to_thread(source.read, 1024 * 1024):
                                writer.write(chunk)
                                await writer.drain()
                        served.set()
                    return

            response_headers = (
                f"HTTP/1.1 {status} {reason}\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            writer.write(response_headers + body)
            await writer.drain()
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError, OSError):
            pass
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    server = await asyncio.start_server(
        handle_client,
        host=transfer.bind_host,
        port=transfer.port,
        limit=16 * 1024,
    )
    return server, public_url, served


async def _file_source_for_napcat(
    config: ServerFileTransferConfig,
    file_path: Path,
    file_name: str,
) -> tuple[str, asyncio.Server | None, asyncio.Event | None]:
    """Use a temporary HTTP URL when configured, with a small-file Base64 fallback."""
    if config.http_transfer.public_base_url.strip():
        server, url, served = await _start_temporary_file_server(config, file_path, file_name)
        return url, server, served

    size = file_path.stat().st_size
    max_base64_size = int(config.http_transfer.base64_fallback_max_mb * 1024 * 1024)
    if size > max_base64_size:
        raise ValueError(
            f"文件大小 {size} 字节超过 Base64 回退上限 {max_base64_size} 字节；"
            "请配置 NapCat 可访问的 http_transfer.public_base_url"
        )
    content = await asyncio.to_thread(file_path.read_bytes)
    return f"base64://{base64.b64encode(content).decode('ascii')}", None, None


class _TransferAction(BaseAction):
    primary_action = False
    associated_platforms = ["qq"]
    associated_types = ["text"]

    async def go_activate(self) -> bool:
        config = _config(self)
        return bool(config and self.chat_stream.platform.lower() == "qq")


class DownloadServerFileToGroupAction(_TransferAction):
    name = "download_server_file_to_group"
    description = (
        "从指定远程服务器的允许下载目录取出文件，并通过 OneBot 发送到指定 QQ 群。"
        "服务器端会校验 download_paths 和下载大小限制；server_id 必须是 server_manager 配置中 id 字段的原值，"
        "不是名称、主机名或地址。必须提供明确的 server_id、远程文件路径和群号。"
    )

    @classmethod
    def to_schema(cls) -> dict[str, Any]:
        """在发文件 Action 的 schema 中动态列出当前可用 server_id。"""
        schema = super().to_schema()
        try:
            service = service_api.get_service(SERVER_MANAGER)
            if service is None:
                raise RuntimeError("server_manager Service 未加载")
            servers = service.list_servers()
        except Exception:
            servers = None

        if servers:
            rows = [
                f"- id={json.dumps(server.id, ensure_ascii=False)} | "
                f"name={json.dumps(server.name, ensure_ascii=False)} | "
                f"description={json.dumps(server.description, ensure_ascii=False)}"
                for server in servers
            ]
            dynamic_catalog = "\n".join(rows)
        else:
            dynamic_catalog = "（当前列表不可用；调用 list_servers 获取实际 id，禁止猜测）"

        schema["function"]["description"] += (
            "\n\nserver_id 必须逐字复制下面某项的 id 值；这些值是 server_manager 的路由标识，"
            "不是服务器名称、主机名或地址：\n"
            f"{dynamic_catalog}"
        )
        return schema

    async def execute(
        self,
        server_id: Annotated[str, "必须逐字复制 server_manager 当前服务器列表中的 id 原值；不能用名称、主机名或地址替代"],
        remote_path: Annotated[str, "远程服务器上的绝对文件路径，必须位于服务器 download_paths 内"],
        group_id: Annotated[str, "接收文件的 QQ 群号"],
        file_name: Annotated[str, "发送到 QQ 时显示的文件名，可为空则使用远程路径文件名"] = "",
    ) -> tuple[bool, str]:
        config = _config(self)
        if not config:
            return False, "server_file_transfer 配置未加载"
        if not _allowed_group(config, str(group_id)):
            return False, "QQ 群不在 server_file_transfer 的允许列表中"
        service = service_api.get_service(SERVER_MANAGER)
        if service is None:
            return False, "server_manager Service 未加载"
        name = _safe_name(file_name or Path(remote_path).name)
        temp_path: Path | None = None
        http_server: asyncio.Server | None = None
        http_lock_acquired = False
        try:
            Path(config.storage.temp_dir).mkdir(parents=True, exist_ok=True)
            fd, raw_path = tempfile.mkstemp(prefix="download-", suffix="-" + name, dir=config.storage.temp_dir)
            os.close(fd)
            temp_path = Path(raw_path).resolve()
            size_bytes = await service.download_file(server_id, remote_path, str(temp_path))
            size_bytes = int(getattr(size_bytes, "size", size_bytes))
            if not temp_path.is_file():
                raise FileNotFoundError(f"下载接口返回后本机临时文件不存在: {temp_path}")
            actual_size = temp_path.stat().st_size
            if actual_size != size_bytes:
                raise RuntimeError(
                    f"下载大小校验失败：接口返回 {size_bytes} 字节，本机文件为 {actual_size} 字节"
                )
            if config.http_transfer.public_base_url.strip():
                await _HTTP_TRANSFER_LOCK.acquire()
                http_lock_acquired = True
            file_source, http_server, served = await _file_source_for_napcat(
                config, temp_path, name
            )
            response = await adapter_api.send_adapter_command(
                adapter_sign=config.adapter.signature,
                command_name="upload_group_file",
                command_data={"group_id": int(group_id), "file": file_source, "name": name},
                timeout=120.0,
            )
            if response.get("status") != "ok":
                return False, f"远程文件已下载但发送 QQ 群失败: {response}"
            if served is not None:
                try:
                    await asyncio.wait_for(served.wait(), timeout=120.0)
                except TimeoutError:
                    return False, "OneBot 返回成功但未访问临时下载 URL，无法确认文件内容已读取。"
            return True, f"已将服务器 {server_id} 上的 {remote_path}（{actual_size} 字节）发送到 QQ 群 {group_id}，文件名：{name}"
        except Exception as exc:
            logger.exception("发送远程文件到 QQ 群失败")
            return False, f"下载并发送失败: {exc}"
        finally:
            if http_server:
                http_server.close()
                with suppress(OSError):
                    await http_server.wait_closed()
            if http_lock_acquired:
                _HTTP_TRANSFER_LOCK.release()
            if temp_path:
                with suppress(OSError):
                    temp_path.unlink(missing_ok=True)


class UploadGroupFileToServerAction(_TransferAction):
    name = "upload_group_file_to_server"
    description = (
        "把指定 QQ 群文件下载到本地临时目录，再上传到指定远程服务器路径。"
        "服务器端会校验 upload_paths、文件大小和是否允许覆盖。"
    )

    async def execute(
        self,
        server_id: Annotated[str, "目标远程服务器 ID，必须来自 server_manager 的服务器列表"],
        remote_path: Annotated[str, "远程服务器上的目标绝对路径，必须位于服务器 upload_paths 内"],
        file_id: Annotated[str, "QQ 群文件 ID"],
        file_name: Annotated[str, "QQ 文件名，用于临时文件名和错误提示"],
        group_id: Annotated[str, "文件所在的 QQ 群号"],
    ) -> tuple[bool, str]:
        config = _config(self)
        if not config:
            return False, "server_file_transfer 配置未加载"
        if not _allowed_group(config, str(group_id)):
            return False, "QQ 群不在 server_file_transfer 的允许列表中"
        service = service_api.get_service(SERVER_MANAGER)
        if service is None:
            return False, "server_manager Service 未加载"
        name = _safe_name(file_name)
        temp_path: Path | None = None
        try:
            max_bytes = int(config.storage.max_file_size_mb * 1024 * 1024)
            Path(config.storage.temp_dir).mkdir(parents=True, exist_ok=True)
            fd, raw_path = tempfile.mkstemp(prefix="upload-", suffix="-" + name, dir=config.storage.temp_dir)
            os.close(fd)
            temp_path = Path(raw_path)
            url = await _get_group_file_url(config, int(group_id), file_id)
            size = await _download_url(url, temp_path, max_bytes)
            result = await service.upload_file(server_id, remote_path, str(temp_path))
            return True, f"已将 QQ 群文件 {name}（{size} 字节）上传到服务器 {server_id}: {result.path}"
        except Exception as exc:
            logger.exception("上传 QQ 群文件到远程服务器失败")
            return False, f"上传失败: {exc}"
        finally:
            if temp_path:
                with suppress(OSError):
                    temp_path.unlink(missing_ok=True)
