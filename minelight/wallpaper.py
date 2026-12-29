"""自定义背景图（壁纸）：读用户选的图片，裁成目标区域、压暗、虚化，交给 Tk 显示。

Tk 自己只认得 PNG/GIF，而且没法缩放、没法压暗，所以这里借 Pillow 处理。
Pillow 只在真要用壁纸时才 import（本模块整体也是懒加载的），不影响启动速度。

对外只有一个 render()：给路径 + 目标像素尺寸 + 压暗/虚化强度，返回处理好的
PIL 图（再交给 launcher 转成 ImageTk.PhotoImage）；出错时返回 (None, 原因)。
"""

from __future__ import annotations

import os

# 设置页「选择图片」对话框里允许的扩展名
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif", ".tif", ".tiff")

# 压暗/虚化的取值范围（设置页滑块用同一套上下限）
DIM_MAX = 85
BLUR_MAX = 24


def pillow_ready() -> bool:
    try:
        import PIL  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def _load_image_module():
    try:
        from PIL import Image
    except Exception:  # noqa: BLE001
        return None
    return Image


def _cover(image, width: int, height: int):
    """等比放大到铺满目标尺寸，再居中裁掉多出来的部分（不拉伸变形）。"""
    from PIL import Image

    width = max(1, int(width))
    height = max(1, int(height))
    src_w, src_h = image.size
    if src_w <= 0 or src_h <= 0:
        return image.resize((width, height))
    scale = max(width / float(src_w), height / float(src_h))
    # 别把图放得过分大：超过 1 倍时按实际比例算，但也限制一个上限，省内存
    new_w = max(width, min(6000, int(round(src_w * scale))))
    new_h = max(height, min(6000, int(round(src_h * scale))))
    if (new_w, new_h) != image.size:
        image = image.resize((new_w, new_h), Image.LANCZOS)
    left = max(0, (new_w - width) // 2)
    top = max(0, (new_h - height) // 2)
    return image.crop((left, top, left + width, top + height))


def probe(path: str):
    """只检查「这张图能不能读」，用于选图时立刻给用户反馈。返回 (宽, 高) 或抛异常。"""
    Image = _load_image_module()
    if Image is None:
        raise RuntimeError("缺少 Pillow")
    with Image.open(os.path.abspath(path)) as image:
        return image.size


def render(path: str, width: int, height: int, dim: int = 38, blur: int = 6):
    """按目标像素尺寸生成处理好的壁纸。返回 (PIL.Image, None) 或 (None, 错误说明)。"""
    if not path:
        return None, "没有设置背景图"
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        return None, f"找不到图片文件：{abs_path}"
    Image = _load_image_module()
    if Image is None:
        return None, "这个版本没带 Pillow，读不了背景图（请重新打包）"
    try:
        image = Image.open(abs_path)
        image.load()
    except Exception as error:  # noqa: BLE001
        return None, f"读不了这张图片：{error}"
    try:
        image = image.convert("RGB")
        image = _cover(image, width, height)

        radius = int(blur or 0)
        radius = max(0, min(BLUR_MAX, radius))
        if radius:
            from PIL import ImageFilter
            # 滑块值 ×0.5：24 的滑块大约等于 12px 半径，虚化得比较明显但不糊成一片
            image = image.filter(ImageFilter.GaussianBlur(radius * 0.5))

        strength = int(dim or 0)
        strength = max(0, min(DIM_MAX, strength))
        if strength:
            black = Image.new("RGB", image.size, (0, 0, 0))
            # 用 blend 而不是调亮度：整幅图均匀盖一层黑，暗部细节不会先被压死
            image = Image.blend(image, black, strength / 100.0)
    except Exception as error:  # noqa: BLE001
        return None, f"处理图片出错：{error}"
    return image, None
