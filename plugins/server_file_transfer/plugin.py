"""远程服务器与 QQ 群文件传输插件入口。"""

from src.app.plugin_system.base import BasePlugin, register_plugin

from .actions import DownloadServerFileToGroupAction, UploadGroupFileToServerAction
from .config import ServerFileTransferConfig


@register_plugin
class ServerFileTransferPlugin(BasePlugin):
    plugin_name = "server_file_transfer"
    configs: list[type] = [ServerFileTransferConfig]
    dependencies = [
        "server_manager:service:server_manager",
        "onebot_adapter:adapter:onebot_adapter",
    ]

    def get_components(self) -> list[type]:
        return [DownloadServerFileToGroupAction, UploadGroupFileToServerAction]
