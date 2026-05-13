"""sidebar 子包入口。外部 import 路径：from foxgo.ui.sidebar import Sidebar。"""
from foxgo.ui.sidebar.sidebar import Sidebar
from foxgo.ui.sidebar.widgets import (
    AdvantageBar, ControlRow, GameSettingsRow, IntensityOverlayRow,
    MoveEvalLabel, MoveTable, NavRow, StatusBar, ThreeMetricsPanel,
    VisitsEloPanel,
)

__all__ = [
    "Sidebar",
    "AdvantageBar", "ControlRow", "GameSettingsRow", "IntensityOverlayRow",
    "MoveEvalLabel", "MoveTable", "NavRow", "StatusBar", "ThreeMetricsPanel",
    "VisitsEloPanel",
]
