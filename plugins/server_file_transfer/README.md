# server_file_transfer

提供两个 QQ Action：

- `download_server_file_to_group`：从服务器 `transfer.download_paths` 允许的路径下载文件，再发送到指定 QQ 群。工具描述会动态列出当前 `server_manager` 的服务器 ID。
- `upload_group_file_to_server`：通过 OneBot 获取 QQ 群文件 URL，下载到临时目录，再上传到服务器 `transfer.upload_paths` 允许的路径。

## 远端文件发群

远端文件先下载到 MoFox 本机临时目录。若 NapCat 无法访问该文件系统，插件会在发送期间启动仅提供该文件的临时 HTTP 服务，发送结束后关闭；NapCat 拉取地址后，OneBot API 上传接口可直接读取 URL。请将 `public_base_url` 设为 NapCat 可访问的地址，并确保防火墙允许对应端口。未配置 URL 时，4 MiB 以内文件使用 Base64；更大的文件需要配置 HTTP 地址。

服务器端配置示例：

```toml
[transfer]
upload_paths = ["/srv/incoming"]
download_paths = ["/srv/share"]
max_upload_size = 104857600
max_download_size = 104857600
allow_overwrite = false
```

插件配置示例：

```toml
[http_transfer]
bind_host = "0.0.0.0"
port = 8765
public_base_url = "http://192.168.1.10:8765" # 改为 NapCat 能访问的 MoFox 地址
base64_fallback_max_mb = 4
```
