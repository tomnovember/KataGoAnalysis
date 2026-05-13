"""盘面识别：在给定 BoardParams 下识别 19×19 棋子状态。

算法：
  1. 棋子识别（每交叉点）：环带投票（避开中心，因为中心可能被手数 NN / ▲ / 读秒
     / 鼠标方框覆盖）。环带 [0.25, 0.48] cell 半径，统计黑/白像素占比。
  2. last_move 标记识别：在已识别为棋子的格子里扫"反色像素 ratio ∈ (2%, 80%)"
     的 ROI（中心 ±0.22 cell）。同时覆盖野狐两种 marker（▲ 右下角 + 读秒数字）。
     光标白方块 hover ratio ≈ 100% 被上限挡掉。

next_color 不在本函数算（由 pipeline 从 last_move 反色推 / 粘性）。

公开接口：
  recognize_board(img, params) → (board, last_move)
"""
from __future__ import annotations

import logging
from typing import Optional

import numpy as np

from foxgo.core.types import BoardParams

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 像素分类阈值
# ---------------------------------------------------------------------------

# 黑像素：R/G/B 都 < 80
_BLACK_THR = 80
# 白像素：R/G/B 都 >= 150
# 为什么不严格 > 180：野狐白子是球面渲染，边缘有灰阴影；> 180 会漏掉边缘。
# 木色 B 通道 ~130 < 150 由 B 通道排除（实测空位木色 0% 被误算）。
_WHITE_THR = 150

# 棋子识别 ROI 半径占 cell 比例（不越邻居格）
_ROI_HALF_RATIO = 0.49

# 环带（基于棋子边缘投票，避开中心覆盖物）
# 棋子半径 ~0.45 cell。环带 [0.25, 0.48]：
#   - 内边界 0.25：避开中心（中心可能被手数 NN / ▲ / 读秒 / 鼠标方框覆盖）
#   - 外边界 0.48：刚好在棋子边缘内（不切到木色背景）
_RING_INNER_RATIO = 0.25
_RING_OUTER_RATIO = 0.48
_VOTE_THRESHOLD = 0.30   # 环带内某色占比 > 30% 且最多 → 该色

# last_move 标记识别
# 扫描区半径占 cell 比例。略小于光标方块半边 0.24，让光标 hover 时
# ROI 被完全覆盖 → ratio≈100% → 被上限挡。
_MARKER_HALF = 0.22
_MARKER_RATIO_LO = 0.02   # 普通棋子实测 ~0%，2% 留余量
_MARKER_RATIO_HI = 0.80   # 光标 ratio≈100%，留 20% 抗锯齿余量


def recognize_board(
    img: np.ndarray,
    params: BoardParams,
) -> tuple[np.ndarray, Optional[tuple[int, int]]]:
    """识别盘面。

    Returns:
        board:     (19,19) int8，0=空 / 1=黑 / 2=白
        last_move: (row, col) 或 None（marker 识别失败时由 pipeline 兜底）

    输入图像格式：BGR / BGRA，通道索引 0=B 1=G 2=R。
    """
    if img.ndim != 3 or img.shape[2] < 3:
        log.warning("[recog] 输入维度异常: shape=%s", img.shape)
        return np.zeros((19, 19), dtype=np.int8), None

    cs = params.cell_size
    ox = params.origin_x
    oy = params.origin_y
    h, w = img.shape[:2]

    # 棋盘区域：19 路 = 18 cell + 外扩 0.5 cell
    span = 18 * cs
    x0 = max(0, int(round(ox - 0.5 * cs)))
    y0 = max(0, int(round(oy - 0.5 * cs)))
    x1 = min(w, int(round(ox + span + 0.5 * cs)))
    y1 = min(h, int(round(oy + span + 0.5 * cs)))

    if x1 - x0 < 19 or y1 - y0 < 19:
        log.warning("[recog] 棋盘区域过小: (%d,%d)→(%d,%d)", x0, y0, x1, y1)
        return np.zeros((19, 19), dtype=np.int8), None

    board_area = img[y0:y1, x0:x1]
    B = board_area[:, :, 0]
    G = board_area[:, :, 1]
    R = board_area[:, :, 2]

    # 像素分类
    is_black_pix = (R < _BLACK_THR) & (G < _BLACK_THR) & (B < _BLACK_THR)
    is_white_pix = (R >= _WHITE_THR) & (G >= _WHITE_THR) & (B >= _WHITE_THR)

    # 19×19 环带投票
    board = np.zeros((19, 19), dtype=np.int8)
    half = max(1, int(round(_ROI_HALF_RATIO * cs)))
    ring_inner = max(1, int(round(_RING_INNER_RATIO * cs)))
    ring_outer = max(ring_inner + 1, int(round(_RING_OUTER_RATIO * cs)))

    # 预计算环带 mask（相对 ROI 中心 (half, half)）
    yy, xx = np.indices((2 * half, 2 * half))
    r_sq = (yy - half) ** 2 + (xx - half) ** 2
    ring_mask_full = (
        (r_sq >= ring_inner * ring_inner)
        & (r_sq <= ring_outer * ring_outer)
    )

    # 每个交叉点中心相对 board_area 左上的坐标
    cy_arr = (oy - y0) + np.arange(19) * cs
    cx_arr = (ox - x0) + np.arange(19) * cs
    area_h, area_w = board_area.shape[:2]

    for r in range(19):
        cy = int(round(cy_arr[r]))
        y_lo = max(0, cy - half)
        y_hi = min(area_h, cy + half)
        if y_hi - y_lo < 2:
            continue
        for c in range(19):
            cx = int(round(cx_arr[c]))
            x_lo = max(0, cx - half)
            x_hi = min(area_w, cx + half)
            if x_hi - x_lo < 2:
                continue

            roi_b = is_black_pix[y_lo:y_hi, x_lo:x_hi]
            roi_w = is_white_pix[y_lo:y_hi, x_lo:x_hi]

            # ring mask 切到 ROI 实际形状（边界 case）
            my_lo = y_lo - (cy - half)
            mx_lo = x_lo - (cx - half)
            ring = ring_mask_full[
                my_lo:my_lo + (y_hi - y_lo),
                mx_lo:mx_lo + (x_hi - x_lo),
            ]

            ring_n = int(ring.sum())
            if ring_n < 8:
                continue

            ring_b_pct = float((roi_b & ring).sum()) / ring_n
            ring_w_pct = float((roi_w & ring).sum()) / ring_n

            if ring_b_pct > _VOTE_THRESHOLD and ring_b_pct > ring_w_pct:
                board[r, c] = 1
            elif ring_w_pct > _VOTE_THRESHOLD and ring_w_pct > ring_b_pct:
                board[r, c] = 2

    # last_move 标记
    last_move = _detect_last_move_marker(img, params, board)

    log.info(
        "[recog] B=%d W=%d empty=%d ring=[%d,%d] ROI_half=%d last_move=%s",
        int((board == 1).sum()), int((board == 2).sum()),
        361 - int((board != 0).sum()),
        ring_inner, ring_outer, half, last_move,
    )
    return board, last_move


def _detect_last_move_marker(
    img: np.ndarray,
    params: BoardParams,
    board: np.ndarray,
) -> Optional[tuple[int, int]]:
    """在已识别棋子上找 lastmove 标记（▲ 或读秒数字）。

    判据：扫描区反色像素比例 ∈ (_MARKER_RATIO_LO, _MARKER_RATIO_HI)
      - 黑子上找白像素（▲/数字 是白色）
      - 白子上找黑像素（▲/数字 是黑色）

    多候选 → 取 ratio 最高。无候选 → None。
    """
    cs = params.cell_size
    ox = params.origin_x
    oy = params.origin_y
    h, w = img.shape[:2]

    half = max(2, int(round(_MARKER_HALF * cs)))

    candidates: list[tuple[int, int, float]] = []
    debug_top: list[tuple[int, int, float]] = []

    for pos in np.argwhere(board != 0):
        r, c = int(pos[0]), int(pos[1])
        cy = int(round(oy + r * cs))
        cx = int(round(ox + c * cs))

        y_lo = max(0, cy - half)
        y_hi = min(h, cy + half)
        x_lo = max(0, cx - half)
        x_hi = min(w, cx + half)
        if y_hi - y_lo < 4 or x_hi - x_lo < 4:
            continue
        roi = img[y_lo:y_hi, x_lo:x_hi]

        if board[r, c] == 1:   # 黑子，找白反色
            anti = ((roi[:, :, 0] > _WHITE_THR)
                    & (roi[:, :, 1] > _WHITE_THR)
                    & (roi[:, :, 2] > _WHITE_THR))
        else:                  # 白子，找黑反色
            anti = ((roi[:, :, 0] < _BLACK_THR)
                    & (roi[:, :, 1] < _BLACK_THR)
                    & (roi[:, :, 2] < _BLACK_THR))

        ratio = float(anti.mean())
        debug_top.append((r, c, ratio))
        if _MARKER_RATIO_LO < ratio < _MARKER_RATIO_HI:
            candidates.append((r, c, ratio))

    if not candidates:
        if len(debug_top) >= 3:
            debug_top.sort(key=lambda x: -x[2])
            log.info(
                "[marker] 未识别 (区间 %.2f<ratio<%.2f). top3: %s",
                _MARKER_RATIO_LO, _MARKER_RATIO_HI,
                ", ".join(f"({r},{c})={ratio:.3f}"
                          for r, c, ratio in debug_top[:3]),
            )
        return None

    candidates.sort(key=lambda x: -x[2])
    return (candidates[0][0], candidates[0][1])
