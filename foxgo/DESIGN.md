# FoxGo v2 设计文档

> 实时识别野狐围棋盘面 + 调用本地 KataGo 分析 + 独立对弈窗口。Windows 桌面单用户工具。

新代码相对老版的目标：模块边界清晰、单源事实底、线程安全显式化。**算法逐字保留**，只重构组织和接口。

---

## 1 · 目录结构

```
foxgo/
  app/          顶层装配
    main.py       入口（DPI / mutex / logging / crash / app.exec）
    controller.py AppController（生命周期 + 信号路由）

  core/         纯逻辑（零 Qt 零 IO）
    constants     所有硬常量
    types         dataclass + Enum
    coords        KataGo / row-col / 像素 互转
    rules         围棋落子提子
    sgf           SGF 读写 + KM 折算
    move_chain    打劫链

  recognition/  屏幕识别管线
    worker        PipelineWorker QThread（tick 调度）
    locator       棋盘定位（网格 + 棋子双路径）
    recognizer    盘面识别（环带投票 + marker）
    ocr_captures  提子数 OCR
    debug_capture 调试截图（可选）

  engine/       KataGo 子进程
    base          共享子进程基底
    analysis      分析引擎（流式 kata-analyze）
    play          对弈引擎（GTP 请求-响应）
    scheduler     触发分析 + 强度档位
    gtp           GTP 协议：输出解析 + 同步读取（单一真相源，两引擎共享）

  ui/           Qt 界面
    theme         颜色 / 字号
    board_view    棋盘绘制基类（grid / stones / coords / hit-test）
    sidebar/      
      sidebar       主类（瘦容器）
      manual_mode   手动摆变化状态机（独立）
      widgets       10 个区域 widget
      style         QSS helper
    play/
      window        对弈窗口
      board_widget  对弈棋盘（继承 board_view）
    settings_dialog 用户配置 + GPU 测速

  platform/     系统集成
    win32_window  窗口枚举 / PrintWindow 截图
    single_instance Win32 named mutex
    hotkeys       全局热键（F2/F5）
    layout        sidebar + 野狐 窗口布局

  config/       用户配置
    user_settings %APPDATA% 读写
    setup_check   启动检查 + 系统信息

  diagnostics/  基建
    logging_setup
    crash_handler
    qt_message
    process_diag  GUI handle / RSS / sgf tmp 监控
```

**依赖方向**：箭头从上往下，禁止反向。`core/` 谁都不依赖。`ui/` 不直接进 `recognition/` 或 `engine/`，只能进 `core/types` 和 `app/controller` 提供的接口。

```
app  →  ui   →  core
       ↘ engine ↘
        ↘ recognition ↘  platform  →  core
                       diagnostics →  core
                       config       →  diagnostics
```

---

## 2 · 数据结构（core/types）

| 名称 | 字段 | 说明 |
|---|---|---|
| `MoveInfo` | move / winrate / lcb / prior / score_lead / visits / pv | KataGo 一手推荐 |
| `AnalysisUpdate` | board_snapshot / next_color / visits / elapsed_ms / root_* / moves / ownership / ownership_stdev / policy | 一波流式输出 |
| `BoardParams` | origin_x / origin_y / cell_size | 棋盘定位参数 |
| `GameSettings` | rules / handicap / komi | 当前规则 |
| `Phase` enum | STARTING / RUNNING / RECOVERING / DEGRADED / SHUTTING_DOWN | 顶层生命周期 |
| `KatagoState` enum | STARTING / READY / FAILED / KILLED / DIED | KataGo 子进程状态 |
| `AppMode` enum | LIVE / PLAY | 直播 / 对弈 |

---

## 3 · 信号总表

发送方写在前；所有跨线程信号显式标注 Queued。

| 信号 | emit 方 / 线程 | 载荷 | 订阅方 | 连接 |
|---|---|---|---|---|
| `board_recognized` | PipelineWorker / pipeline 线程 | board, next_color, last_move, elapsed_ms, b_caps, w_caps | Sidebar | Queued |
| `board_changed` | PipelineWorker / pipeline 线程 | board, next_color, last_move, b_caps, w_caps | Sidebar, Scheduler, Controller(route) | Queued |
| `board_located` | PipelineWorker / pipeline 线程 | (无参) | Sidebar, Controller | Queued |
| `board_lost` | PipelineWorker / pipeline 线程 | (无参) | Sidebar, Scheduler | Queued |
| `board_absent` | PipelineWorker / pipeline 线程 | (无参) | Sidebar, Scheduler | Queued |
| `state_changed` | KatagoEngine / katago 后台线程 | KatagoState | Sidebar, Controller | Queued |
| `analysis_update` | KatagoEngine / katago 后台线程 | AnalysisUpdate | Sidebar | Queued |
| `process_died` | KatagoEngine / katago 后台线程 | (无参) | Controller | Queued |
| `analysis_paused` | AnalysisScheduler / 主线程 | reason: str | Sidebar | Direct |
| `phase_changed` | AppController / 主线程 | Phase | Sidebar | Direct |
| `intensity_changed` | Sidebar / 主线程 | idx: int | Scheduler | Direct |
| `wide_root_noise_changed` | Sidebar / 主线程 | value: float | Controller → AnalysisEngine | Direct |
| `pda_changed` | Sidebar / 主线程 | pda: float | Controller → AnalysisEngine | Direct |
| `theme_toggle_requested` | Sidebar / 主线程 | (无参) | Controller | Direct |
| `manual_board_changed` | Sidebar / 主线程 | board, next_color, last_move, b_caps, w_caps | Scheduler | Direct |
| `game_settings_applied` | Sidebar / 主线程 | GameSettings | Controller | Direct |
| `next_color_override_requested` | Sidebar / 主线程 | 'B' / 'W' | Controller → PipelineWorker | Direct → Lock |
| `relocate_requested` | Sidebar / 主线程 | (无参) | Controller | Direct |
| `layout_relayout_requested` | Sidebar / 主线程 | (无参) | Controller | Direct |
| `foxwq_start_requested` | Sidebar / 主线程 | (无参) | Controller | Direct |

**关键约束**：所有从后台线程（pipeline / katago）emit 的信号到 Qt UI 槽，**MUST 显式 QueuedConnection**。Direct 仅限"emit 方和槽都在主线程"的连接。

---

## 4 · 线程模型

| 线程 | 创建于 | 职责 | 可写字段 |
|---|---|---|---|
| main | QApplication.exec | UI / 所有槽函数 / Scheduler / Controller | UI 状态 / scheduler 内部 |
| pipeline | PipelineWorker.start | 50ms tick：截图 → 定位 → 识别 → emit | worker 自有字段（受 `_state_lock` 保护跨线程访问） |
| katago-startup | KatagoEngine.start | 拉 KataGo 子进程 + 等 GTP ready | `_proc / _state`（受 `_lock` 保护） |
| katago-read-loop | startup 成功后 | 持续读 stdout 解析批次 emit | 同上 |
| katago-stderr-drain | startup 成功后 | 消费 stderr 防 pipe 堵塞 | （只读） |
| katago-keepalive | startup 成功后 | 每 20s 发 `name` 防 idle pipe EOF | 通过 `_send_gtp` 写 stdin（受 stdin 锁保护） |
| play-katago-* | PlayEngine.start | 同上一组，独立子进程 | 同上 |
| hotkey-loop | GlobalHotkeyFilter.setup | Win32 GetMessage 消息循环 | 自身 / 用 QTimer.singleShot 投递主线程 |

**跨线程对 PipelineWorker 公共方法的调用**（relocate / trigger_relocate / override_next_color）：在方法内用 `self._state_lock` 保护对 `_location / _last_emitted_state / _prev_*` 的写。pipeline 主循环 tick 写这些字段也加同一把锁。

**KataGo stdin 写入**：所有 `_send_gtp` 和 `pause()` 写 stdin 都加 `self._stdin_lock`。

---

## 5 · Phase 生命周期

```
              start()
STARTING ─────────────────→ RUNNING
                                │
                                │ process_died
                                ↓
                            RECOVERING ──(2 次失败)─→ DEGRADED
                                │
                                │ READY
                                ↓
                            RUNNING
                                │
                                │ closeEvent / Esc
                                ↓
                            SHUTTING_DOWN（终态）
```

- STARTING：子模块创建 + KataGo 冷启动中。
- RUNNING：正常态。
- RECOVERING：KataGo 死了，自动重启（最多 2 次）。期间 pipeline 继续，pending board 缓存到恢复后重放。
- DEGRADED：KataGo 永久不可用，识别仍跑，sidebar 文字提示。
- SHUTTING_DOWN：退出清理（终态，幂等）。

---

## 6 · 退出清理（旅程 5）

退出第一行 `katago_engine.kill_immediately()`（同步 `taskkill /F /T /PID`，毫秒级，释放 GPU）。

四条入口都走相同路径：
- Esc 键 → Sidebar.closeEvent → controller.shutdown
- 右上角 X → 同上
- SIGINT → app.quit → aboutToQuit → on_quit 兜底
- 未捕获异常 → sys.excepthook → kill via crash_handler 持有的引用

**crash_handler 必须持有 katago_engine 引用**：在 `main.py` step 7 之后调 `set_global_katago_ref(controller.katago_engine, controller.play_engine_getter)`。否则未捕获异常路径 KataGo 残留。

---

## 7 · 命名约定

- 私有字段 / 函数：`_prefix`。
- 模块级常量：`UPPER_CASE`。
- 文件名 snake_case；类名 PascalCase；函数 snake_case。
- 中文注释，标识符英文。
- 公开 API 必须有类型注解；内部 helper 可省。
- 槽函数前缀 `_on_` 或 `on_`（公开槽不带下划线）。

---

## 8 · 默认 / 激进模式 + GTP 单一真相源 + 主题

### 默认 / 激进（PDA）
直播与对弈都有 **默认 / 激进** 两档。默认＝客观（playoutDoublingAdvantage=0）；激进＝
PDA 1/2/3 档（值即 1.0/2.0/3.0），让 KataGo 偏向搏杀、利于落后 / 让子方——但会扭曲胜率 /
目数评估，非客观分析。
- 直播：`pda_changed` → `AnalysisEngine.set_pda`，下次 analyze 发 `kata-set-param
  playoutDoublingAdvantage`。
- 对弈：每方独立 `mode + pda_level`（`PlaySettings.pda_of`），`request_genmove(pda=...)` 出招前下发。

### GTP 单一真相源
所有 KataGo 输出解析 / 同步读取统一走 `engine/gtp.py`（`parse_info_lines` / `parse_kv` /
`parse_floats` / `read_response`），analysis 与 play 共享 + `tests/test_gtp.py` 真实样本回归
——格式知识只此一处，便于核实 / 适配 KataGo 行为。

### 主题（深 / 浅运行时切换）
`theme.py` 维护两套配色；切换时**原地 setRgb 改 QColor 单例的值**（import 的引用不变）+
发 `theme_notifier().changed`。自绘组件读的 QColor 已变值、`update()` 重绘即可；QSS 组件实现
`apply_theme()` 重设样式表，`refresh_theme_tree` 递归刷新。侧栏走全局单例；对弈窗用
`theme_hex()` 取独立快照配色，两者主题互不影响。各自 `sidebar_theme` / `play_theme` 持久化。

---

## 8 · 旧版迁移对照

| 旧位置 | 新位置 | 备注 |
|---|---|---|
| `foxgo/main.py` | `foxgo/app/main.py` | 12 步流程保留 |
| `foxgo/app_controller.py` | `foxgo/app/controller.py` | _wire_signals 接受新拓扑表 |
| `foxgo/pipeline_worker.py` | `foxgo/recognition/worker.py` | 诊断 / debug 钩子拆出去 |
| `foxgo/board_recognizer.py` | `foxgo/recognition/locator.py` + `recognition/recognizer.py` | 定位和识别拆分 |
| `foxgo/katago_engine.py` | `foxgo/engine/base.py` + `engine/analysis.py` | 共享底座抽出 |
| `foxgo/play/engine.py` | `foxgo/engine/play.py` | 复用 base |
| `foxgo/play/controller.py` | `foxgo/ui/play/controller.py` | 实际是 UI 协调，归 UI |
| `foxgo/play/state.py` | `foxgo/ui/play/state.py` | 同上 |
| `foxgo/play/settings.py` | `foxgo/ui/play/settings.py` | 同上 |
| `foxgo/analysis_scheduler.py` | `foxgo/engine/scheduler.py` | 紧贴 engine |
| `foxgo/move_chain.py` | `foxgo/core/move_chain.py` | 纯逻辑下沉 |
| `foxgo/go/rules.py` | `foxgo/core/rules.py` | 同上 |
| `foxgo/go/sgf.py` | `foxgo/core/sgf.py` | 同上 |
| `foxgo/types.py` | `foxgo/core/types.py` | 同上 |
| `foxgo/config.py` | `foxgo/core/constants.py` + `foxgo/config/user_settings.py` | 硬常量 vs 用户配置分离 |
| `foxgo/utils/coord_convert.py` | `foxgo/core/coords.py` | 重命名更短 |
| `foxgo/utils/win32_window.py` | `foxgo/platform/win32_window.py` | |
| `foxgo/utils/single_instance.py` | `foxgo/platform/single_instance.py` | 修 use_last_error |
| `foxgo/utils/ocr_captures.py` | `foxgo/recognition/ocr_captures.py` | |
| `foxgo/main_keyfilter.py` | `foxgo/platform/hotkeys.py` | KeyFilter + GlobalHotkeyFilter |
| `foxgo/layout_manager.py` | `foxgo/platform/layout.py` | |
| `foxgo/utils/crash_handler.py` | `foxgo/diagnostics/crash_handler.py` | 接 katago_engine 闭环 |
| `foxgo/utils/logging_setup.py` | `foxgo/diagnostics/logging_setup.py` | |
| `foxgo/utils/qt_message_handler.py` | `foxgo/diagnostics/qt_message.py` | |
| `foxgo/utils/settings.py` | `foxgo/config/user_settings.py` | |
| `foxgo/utils/setup_check.py` | `foxgo/config/setup_check.py` | |
| `foxgo/ui/sidebar/*` | `foxgo/ui/sidebar/*` | 主类拆瘦 + manual_mode 独立 |
| `foxgo/ui/play_window.py` | `foxgo/ui/play/window.py` | |
| `foxgo/ui/play_board.py` | `foxgo/ui/play/board_widget.py` | 继承 board_view |
| `foxgo/ui/board_painter.py` | `foxgo/ui/board_painter.py` | 继承 board_view |
| `foxgo/ui/settings_dialog.py` | `foxgo/ui/settings_dialog.py` | |
| `foxgo/ui/theme.py` | `foxgo/ui/theme.py` | |

---

## 9 · 已确认借机修复的 Bug

| 旧位置 | 问题 | 修法 |
|---|---|---|
| `katago_engine.start()` | `taskkill /F /IM katago.exe` 误杀 PlayEngine | 改用 PID 精准 kill `self._proc`；首次启动除外（main.py 启动时仍按 IM 杀残留是安全的） |
| `crash_handler.set_global_katago_ref` | 定义但从未调用 → 崩溃路径不杀 KataGo | `app/main.py` 在 controller.start 后调用，把分析 + 对弈两个 engine 都注入 |
| `pipeline_worker` 三个跨线程方法 | 没有锁，注释和实现不符 | 加 `_state_lock`，方法内持锁；tick 内写状态字段也持锁 |
| `katago_engine._send_gtp` + `pause` 写 stdin | 多线程并发写 pipe | 加 `_stdin_lock`，所有写 stdin 都持锁 |
| 信号 Direct/Queued 注释 | 注释和实际不一致 | 全部显式写 `Qt.ConnectionType.QueuedConnection`，并和上面信号总表对齐 |
