"""野狐右上角 "X子 提子 Y子" 数字 OCR。

定位策略：
  1. "提子"模板（_tizi.png 金黄色像素二值化）在棋盘右侧 UI 区做 matchTemplate
  2. "提子"左/右各 70px 内识别数字（connected components + 0-9 模板匹配）

野狐 UI 字体是位图（不随窗口缩放），所以 "提子" 模板跨分辨率精确匹配（实测分数 1.0）。

模板文件位置：resources/ocr_templates/{0..9, _tizi}.png
"""
from __future__ import annotations

import logging
from typing import Optional

import cv2
import numpy as np

from foxgo.core.types import BoardParams
from foxgo.paths import ocr_templates_dir

log = logging.getLogger(__name__)

# 走 paths helper：dev 模式和 PyInstaller 打包模式都返回正确位置
_TEMPLATE_DIR = ocr_templates_dir()


def _load_digit_templates() -> dict[str, np.ndarray]:
    """加载 0-9 数字模板。"""
    templates: dict[str, np.ndarray] = {}
    for d in range(10):
        path = _TEMPLATE_DIR / f"{d}.png"
        if not path.is_file():
            log.warning("[ocr] 数字模板缺失: %s", path)
            continue
        t = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if t is not None:
            templates[str(d)] = t
    if len(templates) < 10:
        log.warning("[ocr] 仅加载 %d/10 数字模板", len(templates))
    return templates


def _load_tizi_template() -> Optional[np.ndarray]:
    """加载 "提子" 二字模板。"""
    path = _TEMPLATE_DIR / "_tizi.png"
    if not path.is_file():
        log.warning("[ocr] '提子' 模板缺失: %s", path)
        return None
    return cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)


# 模块加载时一次性载入（线程安全：dict 只读）
_DIGIT_TEMPLATES: dict[str, np.ndarray] = _load_digit_templates()
_TIZI_TEMPLATE: Optional[np.ndarray] = _load_tizi_template()

# 阈值
_TIZI_MATCH_THRESHOLD = 0.7    # "提子" 模板匹配分（实测 ≈ 1.0）
_DIGIT_MATCH_THRESHOLD = 0.5   # 单数字字符匹配分（真数字 ≥ 0.85）


def extract_capture_counts(
    img: np.ndarray, board_params: BoardParams,
) -> Optional[tuple[int, int]]:
    """识别野狐右上角两个提子数字。

    返回 (black_captures, white_captures)。
    野狐 UI 左数字 = 白方提子（白方走子提走的黑子数）→ 映射到 white_captures，
    右数字 = 黑方提子 → black_captures。

    任何失败（找不到提子条、字符识别失败等） → None。
    "--" 占位（无提子）→ (0, 0)。
    """
    if not _DIGIT_TEMPLATES:
        return None
    anchor = _find_captures_anchor(img, board_params)
    if anchor is None:
        return None
    row_y, t_left, t_right = anchor

    left_str = _extract_digits_in_range(img, row_y, t_left - 70, t_left - 5)
    right_str = _extract_digits_in_range(img, row_y, t_right + 5, t_right + 70)
    if left_str is None or right_str is None:
        return None
    try:
        white_caps = int(left_str) if left_str else 0
        black_caps = int(right_str) if right_str else 0
    except ValueError:
        return None
    return black_caps, white_caps


def _find_captures_anchor(
    img: np.ndarray, board_params: BoardParams,
) -> Optional[tuple[int, int, int]]:
    """用 "提子" 模板在棋盘右侧 UI 区找精确位置。

    返回 (row_y, t_left, t_right)。
    搜索区限定在棋盘右侧 + 屏幕上半（避开下半的用户列表 + 聊天区）。
    """
    if _TIZI_TEMPLATE is None:
        return None
    H, W = img.shape[:2]
    cs = board_params.cell_size
    ox = board_params.origin_x
    board_right = int(ox + 18 * cs + 0.5 * cs)
    if board_right + 30 >= W:
        return None

    # 裁 ROI 而不是整图清零：matchTemplate 计算量按面积，省 5x
    ui_x0 = board_right + 10
    ui_y1 = H // 2
    ui_roi = img[:ui_y1, ui_x0:]

    Br = ui_roi[:, :, 0]
    Gr = ui_roi[:, :, 1]
    Rr = ui_roi[:, :, 2]
    orange = (
        (Rr > 200) & (Gr > 140) & (Gr < 220) & (Br < 130)
    ).astype(np.uint8) * 255

    th, tw = _TIZI_TEMPLATE.shape
    res = cv2.matchTemplate(orange, _TIZI_TEMPLATE, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    if max_val < _TIZI_MATCH_THRESHOLD:
        return None
    tx, ty = max_loc
    row_y = ty + th // 2
    t_left = tx + ui_x0
    t_right = tx + tw + ui_x0
    return row_y, t_left, t_right


def _extract_digits_in_range(
    img: np.ndarray, row_y: int, x_lo: int, x_hi: int,
) -> Optional[str]:
    """OCR 给定范围里的数字字符串。

    无字符 → ""（"--" 占位 / 0 提子）。
    识别失败（某字符匹配分太低）→ None。
    """
    H, W = img.shape[:2]
    y0 = max(0, row_y - 10)
    y1 = min(H, row_y + 10)
    x0 = max(0, x_lo)
    x1 = min(W, x_hi)
    if x1 - x0 < 3 or y1 - y0 < 6:
        return None
    roi = img[y0:y1, x0:x1]
    B = roi[:, :, 0]
    G = roi[:, :, 1]
    R = roi[:, :, 2]
    dm = ((R > 180) & (G > 180) & (B > 180)).astype(np.uint8)
    if dm.sum() < 3:
        return ""

    n, lab, st, _ = cv2.connectedComponentsWithStats(dm, 8)
    blobs: list[tuple[int, int, int, int, int]] = []
    for i in range(1, n):
        x, y, w, h, a = st[i]
        # 数字字符尺寸：h≈10-13, w≈3-9
        if not (8 <= h <= 14):
            continue
        if not (3 <= w <= 10):
            continue
        if a < 8:
            continue
        blobs.append((x, y, w, h, i))
    if not blobs:
        return ""

    blobs.sort(key=lambda b: b[0])
    result = ""
    for x, y, w, h, i in blobs:
        char_mask = (lab[y:y + h, x:x + w] == i).astype(np.uint8) * 255
        m = _match_digit(char_mask)
        if m is None:
            return None
        result += m[0]
    return result


def _match_digit(char_img: np.ndarray) -> Optional[tuple[str, float]]:
    """字符图 → (数字, 相似度)。匹配分 < 阈值返回 None。"""
    if not _DIGIT_TEMPLATES:
        return None
    best_digit: Optional[str] = None
    best_score = -1.0
    for digit, tpl in _DIGIT_TEMPLATES.items():
        resized = cv2.resize(
            char_img, (tpl.shape[1], tpl.shape[0]),
            interpolation=cv2.INTER_AREA,
        )
        res = cv2.matchTemplate(resized, tpl, cv2.TM_CCOEFF_NORMED)
        score = float(res[0, 0])
        if score > best_score:
            best_score = score
            best_digit = digit
    if best_digit is None or best_score < _DIGIT_MATCH_THRESHOLD:
        return None
    return best_digit, best_score
