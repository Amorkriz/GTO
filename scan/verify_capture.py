#!/usr/bin/env python3
"""
快速验证脚本：检测 iPhone Mirroring 窗口是否可以被截图

功能：
1. 枚举所有窗口，查找 iPhone Mirroring 窗口
2. 获取窗口边界信息
3. 尝试使用 CGWindowListCreateImage 截图
4. 保存测试图片到 /tmp/iphone_mirror_test.png
5. 输出详细的验证结果和建议
"""

import io
import sys

try:
    import Quartz
    from AppKit import NSBitmapImageRep, NSPNGFileType, NSScreen
    from PIL import Image
    import numpy as np
except ImportError as e:
    print(f"❌ 依赖导入失败: {e}")
    print("   请先安装依赖: pip install pyobjc-framework-Quartz pyobjc-framework-Cocoa Pillow numpy")
    sys.exit(1)


def find_iphone_mirroring_window():
    """枚举所有窗口，查找 iPhone Mirroring 窗口"""
    print("=" * 60)
    print("🔍 正在枚举系统窗口...")
    print("=" * 60)

    windows = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly,
        Quartz.kCGNullWindowID
    )

    if not windows:
        print("❌ 无法获取窗口列表，可能是权限问题")
        return None

    print(f"   共发现 {len(windows)} 个窗口")
    print()

    # 匹配关键字列表（兼容中英文，有空格和无空格）
    match_keywords = ["iPhone Mirroring", "iPhone 镜像", "iPhone镜像"]

    target = None
    candidates = []

    for w in windows:
        owner = w.get(Quartz.kCGWindowOwnerName, "")
        name = w.get(Quartz.kCGWindowName, "")

        # 检查是否匹配 iPhone Mirroring
        for keyword in match_keywords:
            if keyword in owner or keyword in name:
                candidates.append(w)
                break

    if not candidates:
        print("❌ 未找到 iPhone Mirroring 窗口")
        print()
        print("   可能原因：")
        print("   1. iPhone Mirroring 应用未打开")
        print("   2. iPhone 未连接到 Mac")
        print("   3. 系统不支持 iPhone Mirroring (需要 macOS Sequoia 15+)")
        print()
        print("   建议：")
        print("   - 打开 iPhone Mirroring 应用 (/System/Applications/iPhone Mirroring.app)")
        print("   - 确认 iPhone 已配对并在附近")
        print()

        # 列出所有窗口供调试
        print("   当前所有窗口列表（供调试）：")
        print("   " + "-" * 50)
        for w in windows[:20]:
            owner = w.get(Quartz.kCGWindowOwnerName, "")
            name = w.get(Quartz.kCGWindowName, "")
            wid = w.get(Quartz.kCGWindowNumber, 0)
            if owner:
                print(f"   [{wid:>5}] {owner} | {name}")
        if len(windows) > 20:
            print(f"   ... 还有 {len(windows) - 20} 个窗口未显示")
        return None

    # 选择最佳候选窗口（面积最大的）
    print(f"✅ 找到 {len(candidates)} 个候选窗口：")
    print()

    best_area = 0
    for i, w in enumerate(candidates):
        owner = w.get(Quartz.kCGWindowOwnerName, "")
        name = w.get(Quartz.kCGWindowName, "")
        wid = w.get(Quartz.kCGWindowNumber, 0)
        bounds = w.get(Quartz.kCGWindowBounds, {})
        width = bounds.get("Width", 0)
        height = bounds.get("Height", 0)
        x = bounds.get("X", 0)
        y = bounds.get("Y", 0)
        area = width * height

        print(f"   [{i+1}] 窗口 ID: {wid}")
        print(f"       应用名: {owner}")
        print(f"       窗口标题: {name or '(无标题)'}")
        print(f"       位置: ({x}, {y})")
        print(f"       尺寸: {width} x {height}")
        print(f"       面积: {area} px²")
        print()

        if area > best_area:
            best_area = area
            target = w

    return target


def capture_window(window_info):
    """尝试截取指定窗口（先直接截图，若失败/全黑则自动尝试全屏裁剪方案）"""
    print("=" * 60)
    print("📸 正在尝试截图...")
    print("=" * 60)

    wid = window_info.get(Quartz.kCGWindowNumber, 0)
    bounds = window_info.get(Quartz.kCGWindowBounds, {})
    width = bounds.get("Width", 0)
    height = bounds.get("Height", 0)

    # 检查窗口尺寸
    if width < 100 or height < 100:
        print(f"⚠️  窗口尺寸过小 ({width}x{height})，可能已最小化")
        print("   请确保 iPhone Mirroring 窗口可见且未最小化")
        return False

    # ============================================================
    # 方案 A: 直接窗口截图
    # ============================================================
    print()
    print("   --- 方案 A: 直接窗口截图 ---")

    rect = Quartz.CGRectMake(
        bounds["X"], bounds["Y"],
        bounds["Width"], bounds["Height"]
    )

    image_ref = Quartz.CGWindowListCreateImage(
        rect,
        Quartz.kCGWindowListOptionIncludingWindow,
        wid,
        Quartz.kCGWindowImageDefault
    )

    direct_success = False
    direct_is_black = False

    if not image_ref:
        print("   ❌ 方案 A 失败: CGWindowListCreateImage 返回 None")
        print("      可能缺少屏幕录制权限或窗口 ID 无效")
    else:
        img_width = Quartz.CGImageGetWidth(image_ref)
        img_height = Quartz.CGImageGetHeight(image_ref)
        print(f"   截图分辨率: {img_width} x {img_height}")

        # 转换为 PNG 并检查内容
        bitmap = NSBitmapImageRep.alloc().initWithCGImage_(image_ref)
        if bitmap:
            png_data = bitmap.representationUsingType_properties_(NSPNGFileType, None)
            if png_data:
                output_path_a = "/tmp/iphone_mirror_test_direct.png"
                png_data.writeToFile_atomically_(output_path_a, True)
                print(f"   已保存到: {output_path_a}")

                # 检查是否为全黑
                pil_img = Image.open(io.BytesIO(png_data))
                img_array = np.array(pil_img)
                mean_val = img_array.mean()
                std_val = img_array.std()
                print(f"   像素均值: {mean_val:.2f}, 标准差: {std_val:.2f}")

                if mean_val < 5 and std_val < 2:
                    print("   ⚠️  图片接近纯黑 → DRM 内容保护导致")
                    direct_is_black = True
                else:
                    print("   ✅ 方案 A 截图内容正常")
                    direct_success = True

    # ============================================================
    # 方案 B: 全屏截图 + 按窗口坐标裁剪（绕过 DRM）
    # ============================================================
    print()
    print("   --- 方案 B: 全屏截图 + 裁剪（绕过 DRM）---")

    full_img = Quartz.CGWindowListCreateImage(
        Quartz.CGRectInfinite,
        Quartz.kCGWindowListOptionOnScreenOnly,
        Quartz.kCGNullWindowID,
        Quartz.kCGWindowImageDefault
    )

    fullscreen_success = False

    if not full_img:
        print("   ❌ 全屏截图失败: CGWindowListCreateImage 返回 None")
        print("      请检查屏幕录制权限")
    else:
        full_pixel_w = Quartz.CGImageGetWidth(full_img)
        full_pixel_h = Quartz.CGImageGetHeight(full_img)
        print(f"   全屏分辨率: {full_pixel_w} x {full_pixel_h}")

        # 计算 Retina scale factor
        main_screen = NSScreen.mainScreen()
        frame = main_screen.frame()
        logical_w = frame.size.width
        logical_h = frame.size.height

        scale_x = full_pixel_w / logical_w
        scale_y = full_pixel_h / logical_h
        print(f"   逻辑屏幕: {logical_w} x {logical_h}, scale=({scale_x:.2f}, {scale_y:.2f})")

        # 转换全屏图像
        bitmap_full = NSBitmapImageRep.alloc().initWithCGImage_(full_img)
        if bitmap_full:
            png_data_full = bitmap_full.representationUsingType_properties_(4, None)  # 4 = PNG
            if png_data_full:
                pil_full = Image.open(io.BytesIO(png_data_full))

                # 按窗口坐标裁剪
                crop_x = int(bounds["X"] * scale_x)
                crop_y = int(bounds["Y"] * scale_y)
                crop_w = int(bounds["Width"] * scale_x)
                crop_h = int(bounds["Height"] * scale_y)

                cropped = pil_full.crop((crop_x, crop_y, crop_x + crop_w, crop_y + crop_h))
                cropped = cropped.convert("RGB")

                # 保存裁剪结果
                output_path_b = "/tmp/iphone_mirror_test_fullscreen_crop.png"
                cropped.save(output_path_b, format="PNG")
                print(f"   已保存到: {output_path_b}")
                print(f"   裁剪区域: ({crop_x}, {crop_y}, {crop_w}x{crop_h})")

                # 检查内容
                img_array = np.array(cropped)
                mean_val = img_array.mean()
                std_val = img_array.std()
                print(f"   像素均值: {mean_val:.2f}, 标准差: {std_val:.2f}")

                if mean_val < 5 and std_val < 2:
                    print("   ⚠️  裁剪结果仍为纯黑")
                else:
                    print("   ✅ 方案 B 截图内容正常！")
                    fullscreen_success = True

    # ============================================================
    # 对比总结
    # ============================================================
    print()
    print("=" * 60)
    print("📊 两种方案对比结果")
    print("=" * 60)
    print(f"   方案 A (直接窗口截图):    {'✅ 正常' if direct_success else ('⚠️ 全黑(DRM)' if direct_is_black else '❌ 失败')}")
    print(f"   方案 B (全屏截图+裁剪):   {'✅ 正常' if fullscreen_success else '❌ 失败'}")
    print()

    if fullscreen_success and not direct_success:
        print("   📌 结论：窗口存在 DRM 保护，必须使用全屏截图+裁剪方案")
        print("   iphone_mirror_capture.py 已采用此方案，可直接使用")
    elif direct_success:
        print("   📌 结论：直接截图即可工作（无 DRM 保护）")
    else:
        print("   📌 结论：两种方案均失败，请检查：")
        print("      1. 屏幕录制权限是否已授予")
        print("      2. iPhone Mirroring 窗口是否可见")

    return direct_success or fullscreen_success


def verify_image_content(path, width, height):
    """验证截图内容是否有效（非纯黑/纯白）"""
    print("=" * 60)
    print("🔬 正在验证图片内容...")
    print("=" * 60)

    img = Image.open(path)
    img_array = np.array(img)

    # 计算像素统计
    mean_val = img_array.mean()
    std_val = img_array.std()

    print(f"   像素均值: {mean_val:.2f}")
    print(f"   像素标准差: {std_val:.2f}")
    print()

    # 判断是否为纯黑图像
    if mean_val < 5 and std_val < 2:
        print("⚠️  警告：图片接近纯黑！")
        print()
        print("   这可能意味着：")
        print("   1. iPhone Mirroring 使用了 DRM 内容保护")
        print("   2. 需要使用降级方案（全屏截图+裁剪）")
        print()
        print("   建议：")
        print("   - 确认屏幕录制权限已正确授予")
        print("   - 如果权限已授予但仍为黑色，说明窗口受 DRM 保护")
        return

    # 判断是否为纯白图像
    if mean_val > 250 and std_val < 2:
        print("⚠️  警告：图片接近纯白！")
        print("   窗口内容可能尚未加载")
        return

    # 正常情况
    print("✅ 图片内容看起来正常！")
    print()
    print("   结论：iPhone Mirroring 窗口可以被正常截图")
    print("   可以继续使用完整的截图工具 (iphone_mirror_capture.py)")


def main():
    """主函数"""
    print()
    print("╔══════════════════════════════════════════════════════════╗")
    print("║   iPhone Mirroring 窗口截图验证工具                      ║")
    print("╚══════════════════════════════════════════════════════════╝")
    print()

    # 步骤 1: 查找窗口
    window = find_iphone_mirroring_window()
    if not window:
        sys.exit(1)

    print()

    # 步骤 2: 尝试截图（自动对比直接截图 vs 全屏裁剪方案）
    success = capture_window(window)
    if not success:
        sys.exit(1)

    print()
    print("=" * 60)
    print("📋 验证总结")
    print("=" * 60)
    print("   ✅ 窗口查找: 成功")
    print("   ✅ 截图捕获: 成功")
    print(f"   📁 直接截图: /tmp/iphone_mirror_test_direct.png")
    print(f"   📁 全屏裁剪: /tmp/iphone_mirror_test_fullscreen_crop.png")
    print()
    print("   下一步：运行完整截图工具")
    print("   python3 iphone_mirror_capture.py --output ~/Screenshots/iPhone")
    print()


if __name__ == "__main__":
    main()
