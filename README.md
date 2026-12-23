# SubtitleMux（字幕补全与封装）

SubtitleMux 是 Windows 10/11 x64 桌面工具：扫描视频目录、从 SubtitleCat 搜索并校验简体中文字幕，再使用 ffmpeg 流复制封装 MKV。下载与封装均在后台线程运行；可设置代理、时间轴平移、归档路径、日志及定时巡检。

扫描时优先匹配与视频同名的字幕；若没有同名字幕，会尝试按番号匹配同一文件夹中的字幕。因此，字幕文件名前后可以带有发布组、画质等额外标记，但必须包含与视频相同的番号。

字幕搜索默认直连网络。若你的代理软件提供本机 HTTP 代理，可在“设置”中启用代理，并填写它显示的 HTTP 监听地址和端口。

## 字幕搜索诊断与扩展

字幕下载日志会记录识别出的番号、实际搜索 URL、搜索页链接数量、匹配的详情页、中文字幕链接以及下载/校验失败原因。失败任务的说明和日志可用于区分网络/代理错误、网页结构变化、无匹配结果和字幕质量校验失败。

站点适配器使用 `SubtitleSource` 接口（`search`、`subtitle_url`）；`fetch_subtitle` 接受有序的 `sources` 参数。可通过实现此接口并加入来源列表来适配其他字幕网站。由于网站搜索参数、页面结构和下载流程各异，仅提供一个搜索网址无法可靠地自动下载；每个新站点需按其实际页面适配和测试。

## Windows 绿色版

本仓库包含可重复构建的 Windows x64 打包脚本。安装 Python 3.11 x64 后，在项目根目录运行：

```powershell
.\tools\build_windows.ps1
```

脚本会准备指定的 Python 依赖、生成图标、从 Gyan.dev 下载 ffmpeg essentials 并使用 PyInstaller 构建。完成后可分发 `dist\SubtitleMux-Windows-x64.zip`；解压后运行 `SubtitleMux.exe`。配置、日志、临时文件在程序目录内生成。首次构建需要互联网连接。

也可以在 GitHub Actions 手动运行 **Build Windows portable package**，下载生成的 `SubtitleMux-Windows-x64` artifact。

## 开发运行

```powershell
python -m pip install -r requirements.txt
python tools\make_icon.py
python main.py
```

运行核心测试：

```powershell
python -m unittest discover -s tests
python -m compileall core ui main.py tools
```

应用依赖限制为 PySide6、PyInstaller、Pillow；业务代码使用 Python 标准库。请在分发 ffmpeg 前遵循所下载构建版本附带的许可证及再分发条款。SubtitleCat 内容与服务受其网站条款约束。

## 已知限制

当前 SubtitleCat 页面结构和反机器人策略可能变化；若网站不可用，单个字幕任务会记为失败，不会移动源文件。真正的 Windows `.exe` 必须在 Windows x64 环境中构建，不能从此 Linux 环境交叉编译。
