# LIVE 集成测试（需真 KataGo）

这些脚本拉起**真 KataGo 子进程**驱动完整链路，覆盖单元测试覆盖不了、且只有在活引擎上才会暴露的路径。

慢（每个含 ~45s TRT 启动）、需 GPU + 配好的 KataGo / network，故**不进默认 `pytest`**（文件名非 `test_*.py`，不会被收集）。手动跑：

```cmd
python tests/integration/live_play.py            # 对弈：让子/白先/普通genmove/激进genmove/悔棋
python tests/integration/live_analysis.py        # 分析：默认 / 复盘棋力档 / 激进档(PDA) / 切回
python tests/integration/live_selfplay_score.py  # 自对弈推进 + 数子(final_score)
```

退出码 0 = 通过；非 0 + `!! 超时/...` = 失败。需先在工具设置里配好 KataGo 路径。

纯逻辑 / 解析的快速回归在上一层 `tests/test_*.py`（`pytest tests/`，无需 KataGo）。
