"""远程文件传输插件配置。"""

from src.app.plugin_system.base import BaseConfig, Field, SectionBase, config_section


class ServerFileTransferConfig(BaseConfig):
    name = "config"
    description = "远程服务器与 QQ 群文件传输配置"

    @config_section("plugin")
    class PluginSection(SectionBase):
        enabled: bool = Field(default=True, description="是否启用插件")

    @config_section("adapter")
    class AdapterSection(SectionBase):
        signature: str = Field(
            default="onebot_adapter:adapter:onebot_adapter",
            description="OneBot 适配器组件签名",
        )

    @config_section("storage")
    class StorageSection(SectionBase):
        temp_dir: str = Field(default="data/server_file_transfer", description="临时文件目录")
        max_file_size_mb: float = Field(default=100.0, description="QQ 侧单文件大小上限（MB）")

    @config_section("http_transfer")
    class HttpTransferSection(SectionBase):
        bind_host: str = Field(default="0.0.0.0", description="临时文件 HTTP 服务监听地址")
        port: int = Field(default=8765, ge=1, le=65535, description="临时文件 HTTP 服务监听端口")
        public_base_url: str = Field(
            default="",
            description="NapCat 可访问的 HTTP(S) 地址前缀，例如 http://192.168.1.10:8765；留空时小文件使用 Base64",
        )
        base64_fallback_max_mb: float = Field(
            default=4.0,
            ge=0.0,
            le=64.0,
            description="未配置可访问 HTTP 地址时允许用 Base64 发送的最大文件大小（MB）",
        )

    @config_section("access")
    class AccessSection(SectionBase):
        group_ids: list[str] = Field(
            default_factory=list,
            description="允许传输的 QQ 群号，为空表示不限制",
        )

    plugin: PluginSection = Field(default_factory=PluginSection)
    adapter: AdapterSection = Field(default_factory=AdapterSection)
    storage: StorageSection = Field(default_factory=StorageSection)
    http_transfer: HttpTransferSection = Field(default_factory=HttpTransferSection)
    access: AccessSection = Field(default_factory=AccessSection)
