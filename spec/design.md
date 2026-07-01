# iPhone Mirroring 窗口自动截图工具 — 完整技术方案

## 可行性判断

### 结论：技术上可行，但存在一个关键风险需要先行验证

| 维度 | 判断 | 说明 |
|------|------|------|
| 窗口定位 | ✅ 可行 | 通过 `CGWindowListCopyWindowInfo` 可枚举并定位 iPhone Mirroring 窗口 |
| 截图捕获 | ⚠️ 需验证 | `CGWindowListCreateImage` / `ScreenCaptureKit` 理论上可以截取，但 iPhone Mirroring 可能存在内容保护（DRM），导致返回黑色图像 |
| 去重逻辑 | ✅ 可行 | 感知哈希（dHash/pHash）成熟可靠 |
| 后台运行 | ✅ 可行 | CLI + launchd 或 nohup 后台运行 |
| 权限管理 | ✅ 可行 | 需要手动授予"屏幕录制"权限 |

**关键风险**：iPhone Mirroring 窗口可能使用了类似 FairPlay DRM 的内容保护机制。如果 Apple 将该窗口标记为"受保护内容"，则所有截图 API 都可能返回纯黑/空白图像。**必须在开发前进行原型验证（耗时约 5 分钟）**。

---

## iPhone Mirroring 窗口识别方法

| 属性 | 值 |
|------|-----|
| 应用名称 | iPhone Mirroring（中文系统显示为"iPhone 镜像"） |
| 应用路径 | `/System/Applications/iPhone Mirroring.app` |
| Bundle ID | `com.apple.ScreenContinuity` |
| 进程名 | `iPhone Mirroring` |
| 窗口所有者名（kCGWindowOwnerName） | `iPhone Mirroring` |
| 系统要求 | macOS Sequoia 15+ / Apple Silicon 或 T2 芯片 Mac |

**识别策略**（优先级从高到低）：
1. 通过 `kCGWindowOwnerName` 匹配进程名 `"iPhone Mirroring"`
2. 通过 `NSWorkspace.runningApplications` 查找 Bundle ID `com.apple.ScreenContinuity` 获取 PID，再匹配窗口
3. 备选：匹配包含 "iPhone" 关键字的窗口标题

---

## 技术栈推荐

### 推荐方案：Python + PyObjC/Quartz

| 对比维度 | Python + PyObjC | Swift CLI |
|----------|----------------|-----------|
| 开发速度 | ⭐⭐⭐ 快（1-2 天 MVP） | ⭐⭐ 中等（3-5 天） |
| 运行性能 | ⭐⭐ 可接受（1fps 场景足够） | ⭐⭐⭐ 优秀 |
| 维护成本 | ⭐⭐⭐ 低（单文件脚本） | ⭐⭐ 中等（需编译+签名） |
| API 完整性 | ⭐⭐ 通过桥接完整访问 | ⭐⭐⭐ 原生支持 |
| 部署简单度 | ⭐⭐⭐ 极简（pip install + 运行） | ⭐⭐ 需编译和代码签名 |
| 后续扩展性 | ⭐⭐ 一般 | ⭐⭐⭐ 优秀 |

**选择 Python 的原因**：
1. 1fps 场景下性能完全足够（单次捕获 < 50ms）
2. 快速验证可行性（5 分钟即可确认窗口是否可截图）
3. 单文件部署，无需编译流程
4. 依赖管理简单（pip install 四个包）
5. 用户明确偏好 Python

**何时考虑 Swift**：若需 >10fps 捕获、打包为 .app 分发、或需要 ScreenCaptureKit 的硬件加速特性时，建议迁移到 Swift。

---

## 需要申请的 macOS 权限

| 权限 | 路径 | 必要性 | 说明 |
|------|------|--------|------|
| 屏幕录制 | 系统设置 → 隐私与安全性 → 屏幕录制 | **必须** | 截图 API 的核心权限 |
| 辅助功能 | 系统设置 → 隐私与安全性 → 辅助功能 | 可选 | 仅当使用 Accessibility API 时需要 |

**权限授予方式**：
- Python 脚本运行时，权限授予给**执行脚本的终端应用**（Terminal.app / iTerm2 / VS Code Terminal）
- 首次运行截图 API 时系统会自动弹窗提示
- 也可提前手动在系统设置中添加

**权限检测**：通过尝试调用 `CGWindowListCreateImage` 并检查返回值是否为 None/空白来间接判断权限状态。

---

## 实现架构

```
┌─────────────────────────────────────────────┐
│              CLI 入口 (argparse)              │
├─────────────────────────────────────────────┤
│              CaptureLoop (主循环)             │
│  ┌──────────┐  ┌──────────┐  ┌───────────┐  │
│  │WindowFind│→ │Screenshot│→ │Dedup Check│  │
│  │   er     │  │ Capture  │  │  (dHash)  │  │
│  └──────────┘  └──────────┘  └─────┬─────┘  │
│                                     │        │
│                              ┌──────▼──────┐ │
│                              │ FileManager │ │
│                              │ (保存 PNG)  │ │
│                              └─────────────┘ │
├─────────────────────────────────────────────┤
│  信号处理 (SIGINT/SIGTERM) │ 日志系统       │
└─────────────────────────────────────────────┘
```

---

## 实施步骤

### Task 0：原型验证（5 分钟，最高优先级）

运行一个最小脚本，验证 iPhone Mirroring 窗口是否可被截图：

```python
#!/usr/bin/env python3
"""快速验证：iPhone Mirroring 窗口是否可以被截图"""
import Quartz

# 枚举所有窗口
windows = Quartz.CGWindowListCopyWindowInfo(
    Quartz.kCGWindowListOptionOnScreenOnly,
    Quartz.kCGNullWindowID
)

# 查找 iPhone Mirroring 窗口
target = None
for w in windows:
    owner = w.get(Quartz.kCGWindowOwnerName, "")
    if "iPhone" in owner and "Mirror" in owner:
        target = w
        print(f"✅ 找到窗口: {owner} | 标题: {w.get(Quartz.kCGWindowName, 'N/A')}")
        print(f"   窗口ID: {w.get(Quartz.kCGWindowNumber)} | 尺寸: {w.get(Quartz.kCGWindowBounds)}")
        break

if not target:
    print("❌ 未找到 iPhone Mirroring 窗口，请确认应用已打开")
    exit(1)

# 尝试截图
bounds = target[Quartz.kCGWindowBounds]
rect = Quartz.CGRectMake(bounds["X"], bounds["Y"], bounds["Width"], bounds["Height"])
image_ref = Quartz.CGWindowListCreateImage(
    rect,
    Quartz.kCGWindowListOptionIncludingWindow,
    target[Quartz.kCGWindowNumber],
    Quartz.kCGWindowImageDefault
)

if image_ref:
    width = Quartz.CGImageGetWidth(image_ref)
    height = Quartz.CGImageGetHeight(image_ref)
    print(f"✅ 截图成功! 分辨率: {width}x{height}")
    # 保存验证图片
    from AppKit import NSBitmapImageRep
    bitmap = NSBitmapImageRep.alloc().initWithCGImage_(image_ref)
    png_data = bitmap.representationUsingType_properties_(4, None)  # 4 = PNG
    png_data.writeToFile_atomically_("/tmp/iphone_mirror_test.png", True)
    print("✅ 测试图片已保存到 /tmp/iphone_mirror_test.png")
    print("   请检查图片是否为正常内容（非黑色/空白）")
else:
    print("❌ 截图失败！可能原因：")
    print("   1. 屏幕录制权限未授予")
    print("   2. 窗口内容受 DRM 保护")
```

**判断标准**：
- 输出图片为正常 iPhone 画面 → ✅ 继续开发
- 输出图片为纯黑/空白 → ❌ 需要改用全屏截图+裁剪的降级方案

---

### Task 1：环境准备与依赖安装

```bash
pip3 install pyobjc-framework-Quartz pyobjc-framework-AppKit Pillow imagehash
```

依赖说明：
- `pyobjc-framework-Quartz`：访问 CoreGraphics/Quartz 窗口 API
- `pyobjc-framework-AppKit`：NSBitmapImageRep 图像转换
- `Pillow`：图像处理和格式转换
- `imagehash`：感知哈希去重

---

### Task 2：完整 MVP 实现

核心模块设计：

**WindowFinder** — 窗口查找
- `CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly, kCGNullWindowID)` 枚举窗口
- 按 `kCGWindowOwnerName == "iPhone Mirroring"` 过滤
- 返回窗口 ID、边界(bounds)、PID 等信息
- 每次循环重新查询（自动跟踪窗口移动/缩放）

**ScreenshotCapture** — 截图引擎
- `CGWindowListCreateImage(rect, kCGWindowListOptionIncludingWindow, windowID, kCGWindowImageDefault)`
- CGImage → NSBitmapImageRep → TIFF data → PIL Image 转换链
- 验证截图有效性（非空、非过小）

**DeduplicateManager** — 去重管理
- 使用 `imagehash.dhash(image)` 计算差异哈希
- 汉明距离 ≤ 阈值（默认 0）判定为重复
- 仅保留最近一帧的哈希值（内存开销 O(1)）

**FileManager** — 文件存储
- 文件名格式：`screenshots/2026-07-01_12-30-05.png`
- 目录自动创建
- 原子写入（先写临时文件再 rename）

**CaptureLoop** — 主循环
- 精确间隔控制（补偿处理耗时）
- SIGINT/SIGTERM 优雅退出
- 连续错误计数与退出策略
- 每 60 次循环输出统计信息

---

### Task 3：错误处理方案

| 场景 | 检测方式 | 处理策略 |
|------|----------|----------|
| 窗口找不到 | `find_window() → None` | 日志警告，继续轮询等待；连续 30 次失败后提示用户 |
| 权限不足 | `CGWindowListCreateImage → None` | 启动时检测，输出明确提示引导用户开启权限 |
| 窗口最小化 | 窗口 bounds 宽/高 < 100px | 跳过本次截图，等待窗口恢复 |
| 窗口被遮挡 | 无法精确检测 | 使用 `kCGWindowListOptionIncludingWindow` 直接截取窗口内容（不受遮挡影响） |
| 磁盘空间不足 | 写入异常捕获 | 日志错误，暂停截图，等待空间释放 |
| 图片转换失败 | PIL 异常 | 跳过本帧，记录错误，继续下一帧 |

---

### Task 4：防重复截图逻辑

```python
import imagehash
from PIL import Image

class DeduplicateManager:
    def __init__(self, threshold=0):
        self.threshold = threshold  # 汉明距离阈值
        self.last_hash = None

    def is_duplicate(self, image: Image.Image) -> bool:
        current_hash = imagehash.dhash(image)  # 差异哈希，8x8=64bit
        
        if self.last_hash is None:
            self.last_hash = current_hash
            return False
        
        distance = self.last_hash - current_hash  # 汉明距离
        if distance <= self.threshold:
            return True  # 重复，跳过
        
        self.last_hash = current_hash
        return False
```

**哈希方法选择**：
- `dhash`（差异哈希）：推荐，对微小变化敏感度适中，性能优秀（~1ms/帧）
- `phash`（感知哈希）：更鲁棒但稍慢
- `SHA256`（精确匹配）：仅检测完全相同的图片，可作为补充

**阈值建议**：
- `threshold=0`：仅跳过完全相同的画面（最保守）
- `threshold=3-5`：跳过几乎相同的画面（推荐用于静态画面场景）

---

### Task 5：生产级增强（可选）

1. **launchd 后台服务**：创建 plist 实现开机自启
2. **日志轮转**：RotatingFileHandler，10MB/文件，保留 7 份
3. **磁盘空间监控**：定期检查可用空间
4. **HEIC 格式支持**：节省 ~70% 存储空间
5. **配置文件**：支持 YAML/JSON 配置文件
6. **Web 状态页**：可选的 HTTP 状态接口

---

## 存储估算

| 格式 | 单张大小（iPhone 15 Pro 分辨率） | 每小时 | 每天（24h） |
|------|-------------------------------|--------|------------|
| PNG（无损） | 1-2 MB | 3.6-7.2 GB | 86-173 GB |
| JPEG（质量 85%） | 200-400 KB | 0.7-1.4 GB | 17-34 GB |
| 含去重（预估 70% 重复） | — | 实际 30% | 大幅降低 |

**建议**：默认使用 PNG 保证画质；配合去重后实际存储显著降低。

---

## 降级方案（如果窗口受 DRM 保护）

如果验证发现直接截图返回黑色图像，可使用以下降级方案：

```python
# 方案 B：全屏截图 + 按窗口坐标裁剪
# 原理：全屏截图不受单窗口 DRM 限制

# 1. 获取窗口位置信息（这个不受保护限制）
bounds = find_window_bounds()

# 2. 全屏截图
full_screen = Quartz.CGWindowListCreateImage(
    Quartz.CGRectInfinite,
    Quartz.kCGWindowListOptionOnScreenOnly,
    Quartz.kCGNullWindowID,
    Quartz.kCGWindowImageDefault
)

# 3. 按窗口坐标裁剪
cropped = crop_to_bounds(full_screen, bounds)
```

**注意**：此方案在窗口被其他窗口遮挡时会捕获到遮挡内容。

---

## 被否决的方案

| 方案 | 否决原因 |
|------|----------|
| Node.js | 没有成熟的 macOS 窗口 API 绑定，需要 native addon |
| Electron + desktopCapturer | 过重，不适合 CLI 工具 |
| AppleScript + screencapture | 不稳定，无法精确控制窗口截图 |
| GUI 自动化（PyAutoGUI） | 不稳定，依赖坐标，无法应对窗口移动 |
| Swift ScreenCaptureKit | 性能更优但开发周期长 3-5x，1fps 场景下 Python 足够 |

---

## 总结：推荐执行路线

```
验证阶段（5分钟）
  ├── ✅ 截图正常 → 继续开发 Python MVP（Task 1-4）
  └── ❌ 截图黑屏 → 使用降级方案（全屏截图+裁剪）

MVP 阶段（1-2天）
  → 完整 Python 单文件工具，包含所有核心功能

生产阶段（可选，1-2周）
  → launchd 服务化 / Swift 迁移 / Web 监控面板
```
