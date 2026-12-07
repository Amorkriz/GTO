# GTO Desk 牌局分析台

在已完成安装的 Mac 上，双击同目录的「启动工作台.command」即可在 Chrome 打开工作台。默认地址为 `http://127.0.0.1:8765/`。

1. 点「选择牌桌」，共享 WPK 所在的浏览器标签页，或选择 iPhone 镜像窗口。Chrome 的共享选择器会让你确认具体来源。
2. 轮到你时按 Option + Shift + A，或点「分析当前牌局」。右侧显示行动、金额、理由和识别出的牌面。
3. 在 Chrome 点「悬浮」可以让建议窗口留在牌桌上方。点「移除」会停止当前画面共享并释放快捷键。

页面也支持拖入、导入和粘贴截图。共享画面按实际尺寸采样，发送前保留纵横比，长边上限为 2560 像素。在没有可用全局快捷键的环境里，页面仍可接收页内快捷键。

## 运行环境

使用 Python 3.10 或更新版本，以及已通过 ChatGPT 登录的 Codex CLI。在新克隆的仓库根目录执行以下命令安装图像处理依赖。

    python3 -m venv .venv
    .venv/bin/python -m pip install 'Pillow>=9.1'

在终端执行 `codex login status` 可查看登录状态。首次使用时运行 `codex login` 并选择 ChatGPT 登录。macOS 全局快捷键使用系统 Carbon 接口，有命令行编译工具时会自动启用。

服务只监听回环地址。每次手动分析发送一张截图和填写的补充信息，使用本机 Codex 登录调用模型。服务会在临时目录处理该帧，并在请求结束时清理。页面内保留最近 12 条结果，刷新即清空。每次请求使用独立的临时 Codex 会话。

从仓库根目录运行以下命令也可启动服务。

    .venv/bin/python web/server.py --open

可用环境变量 GTO_MODEL 指定当前账号支持的视觉模型。设为 default 时使用 Codex 的默认模型。GTO_CODEX_BIN 可以指定 Codex CLI 可执行文件的路径。
