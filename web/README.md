# GTO Desk 牌局分析台

在已完成安装的 Mac 上，双击同目录的「启动工作台.command」即可在 Chrome 打开工作台。默认地址为 `http://127.0.0.1:8765/`。

1. 点「选择牌桌」，共享 WPK 所在的浏览器标签页，或选择 iPhone 镜像窗口。Chrome 的共享选择器会让你确认具体来源。
2. 轮到你时按 Option + Shift + A，或点「分析当前牌局」。工作台先展示本机识别的手牌和公共牌，翻牌后也会按规则算出当前牌型。ChatGPT 根据这些文字给出行动建议。点「查看识别出的牌局文字」可核对依据，结果下方会显示本机识别、模型响应和总耗时。
3. 在 Chrome 点「悬浮」可以让建议窗口留在牌桌上方。点「移除」会停止当前画面共享并释放快捷键。

测试旧牌局可以直接导入、拖入或粘贴截图。共享功能让浏览器预览你选择的标签页或窗口，手动分析时才提取其中一帧。浏览器通过回环地址把这帧交给 Mac 的 OCR。在没有可用全局快捷键的环境里，页面仍可接收页内快捷键。

现有模板按 318 × 701 的 WPK 竖屏镜像布局校准。识别前会归一化尺寸，也支持同布局的居中竖屏画面。采用不同布局的原生横版网页需要相应的模板和区域校准。画面不完整、遮挡或行动按钮不明确时，页面显示识别问题并跳过模型调用。

## 运行环境

使用 Python 3.10 或更新版本、完整的本地 WPK `scan/ocr` 引擎及其 `templates/`，以及已通过 ChatGPT 登录的 Codex CLI。在新克隆的仓库根目录执行以下命令安装依赖。

    python3 -m venv .venv
    .venv/bin/python -m pip install 'Pillow>=10.1' numpy opencv-python-headless 'pyobjc-framework-Vision; sys_platform == "darwin"'

如果识别器就在本项目的 `scan/ocr`，服务会自动加载。它也可以使用另一份本地检出中的引擎，在仓库根目录建立指向该目录的本地链接即可。把下例中的路径替换为实际位置。

    ln -s "/path/to/existing/GTO/scan/ocr" web/.local-ocr

也可在启动前设置环境变量 `GTO_OCR_DIR`。工作台复用原有的 OpenCV 牌点、花色、数字和按钮模板，并用 macOS Vision 在设备上复核牌点及读取小号金额。每次识别只使用所选帧。

在终端执行 `codex login status` 可查看登录状态。首次使用时运行 `codex login` 并选择 ChatGPT 登录。macOS 全局快捷键使用系统 Carbon 接口，有命令行编译工具时会自动启用。

服务只监听回环地址。图像在本机内存中处理，模型收到精简的牌局文字和你主动填写的补充信息。两次请求之间，服务按本次分析编号短暂保存识别文字。页面内保留最近 12 条记录，刷新即清空。每次模型请求使用独立的临时 Codex 会话。

从仓库根目录运行以下命令也可启动服务。

    .venv/bin/python web/server.py --open

可用环境变量 GTO_MODEL 指定当前账号支持的文本模型。设为 default 时使用 Codex 的默认模型。GTO_CODEX_BIN 可以指定 Codex CLI 可执行文件的路径。
