#!/usr/bin/env python3
"""
iPhone Mirroring 窗口自动截图工具

功能：
- 自动定位 iPhone Mirroring 窗口
- 定时截图并保存为 PNG
- 基于感知哈希的智能去重
- 优雅的信号处理和错误恢复
- 完整的日志系统

使用方法：
    python3 iphone_mirror_capture.py --output ~/Screenshots/iPhone
    python3 iphone_mirror_capture.py --output ./captures --interval 2.0 --hash-threshold 3
"""

import argparse
import io
import logging
import os
import signal
import sys
import tempfile
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

try:
    import Quartz
    from AppKit import NSBitmapImageRep, NSTIFFCompression, NSScreen
    from PIL import Image
    import imagehash
except ImportError as e:
    print(f"❌ 依赖导入失败: {e}")
    print("   请先安装依赖:")
    print("   pip install pyobjc-framework-Quartz pyobjc-framework-Cocoa Pillow imagehash")
    sys.exit(1)


# ============================================================================
# WindowFinder - 窗口查找器
# ============================================================================

class WindowFinder:
    """查找并定位 iPhone Mirroring 窗口"""

    # 匹配关键字（兼容中英文系统）
    MATCH_KEYWORDS = ["iPhone Mirroring", "iPhone 镜像", "iPhone镜像"]
    # 最小有效窗口尺寸
    MIN_WINDOW_SIZE = 100

    def __init__(self, logger: logging.Logger):
        self.logger = logger

    def find_window(self) -> Optional[dict]:
        """
        查找 iPhone Mirroring 窗口

        返回:
            窗口信息字典，包含 window_id, bounds, pid, owner_name
            未找到返回 None
        """
        windows = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly,
            Quartz.kCGNullWindowID
        )

        if not windows:
            self.logger.warning("无法获取窗口列表")
            return None

        # 遍历查找匹配窗口
        best_window = None
        best_area = 0

        for w in windows:
            owner = w.get(Quartz.kCGWindowOwnerName, "")

            # 检查是否匹配
            matched = False
            for keyword in self.MATCH_KEYWORDS:
                if keyword in owner:
                    matched = True
                    break

            if not matched:
                continue

            bounds = w.get(Quartz.kCGWindowBounds, {})
            width = bounds.get("Width", 0)
            height = bounds.get("Height", 0)
            area = width * height

            if area > best_area:
                best_area = area
                best_window = w

        if not best_window:
            return None

        # 提取窗口信息
        bounds = best_window.get(Quartz.kCGWindowBounds, {})
        window_info = {
            "window_id": best_window.get(Quartz.kCGWindowNumber, 0),
            "bounds": bounds,
            "pid": best_window.get(Quartz.kCGWindowOwnerPID, 0),
            "owner_name": best_window.get(Quartz.kCGWindowOwnerName, ""),
            "window_name": best_window.get(Quartz.kCGWindowName, ""),
        }

        return window_info

    def is_window_visible(self, window_info: dict) -> bool:
        """检查窗口是否可见（未最小化）"""
        bounds = window_info.get("bounds", {})
        width = bounds.get("Width", 0)
        height = bounds.get("Height", 0)
        return width > self.MIN_WINDOW_SIZE and height > self.MIN_WINDOW_SIZE


# ============================================================================
# ScreenshotCapture - 截图引擎
# ============================================================================

class ScreenshotCapture:
    """
    使用全屏截图 + 裁剪方式截取窗口

    注意：iPhone Mirroring（iPhone镜像）窗口存在 DRM 内容保护，
    直接使用 kCGWindowListOptionIncludingWindow + 窗口 ID 截图会返回全黑图像。
    解决方案：先全屏截图（kCGWindowListOptionOnScreenOnly + kCGNullWindowID），
    再按窗口坐标裁剪，即可正常获取窗口内容。
    """

    def __init__(self, logger: logging.Logger):
        self.logger = logger

    def capture(self, window_info: dict) -> Optional[Image.Image]:
        """
        截取指定窗口并返回 PIL Image

        方案：全屏截图 + 按窗口 bounds 裁剪（绕过 DRM 保护）
        转换链: CGImage → NSBitmapImageRep → PNG bytes → PIL Image (RGB)

        返回:
            PIL Image (RGB 模式) 或 None
        """
        bounds = window_info["bounds"]
        x = bounds["X"]
        y = bounds["Y"]
        width = bounds["Width"]
        height = bounds["Height"]

        # 1. 全屏截图（绕过 DRM 保护，不指定特定窗口 ID）
        full_img = Quartz.CGWindowListCreateImage(
            Quartz.CGRectInfinite,
            Quartz.kCGWindowListOptionOnScreenOnly,
            Quartz.kCGNullWindowID,
            Quartz.kCGWindowImageDefault
        )

        if not full_img:
            self.logger.error("全屏截图失败 (CGWindowListCreateImage 返回 None)，可能缺少屏幕录制权限")
            return None

        # 2. 计算 Retina scale factor
        #    通过比较全屏图实际像素尺寸和逻辑屏幕尺寸来确定缩放比例
        full_pixel_w = Quartz.CGImageGetWidth(full_img)
        full_pixel_h = Quartz.CGImageGetHeight(full_img)

        main_screen = NSScreen.mainScreen()
        frame = main_screen.frame()
        logical_w = frame.size.width
        logical_h = frame.size.height

        scale_x = full_pixel_w / logical_w
        scale_y = full_pixel_h / logical_h

        self.logger.debug(
            f"屏幕: {logical_w}x{logical_h} 逻辑, {full_pixel_w}x{full_pixel_h} 像素, "
            f"scale=({scale_x:.2f}, {scale_y:.2f})"
        )

        # 3. CGImage → NSBitmapImageRep → PNG bytes → PIL Image
        bitmap = NSBitmapImageRep.alloc().initWithCGImage_(full_img)
        if not bitmap:
            self.logger.error("NSBitmapImageRep 初始化失败")
            return None

        # 4 = NSBitmapImageFileTypePNG
        png_data = bitmap.representationUsingType_properties_(4, None)
        if not png_data:
            self.logger.error("PNG 数据转换失败")
            return None

        try:
            pil_full = Image.open(io.BytesIO(png_data))
        except Exception as e:
            self.logger.error(f"PIL 全屏图像解析失败: {e}")
            return None

        # 4. 按窗口坐标裁剪
        crop_x = int(x * scale_x)
        crop_y = int(y * scale_y)
        crop_w = int(width * scale_x)
        crop_h = int(height * scale_y)

        cropped = pil_full.crop((crop_x, crop_y, crop_x + crop_w, crop_y + crop_h))
        cropped = cropped.convert("RGB")

        self.logger.debug(f"裁剪区域: ({crop_x}, {crop_y}, {crop_w}x{crop_h})")
        return cropped

    def check_permission(self) -> bool:
        """
        检测屏幕录制权限

        通过尝试截取一个窗口来间接判断权限状态
        """
        # 尝试截取整个屏幕的一小块区域
        rect = Quartz.CGRectMake(0, 0, 1, 1)
        image_ref = Quartz.CGWindowListCreateImage(
            rect,
            Quartz.kCGWindowListOptionOnScreenOnly,
            Quartz.kCGNullWindowID,
            Quartz.kCGWindowImageDefault
        )
        return image_ref is not None


# ============================================================================
# DeduplicateManager - 去重管理器
# ============================================================================

class DeduplicateManager:
    """基于感知哈希的图片去重"""

    def __init__(self, threshold: int = 0, logger: logging.Logger = None):
        """
        参数:
            threshold: 汉明距离阈值，<=threshold 判定为重复
                      0 = 仅跳过完全相同画面
                      3-5 = 跳过几乎相同的画面
        """
        self.threshold = threshold
        self.logger = logger
        self.last_hash = None
        # 统计信息
        self.total_frames = 0
        self.duplicate_frames = 0
        self.saved_frames = 0

    def is_duplicate(self, image: Image.Image) -> bool:
        """
        判断图片是否与上一帧重复

        返回:
            True = 重复（应跳过）
            False = 不重复（应保存）
        """
        self.total_frames += 1

        # 计算差异哈希
        current_hash = imagehash.dhash(image)

        if self.last_hash is None:
            self.last_hash = current_hash
            self.saved_frames += 1
            return False

        # 计算汉明距离
        distance = self.last_hash - current_hash

        if distance <= self.threshold:
            self.duplicate_frames += 1
            return True

        # 不重复，更新哈希
        self.last_hash = current_hash
        self.saved_frames += 1
        return False

    def get_stats(self) -> dict:
        """返回去重统计信息"""
        return {
            "total_frames": self.total_frames,
            "duplicate_frames": self.duplicate_frames,
            "saved_frames": self.saved_frames,
            "dedup_rate": (
                f"{self.duplicate_frames / self.total_frames * 100:.1f}%"
                if self.total_frames > 0 else "0%"
            ),
        }


# ============================================================================
# 文件管理
# ============================================================================

def save_image(image: Image.Image, output_dir: Path, logger: logging.Logger) -> Optional[str]:
    """
    保存图片到指定目录

    文件名格式: 2026-07-01_12-30-05.png
    使用原子写入（先写临时文件再 rename）

    返回:
        保存的文件路径，失败返回 None
    """
    # 生成文件名
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    filename = f"{timestamp}.png"
    filepath = output_dir / filename

    # 处理同一秒内多次截图（添加序号）
    if filepath.exists():
        for i in range(1, 100):
            filename = f"{timestamp}_{i:02d}.png"
            filepath = output_dir / filename
            if not filepath.exists():
                break

    # 原子写入：先写临时文件再 rename
    try:
        # 在目标目录创建临时文件
        fd, tmp_path = tempfile.mkstemp(suffix=".png", dir=str(output_dir))
        os.close(fd)

        # 保存图片到临时文件
        image.save(tmp_path, format="PNG", optimize=False)

        # 原子 rename
        os.rename(tmp_path, str(filepath))

        logger.debug(f"已保存: {filename}")
        return str(filepath)

    except OSError as e:
        logger.error(f"文件保存失败: {e}")
        # 清理临时文件
        try:
            if 'tmp_path' in locals() and os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass
        return None


# ============================================================================
# CaptureLoop - 主循环
# ============================================================================

class CaptureLoop:
    """截图主循环控制器"""

    # 连续错误上限
    MAX_CONSECUTIVE_ERRORS = 30
    # 统计输出间隔（循环次数）
    STATS_INTERVAL = 60

    def __init__(
        self,
        output_dir: Path,
        interval: float,
        hash_threshold: int,
        logger: logging.Logger,
    ):
        self.output_dir = output_dir
        self.interval = interval
        self.logger = logger

        # 初始化各模块
        self.window_finder = WindowFinder(logger)
        self.capture = ScreenshotCapture(logger)
        self.dedup = DeduplicateManager(threshold=hash_threshold, logger=logger)

        # 运行状态
        self._running = False
        self._consecutive_errors = 0
        self._loop_count = 0
        self._start_time = None

    def start(self):
        """启动截图循环"""
        self._running = True
        self._start_time = time.time()

        # 注册信号处理
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

        # 权限检查
        if not self.capture.check_permission():
            self.logger.error("❌ 屏幕录制权限未授予！")
            self.logger.error("   请前往：系统设置 → 隐私与安全性 → 屏幕录制")
            self.logger.error("   添加运行此脚本的终端应用，然后重启终端")
            return

        self.logger.info("🚀 截图工具已启动")
        self.logger.info(f"   输出目录: {self.output_dir}")
        self.logger.info(f"   截图间隔: {self.interval}s")
        self.logger.info(f"   去重阈值: {self.dedup.threshold}")
        self.logger.info("   按 Ctrl+C 停止")
        self.logger.info("")

        # 主循环
        while self._running:
            loop_start = time.time()
            self._loop_count += 1

            try:
                self._capture_one_frame()
            except Exception as e:
                self.logger.error(f"未预期的异常: {e}", exc_info=True)
                self._consecutive_errors += 1

            # 检查连续错误
            if self._consecutive_errors >= self.MAX_CONSECUTIVE_ERRORS:
                self.logger.error(
                    f"连续错误达到 {self.MAX_CONSECUTIVE_ERRORS} 次，退出"
                )
                break

            # 定期输出统计
            if self._loop_count % self.STATS_INTERVAL == 0:
                self._print_stats()

            # 精确间隔控制（补偿处理耗时）
            elapsed = time.time() - loop_start
            sleep_time = max(0, self.interval - elapsed)
            if sleep_time > 0 and self._running:
                time.sleep(sleep_time)

        # 退出时输出最终统计
        self._print_final_stats()

    def _capture_one_frame(self):
        """执行单次截图流程"""
        # 1. 查找窗口
        window_info = self.window_finder.find_window()
        if not window_info:
            self.logger.warning("未找到 iPhone Mirroring 窗口，等待中...")
            self._consecutive_errors += 1
            return

        # 2. 检查窗口可见性
        if not self.window_finder.is_window_visible(window_info):
            self.logger.debug("窗口已最小化，跳过截图")
            return

        # 3. 截图
        image = self.capture.capture(window_info)
        if not image:
            self._consecutive_errors += 1
            return

        # 4. 去重检查（threshold < 0 时禁用去重）
        if self.dedup.threshold >= 0 and self.dedup.is_duplicate(image):
            self.logger.debug("画面未变化，跳过保存")
            self._consecutive_errors = 0  # 截图成功，重置错误计数
            return

        # 5. 保存
        saved_path = save_image(image, self.output_dir, self.logger)
        if saved_path:
            self._consecutive_errors = 0
            self.logger.info(f"📸 已保存: {Path(saved_path).name}")
        else:
            self._consecutive_errors += 1

    def _signal_handler(self, signum, frame):
        """信号处理：优雅退出"""
        sig_name = signal.Signals(signum).name
        self.logger.info(f"\n收到 {sig_name} 信号，正在停止...")
        self._running = False

    def _print_stats(self):
        """输出运行统计"""
        stats = self.dedup.get_stats()
        elapsed = time.time() - self._start_time
        elapsed_min = elapsed / 60

        self.logger.info(
            f"📊 统计 | 运行 {elapsed_min:.1f}分钟 | "
            f"总帧数 {stats['total_frames']} | "
            f"已保存 {stats['saved_frames']} | "
            f"去重 {stats['duplicate_frames']} ({stats['dedup_rate']})"
        )

    def _print_final_stats(self):
        """输出最终统计"""
        stats = self.dedup.get_stats()
        elapsed = time.time() - self._start_time

        self.logger.info("")
        self.logger.info("=" * 50)
        self.logger.info("📋 运行结束统计")
        self.logger.info("=" * 50)
        self.logger.info(f"   运行时长: {elapsed:.1f} 秒 ({elapsed/60:.1f} 分钟)")
        self.logger.info(f"   总循环数: {self._loop_count}")
        self.logger.info(f"   总帧数:   {stats['total_frames']}")
        self.logger.info(f"   已保存:   {stats['saved_frames']}")
        self.logger.info(f"   去重跳过: {stats['duplicate_frames']} ({stats['dedup_rate']})")
        self.logger.info(f"   输出目录: {self.output_dir}")
        self.logger.info("=" * 50)


# ============================================================================
# 日志配置
# ============================================================================

def setup_logging(output_dir: Path, log_level: str) -> logging.Logger:
    """
    配置日志系统

    - 控制台输出（彩色简洁格式）
    - 文件输出（详细格式，RotatingFileHandler）
    """
    logger = logging.getLogger("iphone_mirror_capture")
    logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))

    # 控制台 Handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.DEBUG)
    console_format = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S"
    )
    console_handler.setFormatter(console_format)
    logger.addHandler(console_handler)

    # 文件 Handler（RotatingFileHandler）
    log_dir = output_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "capture.log"

    file_handler = RotatingFileHandler(
        str(log_file),
        maxBytes=10 * 1024 * 1024,  # 10MB
        backupCount=7,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)
    file_format = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    file_handler.setFormatter(file_format)
    logger.addHandler(file_handler)

    return logger


# ============================================================================
# CLI 入口
# ============================================================================

def parse_args() -> argparse.Namespace:
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description="iPhone Mirroring 窗口自动截图工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  %(prog)s --output ~/Screenshots/iPhone
  %(prog)s --output ./captures --interval 2.0
  %(prog)s --output ./captures --hash-threshold 3 --log-level DEBUG
        """
    )

    parser.add_argument(
        "--output", "-o",
        type=str,
        required=True,
        help="截图保存目录（必填）"
    )

    parser.add_argument(
        "--interval", "-i",
        type=float,
        default=1.0,
        help="截图间隔秒数（默认: 1.0）"
    )

    parser.add_argument(
        "--hash-threshold", "-t",
        type=int,
        default=0,
        help="去重汉明距离阈值（默认: 0，仅跳过完全相同画面）"
    )

    parser.add_argument(
        "--no-dedup",
        action="store_true",
        default=False,
        help="禁用去重，每帧都保存"
    )

    parser.add_argument(
        "--log-level", "-l",
        type=str,
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="日志级别（默认: INFO）"
    )

    return parser.parse_args()


def main():
    """程序主入口"""
    args = parse_args()

    # 创建输出目录
    output_dir = Path(args.output).expanduser().resolve()
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"❌ 无法创建输出目录: {e}")
        sys.exit(1)

    # 配置日志
    logger = setup_logging(output_dir, args.log_level)

    # 参数验证
    if args.interval < 0.1:
        logger.warning(f"截图间隔 {args.interval}s 过短，已调整为 0.1s")
        args.interval = 0.1

    if args.no_dedup:
        args.hash_threshold = -1  # 禁用去重
    elif args.hash_threshold < 0:
        logger.warning("去重阈值不能为负数，已调整为 0")
        args.hash_threshold = 0

    # 启动主循环
    loop = CaptureLoop(
        output_dir=output_dir,
        interval=args.interval,
        hash_threshold=args.hash_threshold,
        logger=logger,
    )

    loop.start()


if __name__ == "__main__":
    main()
