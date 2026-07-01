# iPhone Mirroring 窗口自动截图工具

macOS 上的 iPhone Mirroring（iPhone 镜像）窗口自动截图工具。利用 macOS 原生 API 定时捕获 iPhone 镜像画面，支持智能去重，避免保存重复帧。

## 功能特性

- 🔍 自动定位 iPhone Mirroring 窗口（兼容中英文系统）
- 📸 定时截图并保存为高质量 PNG
- 🧠 基于感知哈希（dHash）的智能去重
- 📁 时间戳命名，自动创建目录
- 📝 完整日志系统（控制台 + 文件轮转）
- 🛡️ 优雅的信号处理和错误恢复

## 系统要求

- macOS Sequoia 15.0 或更高版本
- Apple Silicon 或 T2 芯片 Mac
- Python 3.10+
- iPhone 已配对并启用 iPhone Mirroring

## 安装步骤

### 1. 创建虚拟环境（推荐）

```bash
cd /path/to/GTO
python3 -m venv .venv
source .venv/bin/activate
```

### 2. 安装 Python 依赖

```bash
pip install pyobjc-framework-Quartz pyobjc-framework-Cocoa Pillow imagehash
```

依赖说明：
| 包名 | 用途 |
|------|------|
| `pyobjc-framework-Quartz` | 访问 CoreGraphics/Quartz 窗口 API |
| `pyobjc-framework-Cocoa` | NSBitmapImageRep 图像转换（包含 AppKit） |
| `Pillow` | 图像处理和格式转换 |
| `imagehash` | 感知哈希去重 |

## macOS 权限设置

### 屏幕录制权限（必须）

截图 API 需要「屏幕录制」权限才能工作：

1. 打开「系统设置」→「隐私与安全性」→「屏幕录制」
2. 点击 `+` 号，添加运行脚本的终端应用：
   - Terminal.app
   - iTerm2
   - VS Code（如果从 VS Code 终端运行）
3. **重启终端应用**（权限变更后必须重启才生效）

> ⚠️ 首次运行截图 API 时，系统也会自动弹窗提示授权。

### 验证权限

运行验证脚本确认权限已正确配置：

```bash
python3 scan/verify_capture.py
```

如果输出 `✅ 截图成功`，说明权限配置正确。

## 使用方法

### 快速开始

```bash
# 激活虚拟环境
source .venv/bin/activate

# 运行截图工具（输出到指定目录）
python3 scan/iphone_mirror_capture.py --output ~/Screenshots/iPhone
```

### 命令行参数

| 参数 | 缩写 | 说明 | 默认值 |
|------|------|------|--------|
| `--output` | `-o` | 截图保存目录（**必填**） | - |
| `--interval` | `-i` | 截图间隔（秒） | 1.0 |
| `--hash-threshold` | `-t` | 去重汉明距离阈值 | 0 |
| `--log-level` | `-l` | 日志级别 (DEBUG/INFO/WARNING/ERROR) | INFO |

### 使用示例

```bash
# 每秒截图，保存到 ~/captures
python3 scan/iphone_mirror_capture.py -o ~/captures

# 每 2 秒截图，允许微小变化不去重
python3 scan/iphone_mirror_capture.py -o ./output --interval 2.0 --hash-threshold 3

# 调试模式
python3 scan/iphone_mirror_capture.py -o ./output --log-level DEBUG

# 后台运行
nohup python3 scan/iphone_mirror_capture.py -o ~/captures > /dev/null 2>&1 &
```

### 停止运行

按 `Ctrl+C` 即可优雅退出，工具会输出运行统计信息。

## 文件命名规则

截图文件按以下格式命名：

```
{输出目录}/
├── 2026-07-01_12-30-05.png
├── 2026-07-01_12-30-08.png
├── 2026-07-01_12-30-15.png
└── logs/
    └── capture.log
```

- 格式：`YYYY-MM-DD_HH-MM-SS.png`
- 同一秒内多张截图会添加序号：`2026-07-01_12-30-05_01.png`
- 日志文件位于输出目录的 `logs/` 子目录

## 去重说明

工具使用 **dHash（差异哈希）** 算法比较相邻帧：

| 阈值 | 含义 | 适用场景 |
|------|------|----------|
| 0 | 仅跳过完全相同画面 | 最保守，不会遗漏任何变化 |
| 3-5 | 跳过几乎相同的画面 | 静态画面较多时推荐 |
| 8-10 | 跳过相似画面 | 仅关注大幅变化 |

## 常见问题排查

### Q: 截图全黑/空白

**原因**：屏幕录制权限未正确授予

**解决**：
1. 系统设置 → 隐私与安全性 → 屏幕录制
2. 确认终端应用已勾选
3. **完全退出并重新打开终端应用**
4. 重新运行脚本

### Q: 找不到 iPhone Mirroring 窗口

**检查**：
1. iPhone Mirroring 应用是否已打开
2. iPhone 是否在 Mac 附近且已解锁
3. 运行 `verify_capture.py` 查看详细窗口列表

### Q: 截图返回 DRM 保护的黑色图像

如果确认权限已授予但图片仍为黑色，说明 Apple 对 iPhone Mirroring 窗口启用了内容保护。此时需使用全屏截图+裁剪的降级方案（参见设计文档）。

### Q: 磁盘空间不足

工具会在写入失败时记录错误日志。建议：
- 定期清理旧截图
- 使用较大的去重阈值减少保存量
- 监控输出目录大小

### Q: 连续错误后自动退出

当连续 30 次操作失败后，工具会自动退出。常见原因：
- iPhone Mirroring 应用被关闭
- Mac 与 iPhone 断开连接
- 系统权限被撤销

检查日志文件获取详细错误信息。

## 文件结构

```
scan/
├── README.md                    # 本文档
├── verify_capture.py            # 快速验证脚本
└── iphone_mirror_capture.py     # 完整截图工具
```
