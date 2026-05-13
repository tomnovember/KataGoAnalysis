"""棋盘定位：纯函数，无状态。

两条互补路径：
  1. 网格线法 _locate_by_grid_structure —— 空盘 / 少棋子时网格清晰
  2. 棋子位置法 _locate_by_stone_positions —— 满盘时棋子多到能反推

最后两道验证：几何 _validate + 语义 _sanity_check_board。

公开接口：
  locate_board(img) → BoardParams | None
"""
from __future__ import annotations

import bisect
import logging
from typing import Optional

import cv2
import numpy as np

from foxgo.core.constants import (
    BOARD_SIZE, MIN_BOARD_SPAN_PX, MIN_BOARD_SPAN_RATIO,
)
from foxgo.core.types import BoardParams
from foxgo.recognition.recognizer import recognize_board

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 网格结构定位
# ---------------------------------------------------------------------------

# 棋盘格子尺寸合理范围（像素）
_CELL_MIN = 15
_CELL_MAX = 100

# 19 等距子集匹配阈值：≥ 此值才接受
# 满盘后期（200+ 手）竖向线大量被棋子打断，实测某轴可能只剩 13 条；
# 降到 12 留一档冗余。配合 cell_x ≈ cell_y 5% 校验 + _validate 几何校验，
# 假阳性风险可控。
_MIN_GRID_MATCHES = 12

# 棋子粗筛像素阈值（用于 _locate_by_stone_positions，要严格分类避免混入背景）
_STONE_BLACK_THR = 80
_STONE_WHITE_THR = 180


def _boundary_darkness(
    gray: np.ndarray, origin: float, cell: float, axis: str,
) -> int:
    """返回候选 grid "紧邻外侧" 的暗像素数。

    真棋盘 origin 外侧应是木色 padding（dark 计数低）；
    若是 UI 深色块，dark 计数高 → 说明 origin 把 UI 边线吞进网格。
    """
    h, w = gray.shape[:2]
    padding = max(3, int(cell * 0.15))
    above = int(round(origin - padding))
    below = int(round(origin + 18 * cell + padding))
    total = 0
    if axis == "h":
        if 0 <= above < h:
            total += int(np.sum(gray[above, :] < 100))
        if 0 <= below < h:
            total += int(np.sum(gray[below, :] < 100))
    else:
        if 0 <= above < w:
            total += int(np.sum(gray[:, above] < 100))
        if 0 <= below < w:
            total += int(np.sum(gray[:, below] < 100))
    return total


def _find_best_origin_for_cell(
    sorted_vals: list[float], cell: float, image_dim: int,
    gray: Optional[np.ndarray] = None, axis: str = "h",
) -> tuple[int, Optional[float]]:
    """给定 cell，扫所有可能 origin，返回 (best_matches, best_origin)。

    Ties 时按 边界暗度低 → 中间 origin 排序。
    """
    n = len(sorted_vals)
    tolerance = cell * 0.2
    candidates: list[tuple[int, int, float]] = []

    for v in sorted_vals:
        for k0 in range(19):
            origin = v - k0 * cell
            if origin < -tolerance:
                continue
            if origin + 18 * cell > image_dim + tolerance:
                continue

            matches = 0
            for k in range(19):
                expected = origin + k * cell
                pos = bisect.bisect_left(sorted_vals, expected)
                if (pos < n
                        and abs(sorted_vals[pos] - expected) < tolerance):
                    matches += 1
                elif (pos > 0
                        and abs(sorted_vals[pos - 1] - expected) < tolerance):
                    matches += 1

            boundary_dark = (
                _boundary_darkness(gray, origin, cell, axis)
                if gray is not None else 0
            )
            candidates.append((matches, -boundary_dark, origin))

    if not candidates:
        return 0, None
    candidates.sort(reverse=True)
    return candidates[0][0], candidates[0][2]


def _find_19_grid(
    values: list[float], image_dim: int,
    gray: Optional[np.ndarray] = None, axis: str = "h",
) -> Optional[list[float]]:
    """从候选位置找最佳 19 等距子集。

    Step 1：枚举 pairwise 差值/N 作为 cell 候选，1px 滑窗找所有 cluster。
            真 cell 对应的 cluster 票数最多。子谐波（cell/2 cell/3）也会有
            较多票，所以不能只信 Top-1。
    Step 2：Top-K cell 候选每个都跑 origin 搜索，取整体最优。
            子谐波在 Step 2 必败：cell=20 时 19 条 expected 只能命中真 cell=40
            网格的 10 条。
    Step 3：matches ≥ _MIN_GRID_MATCHES 才接受。
    """
    sorted_vals = sorted(values)
    n = len(sorted_vals)
    if n < 5:
        return None

    # Step 1: cell 候选
    cell_candidates: list[float] = []
    for i in range(n):
        for j in range(i + 1, n):
            d = sorted_vals[j] - sorted_vals[i]
            for N in range(1, 19):
                cell = d / N
                if _CELL_MIN <= cell <= _CELL_MAX:
                    cell_candidates.append(cell)

    if not cell_candidates:
        return None

    cell_candidates.sort()
    clusters: list[tuple[int, float]] = []
    i = 0
    while i < len(cell_candidates):
        j = i
        while (j < len(cell_candidates)
                and cell_candidates[j] - cell_candidates[i] <= 1.0):
            j += 1
        if j - i >= 10:
            mid = (i + j - 1) // 2
            clusters.append((j - i, cell_candidates[mid]))
        i = j

    if not clusters:
        return None

    # Step 2: Top-K cell 各试一遍 origin
    clusters.sort(key=lambda x: -x[0])
    overall_best_matches = 0
    overall_best_cell: Optional[float] = None
    overall_best_origin: Optional[float] = None

    for _count, cell in clusters[:10]:
        matches, origin = _find_best_origin_for_cell(
            sorted_vals, cell, image_dim, gray=gray, axis=axis,
        )
        if matches > overall_best_matches:
            overall_best_matches = matches
            overall_best_cell = cell
            overall_best_origin = origin

    if (overall_best_matches < _MIN_GRID_MATCHES
            or overall_best_cell is None
            or overall_best_origin is None):
        return None

    return [
        overall_best_origin + k * overall_best_cell for k in range(19)
    ]


def _detect_axis_aligned_lines(
    gray: np.ndarray, axis: str,
) -> list[float]:
    """直接用颜色分类找网格线位置（形态学 + 投影，非 Canny/Hough）。

    棋盘线是黑色（gray<100）+ 木纹背景（gray>150），灰度差 50+ 直接分。
    流程：
      1. 黑像素 mask = (gray < 100)
      2. 横向 opening (15×1) 保留长横向结构 + 大块（棋子）
      3. 竖向 opening (1×15) 保留长竖向结构 + 大块（棋子）
      4. 纯横线 = 横向 AND NOT 竖向 → 棋子被减掉（两方向都过）
      5. 每行像素数投影 → 强峰值在网格线
      6. 找投影连续高值区间，加权取中心
    """
    h, w = gray.shape[:2]
    dark = (gray < 100).astype(np.uint8)

    kernel_h = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 1))
    kernel_v = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 15))
    h_ext = cv2.morphologyEx(dark, cv2.MORPH_OPEN, kernel_h)
    v_ext = cv2.morphologyEx(dark, cv2.MORPH_OPEN, kernel_v)

    if axis == "h":
        line_only = (h_ext > 0) & (v_ext == 0)
        proj = line_only.sum(axis=1).astype(np.float32)
    else:
        line_only = (v_ext > 0) & (h_ext == 0)
        proj = line_only.sum(axis=0).astype(np.float32)

    if proj.max() <= 0:
        return []

    # 阈值：max 值 30% 或绝对 30 像素，取严格者
    peak_thr = max(30.0, proj.max() * 0.30)

    n = len(proj)
    above = proj > peak_thr
    positions: list[float] = []
    i = 0
    while i < n:
        if above[i]:
            run_start = i
            while i < n and above[i]:
                i += 1
            run_end = i - 1
            seg = proj[run_start:run_end + 1]
            offsets = np.arange(run_start, run_end + 1)
            center = float(np.sum(offsets * seg) / np.sum(seg))
            positions.append(center)
        else:
            i += 1
    return positions


def _locate_by_grid_structure(img: np.ndarray) -> Optional[BoardParams]:
    """通过 19×19 网格结构定位棋盘。"""
    h, w = img.shape[:2]
    if img.shape[2] == 4:
        img = img[:, :, :3]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    h_ys = _detect_axis_aligned_lines(gray, "h")
    v_xs = _detect_axis_aligned_lines(gray, "v")
    if len(h_ys) < 5 or len(v_xs) < 5:
        log.debug("[locate] 候选线不足 (h=%d v=%d)", len(h_ys), len(v_xs))
        return None

    h_grid = _find_19_grid(h_ys, h, gray=gray, axis="h")
    v_grid = _find_19_grid(v_xs, w, gray=gray, axis="v")
    if h_grid is None or v_grid is None:
        log.debug(
            "[locate] 19 等距子集未找到 (h=%s v=%s)",
            "ok" if h_grid else "fail", "ok" if v_grid else "fail",
        )
        return None

    cell_y = (h_grid[18] - h_grid[0]) / 18.0
    cell_x = (v_grid[18] - v_grid[0]) / 18.0
    if abs(cell_x - cell_y) / max(cell_x, cell_y) > 0.05:
        log.debug("[locate] cell_x=%.1f cell_y=%.1f 差距 >5%%", cell_x, cell_y)
        return None

    cell_size = (cell_x + cell_y) / 2.0
    log.info(
        "[locate] 网格定位: origin=(%.1f, %.1f) cell=%.1f",
        v_grid[0], h_grid[0], cell_size,
    )
    return BoardParams(
        origin_x=int(round(v_grid[0])),
        origin_y=int(round(h_grid[0])),
        cell_size=cell_size,
    )


# ---------------------------------------------------------------------------
# 棋子位置定位
# ---------------------------------------------------------------------------

def _find_board_roi(img: np.ndarray) -> Optional[tuple[int, int, int, int]]:
    """识别棋盘边界 ROI：木色最大连通块的 bbox。

    PrintWindow 抓的是整个野狐窗口，棋盘四周是 UI。
    木色判据 (R>140, B<200, R-B>30) 闭运算 25×25 后整盘连成最大木色块。
    UI 元素木色覆盖率几乎 0，不会形成大连通块。

    返回 (x0, y0, x1, y1) 半开区间。失败 None。
    """
    if img.ndim != 3 or img.shape[2] < 3:
        return None
    B = img[:, :, 0].astype(np.int16)
    R = img[:, :, 2].astype(np.int16)
    wood = ((R > 140) & (B < 200) & ((R - B) > 30)).astype(np.uint8) * 255
    if wood.sum() < 10000:
        return None
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 25))
    closed = cv2.morphologyEx(wood, cv2.MORPH_CLOSE, kernel)
    n_lab, _lab, stats, _ = cv2.connectedComponentsWithStats(closed, 8)
    if n_lab <= 1:
        return None
    i_max = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x = int(stats[i_max, cv2.CC_STAT_LEFT])
    y = int(stats[i_max, cv2.CC_STAT_TOP])
    bw = int(stats[i_max, cv2.CC_STAT_WIDTH])
    bh = int(stats[i_max, cv2.CC_STAT_HEIGHT])
    aspect = bw / max(bh, 1)
    if aspect < 0.7 or aspect > 1.4:
        return None
    if bw < 200 or bh < 200:
        return None
    return x, y, x + bw, y + bh


def _locate_by_stone_positions(img: np.ndarray) -> Optional[BoardParams]:
    """棋子位置法：满盘网格线被遮挡时用棋子反推 19×19 网格。"""
    roi_box = _find_board_roi(img)
    if roi_box is None:
        log.debug("[locate-stone] 找不到棋盘 ROI")
        return None
    x0, y0, x1, y1 = roi_box
    pad = 60
    rx0 = max(0, x0 - pad)
    ry0 = max(0, y0 - pad)
    rx1 = min(img.shape[1], x1 + pad)
    ry1 = min(img.shape[0], y1 + pad)
    sub = img[ry0:ry1, rx0:rx1]
    if sub.shape[2] == 4:
        sub = sub[:, :, :3]
    h_sub, w_sub = sub.shape[:2]

    B, G, R = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    is_b = ((R < _STONE_BLACK_THR) & (G < _STONE_BLACK_THR)
            & (B < _STONE_BLACK_THR))
    is_w = ((R > _STONE_WHITE_THR) & (G > _STONE_WHITE_THR)
            & (B > _STONE_WHITE_THR))
    mask = (is_b | is_w).astype(np.uint8)
    if mask.sum() < 500:
        return None

    # 椭圆腐蚀 9×9 切断相邻棋子粘连
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    mask_eroded = cv2.erode(mask, kernel)
    n_lab, _lab, stats, centroids = cv2.connectedComponentsWithStats(
        mask_eroded, 8,
    )

    xs: list[float] = []
    ys: list[float] = []
    for i in range(1, n_lab):
        a = int(stats[i, cv2.CC_STAT_AREA])
        bw = int(stats[i, cv2.CC_STAT_WIDTH])
        bh = int(stats[i, cv2.CC_STAT_HEIGHT])
        if a < 5 or a > 3000:
            continue
        if bw < 3 or bh < 3:
            continue
        ratio = bw / max(bh, 1)
        if ratio < 0.5 or ratio > 2.0:
            continue
        xs.append(float(centroids[i, 0]))
        ys.append(float(centroids[i, 1]))

    if len(xs) < BOARD_SIZE or len(ys) < BOARD_SIZE:
        log.debug("[locate-stone] ROI 内 centroid 不足: %d", len(xs))
        return None

    h_grid = _find_19_grid(ys, h_sub, gray=None, axis="h")
    v_grid = _find_19_grid(xs, w_sub, gray=None, axis="v")
    if h_grid is None or v_grid is None:
        log.debug("[locate-stone] _find_19_grid 失败")
        return None

    cell_y = (h_grid[18] - h_grid[0]) / 18.0
    cell_x = (v_grid[18] - v_grid[0]) / 18.0
    if abs(cell_x - cell_y) / max(cell_x, cell_y) > 0.05:
        return None
    cell = (cell_x + cell_y) / 2.0

    origin_x = v_grid[0] + rx0
    origin_y = h_grid[0] + ry0
    log.info(
        "[locate-stone] 棋子定位: origin=(%.1f, %.1f) cell=%.1f (%d 颗棋子)",
        origin_x, origin_y, cell, len(xs),
    )
    return BoardParams(
        origin_x=int(round(origin_x)),
        origin_y=int(round(origin_y)),
        cell_size=cell,
    )


# ---------------------------------------------------------------------------
# 验证
# ---------------------------------------------------------------------------

def _validate(params: BoardParams, img: np.ndarray) -> Optional[BoardParams]:
    """几何验证（^P7）。

    1. 18 格跨度 ≥ MIN_BOARD_SPAN_PX 且 ≥ 长边 × MIN_BOARD_SPAN_RATIO
    2. 棋盘边界不超出图像 cell_size
    """
    img_h, img_w = img.shape[:2]
    span = params.cell_size * 18

    min_span = max(MIN_BOARD_SPAN_PX, max(img_w, img_h) * MIN_BOARD_SPAN_RATIO)
    if span < min_span:
        log.warning(
            "[validate] 失败: span=%.0fpx < min_span=%.0fpx (cell=%.1f, img=%dx%d)",
            span, min_span, params.cell_size, img_w, img_h,
        )
        return None

    right_edge = params.origin_x + span
    bottom_edge = params.origin_y + span
    cell = params.cell_size
    if (params.origin_x < -cell or params.origin_y < -cell
            or right_edge > img_w + cell or bottom_edge > img_h + cell):
        log.warning(
            "[validate] 失败: origin=(%.1f,%.1f) span=%.0f img=(%dx%d)",
            params.origin_x, params.origin_y, span, img_w, img_h,
        )
        return None

    return params


def _sanity_check_board(img: np.ndarray, params: BoardParams) -> bool:
    """语义校验：跑一遍 recognize_board，拒绝实际围棋几乎不可能的模式。

    边界行 / 列出现 19 颗同色 → UI 误识别强信号。
    挡掉所有"origin 偏 1 cell 进 UI 区"的失败模式。
    """
    try:
        board, _ = recognize_board(img, params)
    except Exception as e:
        log.warning("[sanity] recognize_board 抛异常: %s", e)
        return False

    for r in (0, 18):
        b = int((board[r] == 1).sum())
        w = int((board[r] == 2).sum())
        if b >= 19 or w >= 19:
            log.warning(
                "[sanity] 拒绝：边界行 r=%d 有 %d 黑 %d 白", r, b, w,
            )
            return False
    for c in (0, 18):
        b = int((board[:, c] == 1).sum())
        w = int((board[:, c] == 2).sum())
        if b >= 19 or w >= 19:
            log.warning(
                "[sanity] 拒绝：边界列 c=%d 有 %d 黑 %d 白", c, b, w,
            )
            return False
    return True


# ---------------------------------------------------------------------------
# 主公开 API
# ---------------------------------------------------------------------------

def locate_board(img: np.ndarray) -> Optional[BoardParams]:
    """从截图定位棋盘。成功返回 BoardParams，失败 None。

    流程：网格线法 → 失败再棋子位置法 → 几何 _validate → 语义 _sanity_check。
    """
    params = _locate_by_grid_structure(img)
    if params is None:
        params = _locate_by_stone_positions(img)

    if params is not None:
        params = _validate(params, img)
    if params is not None and not _sanity_check_board(img, params):
        params = None

    if params is None:
        log.warning("[locate] 定位失败（网格 + 棋子 / 语义校验均未过）")
    return params
