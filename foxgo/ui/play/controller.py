"""PlayController：对弈业务协调（MVC 中的 Controller）。

职责：
  - 持有 PlayEngine（GTP）+ GameState（数据）
  - 把 UI 事件（落子 / 悔棋 / 认输 / PDA / SGF）翻译成 engine + state 操作
  - 把 engine 异步事件翻译成 UI 信号

UI 层只订阅本类信号，不直接调 engine 或 state。
"""
from __future__ import annotations

import logging
import time
from typing import Optional

import numpy as np
from PyQt6.QtCore import QObject, QTimer, pyqtSignal, pyqtSlot

from foxgo.core.constants import AGGRESSIVE_PDA_DEFAULT_LEVEL
from foxgo.core.coords import (
    board_to_initial_stones, katago_to_rowcol, rowcol_to_katago,
)
from foxgo.core.sgf import build_game_sgf, parse_sgf
from foxgo.core.types import KatagoState
from foxgo.engine.play import PlayEngine
from foxgo.ui.play.settings import (
    HUMAN, KATAGO, MODE_AGGRESSIVE, MODE_DEFAULT, PlaySettings,
)
from foxgo.ui.play.state import (
    GameState, ILLEGAL_OCCUPIED, LEGAL,
)

log = logging.getLogger(__name__)


# game_ended 的 reason 取值
END_KATAGO_RESIGN = "katago_resign"
END_USER_RESIGN = "user_resign"
END_DOUBLE_PASS = "double_pass"
END_ENGINE_DIED = "engine_died"
END_INTERNAL_ERROR = "internal_error"


class PlayController(QObject):
    """对弈业务协调器。"""

    # ------ 对外信号（UI 订阅）------

    engine_state_changed = pyqtSignal(str)
    game_started = pyqtSignal(object, str, str, str, int, str, str)
    # (初始盘, next_color, black_player, white_player, handicap_n,
    #  rules, handicap_key)

    board_updated = pyqtSignal(object, object, int, str)
    # (board, last_move_pos | None, move_count, next_color)

    katago_thinking = pyqtSignal(float)
    katago_moved = pyqtSignal(str, float)
    game_ended = pyqtSignal(str, str)
    move_reverted = pyqtSignal(str)

    # 盘面变化通知（给 sidebar 显示 + 触发分析 KatagoEngine 用）
    # AppController 在 enter_play_mode 时 connect
    board_for_analysis = pyqtSignal(object, str, object, int, int)
    # (board, next_color, last_move_pos, b_caps, w_caps)

    score_calculated = pyqtSignal(bool, str)   # (ok, "B+5.5" / "W+12.5" / "0")

    # ------------------------------------------------------------------
    # 构造
    # ------------------------------------------------------------------

    def __init__(
        self, engine: PlayEngine, parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._engine = engine
        self._state: Optional[GameState] = None

        # 防竞态：每次 _request_katago_move 时 ++gen 并把 gen 当 token 发给 engine。
        # KataGo 回应原样回传 token，主线程比对 token == expecting 判过期。
        # 单字段防重不够（每次 _request 都会覆盖 expecting，跨 invalidate 失效）——
        # 必须让响应自带 token。
        self._gen: int = 0
        self._expecting_genmove_for_gen: int = -1

        self._katago_think_start: float = 0.0

        # 运行时可调参数（独立于 settings 快照）
        self._think_time_s: float = 10.0
        self._move_delay_s: float = 3.0
        self._black_player: str = HUMAN
        self._white_player: str = HUMAN

        # 每方出招模式 + 激进档（仅该方 KataGo 且 aggressive 时用）
        self._black_mode: str = MODE_DEFAULT
        self._white_mode: str = MODE_DEFAULT
        self._black_pda_level: int = AGGRESSIVE_PDA_DEFAULT_LEVEL
        self._white_pda_level: int = AGGRESSIVE_PDA_DEFAULT_LEVEL

        # 自对弈延迟（单次触发，防累积）
        self._self_play_timer = QTimer(self)
        self._self_play_timer.setSingleShot(True)
        self._self_play_timer.timeout.connect(self._request_katago_move)

        # 导航：None = 末尾（实时），int = 历史第 idx 步
        self._nav_idx: Optional[int] = None

        # sidebar 探索状态：True 时 emit 不发 board_for_analysis 防冲掉
        self._sidebar_exploring: bool = False

        self._wire_engine_signals()

    def _wire_engine_signals(self) -> None:
        self._engine.state_changed.connect(self._on_engine_state)
        self._engine.move_generated.connect(self._on_katago_move)
        self._engine.command_failed.connect(self._on_command_failed)
        self._engine.process_died.connect(self._on_engine_died)

    def disconnect_engine_signals(self) -> None:
        """关闭前断 engine→controller 信号，避免回调到已销毁 controller。

        注意：本方法不断 controller 自己的出向信号（board_for_analysis 等）。
        那些由 AppController 在 enter_play_mode 时 connect，由 controller
        销毁时 Qt 自动清理。
        """
        for sig, slot in (
            (self._engine.state_changed, self._on_engine_state),
            (self._engine.move_generated, self._on_katago_move),
            (self._engine.command_failed, self._on_command_failed),
            (self._engine.process_died, self._on_engine_died),
        ):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass

    # ------------------------------------------------------------------
    # 对外 API（UI → controller）
    # ------------------------------------------------------------------

    def is_engine_ready(self) -> bool:
        return self._engine.is_ready()

    def has_active_game(self) -> bool:
        return self._state is not None and not self._state.is_game_over

    def is_user_turn(self) -> bool:
        if not self.has_active_game():
            return False
        return self._player_of(self._state.next_color) == HUMAN

    def is_katago_turn(self) -> bool:
        if not self.has_active_game():
            return False
        return self._player_of(self._state.next_color) == KATAGO

    def is_self_play(self) -> bool:
        return self._black_player == KATAGO and self._white_player == KATAGO

    def is_pure_record(self) -> bool:
        return self._black_player == HUMAN and self._white_player == HUMAN

    def get_players(self) -> tuple[str, str]:
        return (self._black_player, self._white_player)

    def update_players(self, black_player: str, white_player: str) -> None:
        """运行时切棋手类型。若切完轮次方变 KataGo → 立刻请求出招。"""
        if black_player not in (HUMAN, KATAGO):
            raise ValueError(f"非法 black_player: {black_player!r}")
        if white_player not in (HUMAN, KATAGO):
            raise ValueError(f"非法 white_player: {white_player!r}")
        old = (self._black_player, self._white_player)
        self._black_player = black_player
        self._white_player = white_player
        log.info(
            "[play_controller] update_players: %s → (B=%s W=%s)",
            old, black_player, white_player,
        )
        if (self.has_active_game()
                and self.is_katago_turn()
                and self._expecting_genmove_for_gen < 0):
            self._request_katago_move()

    def update_modes(
        self,
        black_mode: str, white_mode: str,
        black_pda_level: int, white_pda_level: int,
    ) -> None:
        """运行时改每方出招模式 + 激进档。轮到 KataGo 且空闲则按新模式重请。"""
        for label, m in (("black_mode", black_mode), ("white_mode", white_mode)):
            if m not in (MODE_DEFAULT, MODE_AGGRESSIVE):
                raise ValueError(f"非法 {label}: {m!r}")
        self._black_mode = black_mode
        self._white_mode = white_mode
        self._black_pda_level = black_pda_level
        self._white_pda_level = white_pda_level
        log.info(
            "[play_controller] update_modes: B=%s(pda%d) W=%s(pda%d)",
            black_mode, black_pda_level, white_mode, white_pda_level,
        )
        if (self.has_active_game()
                and self.is_katago_turn()
                and self._expecting_genmove_for_gen < 0):
            self._request_katago_move()

    def get_modes(self) -> tuple[str, str, int, int]:
        """(black_mode, white_mode, black_pda_level, white_pda_level)
        —— 供 UI 开局/加载后同步。"""
        return (
            self._black_mode, self._white_mode,
            self._black_pda_level, self._white_pda_level,
        )

    def _mode_of(self, color: str) -> str:
        return self._black_mode if color == "B" else self._white_mode

    def _pda_of(self, color: str) -> float:
        """该方出招 PDA：默认=0，激进=档位值。"""
        if self._mode_of(color) != MODE_AGGRESSIVE:
            return 0.0
        return float(
            self._black_pda_level if color == "B" else self._white_pda_level
        )

    def new_game(self, settings: PlaySettings) -> bool:
        """开新对局。engine 未 ready 返回 False。"""
        if not self._engine.is_ready():
            log.warning("[play_controller] new_game 拒绝：engine 未 ready")
            return False

        log.info(
            "[play_controller] new_game: rules=%s handicap=%s komi=%g 黑=%s 白=%s",
            settings.rules, settings.handicap_key, settings.komi,
            settings.black_player, settings.white_player,
        )

        self._self_play_timer.stop()
        self._invalidate_pending_genmove()
        self._nav_idx = None
        self._sidebar_exploring = False
        self._state = GameState(settings)
        self._think_time_s = settings.think_time_s
        self._move_delay_s = settings.move_delay_s
        self._black_player = settings.black_player
        self._white_player = settings.white_player
        self._black_mode = settings.black_mode
        self._white_mode = settings.white_mode
        self._black_pda_level = settings.black_pda_level
        self._white_pda_level = settings.white_pda_level

        self._engine.new_game(
            handicap_stones=board_to_initial_stones(settings.initial_board),
            komi=settings.komi,
            rules=settings.rules,
        )

        self.game_started.emit(
            self._state.board, self._state.next_color,
            settings.black_player, settings.white_player,
            settings.handicap_n, settings.rules, settings.handicap_key,
        )
        self._emit_board_updated()

        if self.is_katago_turn():
            self._request_katago_move()
        return True

    def user_play(self, row: int, col: int) -> str:
        """用户落子。返回 LEGAL / ILLEGAL_*。

        nav 中间落子自动回末尾。
        """
        if not self.has_active_game():
            return ILLEGAL_OCCUPIED
        if not self.is_user_turn():
            return ILLEGAL_OCCUPIED
        if self._nav_idx is not None:
            self._nav_idx = None

        color = self._state.next_color
        color_val = 1 if color == "B" else 2
        legality, _ = self._state.check_legality(row, col, color_val)
        if legality != LEGAL:
            return legality

        ok, _ = self._state.apply_move(color, row, col)
        if not ok:
            log.error(
                "[play_controller] user_play: apply_move 失败"
                "（check_legality 已通过）— 内部矛盾",
            )
            self._state.end_game(END_INTERNAL_ERROR)
            self.game_ended.emit(
                END_INTERNAL_ERROR, "内部错误：盘面状态不一致，本局中止。",
            )
            return ILLEGAL_OCCUPIED

        self._engine.play_user_move(color, rowcol_to_katago(row, col))
        self._emit_board_updated()

        if self.has_active_game() and self.is_katago_turn():
            self._request_katago_move()
        return LEGAL

    def user_pass(self) -> bool:
        """用户停一手。"""
        if not self.has_active_game() or not self.is_user_turn():
            return False
        if self._nav_idx is not None:
            self._nav_idx = None
        color = self._state.next_color
        self._state.apply_pass(color)
        self._engine.play_user_move(color, "pass")
        self._emit_board_updated()
        if self._state.is_double_pass():
            self._end_with_double_pass()
            return True
        if self.has_active_game() and self.is_katago_turn():
            self._request_katago_move()
        return True

    def undo(self, n: Optional[int] = None) -> bool:
        """悔棋。n 不传则按模式默认：纯打谱 1 手，含 KataGo 2 手。

        KataGo 思考中拒绝；自对弈中允许（停定时器）。
        """
        if not self.has_active_game():
            return False
        if n is None:
            n = 1 if self.is_pure_record() else 2
        if self._state.move_count < n:
            return False
        if self.is_katago_turn() and not self.is_self_play():
            log.info("[play_controller] 悔棋拒绝：KataGo 思考中")
            return False
        self._self_play_timer.stop()
        self._nav_idx = None

        self._invalidate_pending_genmove()
        actual = self._state.undo(n)
        if actual > 0:
            self._engine.request_undo(actual)
        self._emit_board_updated()
        return True

    def resign(self) -> None:
        if not self.has_active_game():
            return
        self._self_play_timer.stop()
        self._invalidate_pending_genmove()
        self._state.end_game(END_USER_RESIGN)
        self.game_ended.emit(END_USER_RESIGN, "已认输，本局结束。")

    def calculate_score(self) -> bool:
        if self._state is None or not self._engine.is_ready():
            return False
        log.info("[play_controller] calculate_score 请求中...")

        def cb(ok: bool, body: str) -> None:
            self.score_calculated.emit(ok, body.strip() if body else "")

        self._engine.request_final_score(callback=cb)
        return True

    def set_think_time(self, seconds: float) -> None:
        self._think_time_s = max(0.5, float(seconds))
        log.info("[play_controller] think_time → %.1fs", self._think_time_s)

    def set_move_delay(self, seconds: float) -> None:
        self._move_delay_s = max(0.0, float(seconds))
        log.info("[play_controller] move_delay → %.1fs", self._move_delay_s)

    # ------------------------------------------------------------------
    # 导航
    # ------------------------------------------------------------------

    def _current_nav_idx(self) -> int:
        if self._state is None:
            return 0
        return (self._state.move_count
                if self._nav_idx is None else self._nav_idx)

    def nav_back(self) -> bool:
        if self._state is None:
            return False
        cur = self._current_nav_idx()
        if cur <= 0:
            return False
        self._nav_idx = cur - 1
        self._emit_nav_board()
        return True

    def nav_forward(self) -> bool:
        if self._state is None:
            return False
        cur = self._current_nav_idx()
        end = self._state.move_count
        if cur >= end:
            return False
        new_idx = cur + 1
        self._nav_idx = None if new_idx >= end else new_idx
        self._emit_nav_board()
        return True

    def _emit_nav_board(self) -> None:
        if self._state is None:
            return
        idx = self._current_nav_idx()
        nav_board, last_pos, next_color = self._state.board_at(idx)
        self.board_updated.emit(nav_board, last_pos, idx, next_color)
        b_caps, w_caps = self._state.total_captures
        self.board_for_analysis.emit(
            nav_board, next_color, last_pos, b_caps, w_caps,
        )

    # ------------------------------------------------------------------
    # 探索状态（sidebar 摆变化时不冲掉分析）
    # ------------------------------------------------------------------

    def set_sidebar_exploring(self, on: bool) -> None:
        if self._sidebar_exploring == on:
            return
        self._sidebar_exploring = on
        log.info("[play_controller] sidebar_exploring → %s", on)

    def refresh_sidebar_to_real_board(self) -> None:
        """F5 重定位时同步 sidebar 到真实对局盘面。"""
        self._sidebar_exploring = False
        self._emit_board_updated()

    # ------------------------------------------------------------------
    # SGF
    # ------------------------------------------------------------------

    def load_sgf(self, sgf_text: str) -> bool:
        """加载 SGF。默认双 human，用户随后可改棋手 + 应用。"""
        if not self._engine.is_ready():
            log.warning("[play_controller] load_sgf 拒绝：engine 未 ready")
            return False
        try:
            parsed = parse_sgf(sgf_text)
        except Exception as e:
            log.error("[play_controller] SGF 解析失败: %s", e)
            return False

        if parsed.handicap_n >= 2:
            handicap_key = f"h{parsed.handicap_n}"
        elif parsed.komi == 0.0:
            handicap_key = "rangxian"
        else:
            handicap_key = "free"

        rules = parsed.rules if parsed.rules in ("chinese", "japanese", "ing") else "chinese"
        try:
            settings = PlaySettings.from_ui(
                handicap_key=handicap_key,
                komi=parsed.komi,
                rules=rules,
                black_player=HUMAN,
                white_player=HUMAN,
                think_time_s=self._think_time_s,
                move_delay_s=self._move_delay_s,
            )
        except ValueError as e:
            log.error("[play_controller] SGF 重建 settings 失败: %s", e)
            return False

        log.info(
            "[play_controller] load_sgf: handicap=%d komi=%g moves=%d",
            parsed.handicap_n, parsed.komi, len(parsed.moves),
        )

        self.new_game(settings)

        for color, move_str in parsed.moves:
            if move_str == "pass":
                self._state.apply_pass(color)
                self._engine.play_user_move(color, "pass")
                continue
            rc = katago_to_rowcol(move_str)
            if rc is None:
                continue
            r, c = rc
            ok, _ = self._state.apply_move(color, r, c)
            if not ok:
                log.warning(
                    "[play_controller] SGF 走子 %s 失败，跳过", move_str,
                )
                continue
            self._engine.play_user_move(color, move_str)

        self._emit_board_updated()
        return True

    def export_sgf(self) -> Optional[str]:
        if self._state is None:
            return None
        s = self._state.settings
        result = self._compute_result_string()
        name_black = "KataGo" if self._black_player == KATAGO else "玩家"
        name_white = "KataGo" if self._white_player == KATAGO else "玩家"
        return build_game_sgf(
            move_history=self._state.history_for_sgf(),
            handicap_n=s.handicap_n,
            handicap_stones=s.handicap_stones,
            komi=s.komi,
            rules=s.rules,
            player_black=name_black,
            player_white=name_white,
            result=result,
        )

    def _compute_result_string(self) -> Optional[str]:
        """终局时算 SGF result 字段。未终局 None。"""
        if not self._state.is_game_over:
            return None
        reason = self._state.game_over_reason
        if reason == END_KATAGO_RESIGN:
            if self._state.move_count == 0:
                return None
            last_color = self._state.history_for_sgf()[-1][0]
            winner = "W" if last_color == "B" else "B"
            return f"{winner}+R"
        if reason == END_USER_RESIGN:
            loser = self._state.next_color
            winner = "W" if loser == "B" else "B"
            return f"{winner}+R"
        return None

    # ------------------------------------------------------------------
    # Engine 信号处理
    # ------------------------------------------------------------------

    @pyqtSlot(object)
    def _on_engine_state(self, state: KatagoState) -> None:
        self.engine_state_changed.emit(state.value)

    @pyqtSlot(str, int)
    def _on_katago_move(self, move: str, gen_token: int) -> None:
        if gen_token != self._expecting_genmove_for_gen:
            log.info(
                "[play_controller] 丢弃过期出招 (token=%d, expecting=%d): %s",
                gen_token, self._expecting_genmove_for_gen, move,
            )
            return
        self._expecting_genmove_for_gen = -1
        elapsed = time.monotonic() - self._katago_think_start

        if not self.has_active_game():
            return

        played_color = self._state.next_color

        if move == "resign":
            log.info("[play_controller] KataGo (%s) 认输", played_color)
            self._state.end_game(END_KATAGO_RESIGN)
            winner_name = "白" if played_color == "B" else "黑"
            self.game_ended.emit(
                END_KATAGO_RESIGN,
                f"KataGo（{played_color}方）认输，{winner_name}方胜！"
                f"（用时 {elapsed:.1f}s）",
            )
            return

        if move == "pass":
            log.info("[play_controller] KataGo (%s) pass", played_color)
            self._state.apply_pass(played_color)
            self.katago_moved.emit("pass", elapsed)
            self._emit_board_updated()
            if self._state.is_double_pass():
                self._end_with_double_pass()
                return
            self._maybe_schedule_next_katago_move()
            return

        rc = katago_to_rowcol(move)
        if rc is None:
            log.error("[play_controller] 无法解析坐标: %r", move)
            return
        row, col = rc

        ok, _ = self._state.apply_move(played_color, row, col)
        if not ok:
            log.error(
                "[play_controller] KataGo 出非法手 %s — state/engine 不一致",
                move,
            )
            self._state.end_game(END_INTERNAL_ERROR)
            self.game_ended.emit(
                END_INTERNAL_ERROR,
                f"内部错误：KataGo 出非法手 {move}，本局中止。",
            )
            return

        self.katago_moved.emit(move, elapsed)
        self._emit_board_updated()
        self._maybe_schedule_next_katago_move()

    def _maybe_schedule_next_katago_move(self) -> None:
        """自对弈：下一手仍是 KataGo 时延迟调度。"""
        if not self.has_active_game() or not self.is_katago_turn():
            return
        delay_ms = max(100, int(self._move_delay_s * 1000))
        log.info("[play_controller] 自对弈：%dms 后请下一手", delay_ms)
        self._self_play_timer.start(delay_ms)

    @pyqtSlot(str, str)
    def _on_command_failed(self, cmd: str, err: str) -> None:
        log.warning("[play_controller] GTP 失败: %s → %s", cmd, err)
        if cmd.startswith("play "):
            # 本地已实现 SIMPLE ko + 自杀禁入；play 被引擎拒绝罕见
            # （规则不一致 / 长生劫等）→ 静默撤销 + 让用户重来
            if self._state is None:
                return
            self._invalidate_pending_genmove()
            self._state.revert_last_move()
            self._emit_board_updated()
            self.move_reverted.emit(f"引擎拒绝：{err[:50]}")

    @pyqtSlot()
    def _on_engine_died(self) -> None:
        log.warning("[play_controller] engine 进程死亡")
        self._self_play_timer.stop()
        if self._state is not None and not self._state.is_game_over:
            self._state.end_game(END_ENGINE_DIED)
            self.game_ended.emit(
                END_ENGINE_DIED, "KataGo 进程已退出，本局中止。",
            )

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    def _player_of(self, color: str) -> str:
        return self._black_player if color == "B" else self._white_player

    def _invalidate_pending_genmove(self) -> None:
        """让所有 in-flight genmove 失效。"""
        self._gen += 1
        self._expecting_genmove_for_gen = -1

    def _request_katago_move(self) -> None:
        """请 KataGo 出 next_color 这一手。

        每次请求 ++gen，把 gen 当 token 发给 engine 透传。响应回来比对 token。
        """
        if not self.has_active_game() or not self.is_katago_turn():
            log.debug("[play_controller] 跳过请求：已非 KataGo 回合")
            return
        color = self._state.next_color
        s = self._state.settings
        self._gen += 1
        self._expecting_genmove_for_gen = self._gen
        self._katago_think_start = time.monotonic()

        max_time = self._think_time_s
        self.katago_thinking.emit(max_time)
        self._engine.request_genmove(
            color=color,
            max_time_s=max_time,
            gen_token=self._gen,
            adaptive=s.adaptive_time,
            pda=self._pda_of(color),   # 默认=0 / 激进=档位
        )

    def _end_with_double_pass(self) -> None:
        """双 pass 终局。"""
        log.info("[play_controller] 双 pass 终局，自动数子")
        self._self_play_timer.stop()
        self._invalidate_pending_genmove()
        self._state.end_game(END_DOUBLE_PASS)
        self.game_ended.emit(
            END_DOUBLE_PASS, "双方停一手，本局结束。算目中...",
        )
        self.calculate_score()

    def _emit_board_updated(self) -> None:
        """同步盘面给 UI + 分析引擎。"""
        if self._state is None:
            empty = np.zeros((19, 19), dtype=np.int8)
            self.board_updated.emit(empty, None, 0, "B")
            return
        board = self._state.board
        last_move = self._state.last_move_pos
        next_color = self._state.next_color
        # PlayWindow：nav 中查看时不强制拽回末尾
        if self._nav_idx is None:
            self.board_updated.emit(
                board, last_move, self._state.move_count, next_color,
            )
        # sidebar + scheduler：探索 / nav 中不发，避免冲掉
        if not self._sidebar_exploring and self._nav_idx is None:
            b_caps, w_caps = self._state.total_captures
            self.board_for_analysis.emit(
                board, next_color, last_move, b_caps, w_caps,
            )
