"""图片凭证存储。客户端和模型只使用凭证 ID，不接收任意本地路径。"""
from __future__ import annotations
import base64
import binascii
import io
import json
from pathlib import Path
import threading
import uuid
import warnings
from PIL import Image, UnidentifiedImageError
from .validators.common import fail

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


class EvidenceStore:
    """订单资料与图片共用 data/orders/<order_id>/ 目录，无独立凭证索引。"""
    def __init__(self, directory: Path):
        self.directory = directory.resolve()
        self.lock = threading.RLock()

    def _order_dir(self, user_id, order_id):
        if not isinstance(order_id, str) or not order_id or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-" for c in order_id):
            fail("INVALID_ORDER_ID", "订单号格式不正确")
        directory = (self.directory / order_id).resolve()
        if directory.parent != self.directory:
            fail("EVIDENCE_NOT_FOUND", "订单图片目录不可用")
        try:
            order = json.loads((directory / "order.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            fail("EVIDENCE_NOT_FOUND", "订单资料不存在或不可用")
        if not isinstance(order, dict) or order.get("order_id") != order_id or order.get("user_id") != user_id:
            fail("EVIDENCE_NOT_FOUND", "图片凭证不存在或无权访问")
        images = (directory / "images").resolve()
        if images.parent != directory:
            fail("EVIDENCE_NOT_FOUND", "订单图片目录不可用")
        return images

    @staticmethod
    def _inspect(data):
        if not data or len(data) > MAX_IMAGE_BYTES:
            fail("IMAGE_TOO_LARGE", "图片为空或超过 8 MB")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(data)) as picture:
                    kind = picture.format
                    width, height = picture.size
                    if kind not in FORMATS or width * height > MAX_IMAGE_PIXELS:
                        fail("INVALID_IMAGE", "仅支持不超过 2000 万像素的 JPEG、PNG、WebP")
                    if getattr(picture, "n_frames", 1) != 1:
                        fail("INVALID_IMAGE", "请上传单张静态图片")
                    picture.verify()
                with Image.open(io.BytesIO(data)) as picture:
                    picture.load()
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning):
            fail("INVALID_IMAGE", "文件不是有效的静态图片")
        return kind, width, height

    def add(self, encoded: str, user_id: str, order_id: str):
        directory = self._order_dir(user_id, order_id)
        if len(encoded) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
            fail("IMAGE_TOO_LARGE", "每张图片不能超过 8 MB")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            fail("INVALID_IMAGE", "图片编码无效")
        kind, width, height = self._inspect(data)
        filename = uuid.uuid4().hex + FORMATS[kind]
        with self.lock:
            if len(self.for_order(user_id, order_id)) >= 4:
                fail("TOO_MANY_IMAGES", "每个订单最多关联 4 张凭证图片")
            directory.mkdir(parents=True, exist_ok=True)
            (directory / filename).write_bytes(data)
        return self.get(filename, user_id, order_id)[0]

    def for_order(self, user_id, order_id):
        directory = self._order_dir(user_id, order_id)
        with self.lock:
            files = sorted(p for p in directory.iterdir() if p.is_file()) if directory.exists() else []
            if len(files) > 4:
                fail("TOO_MANY_IMAGES", "每个订单最多 4 张图片，请整理后重试")
            return [self.get(path.name, user_id, order_id)[0] for path in files]

    def get(self, eid, user_id, order_id):
        directory = self._order_dir(user_id, order_id)
        if (not isinstance(eid, str) or not eid or Path(eid).name != eid
                or "/" in eid or "\\" in eid or ":" in eid
                or Path(eid).suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}):
            fail("EVIDENCE_NOT_FOUND", "图片凭证不存在或无权访问")
        path = (directory / eid).resolve()
        if path.parent != directory or not path.is_file():
            fail("EVIDENCE_NOT_FOUND", "图片凭证文件不可用")
        try:
            if path.stat().st_size > MAX_IMAGE_BYTES:
                fail("IMAGE_TOO_LARGE", "每张图片不能超过 8 MB")
            data = path.read_bytes()
        except OSError:
            fail("EVIDENCE_NOT_FOUND", "图片凭证文件不可用")
        _, width, height = self._inspect(data)
        import hashlib
        record = {"evidence_id": eid, "order_id": order_id, "user_id": user_id,
                  "width": width, "height": height, "sha256": hashlib.sha256(data).hexdigest()}
        return record, path
