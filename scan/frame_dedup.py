"""Frame deduplication shared by the desktop capture CLI and the live workbench."""
import logging

import imagehash
from PIL import Image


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
