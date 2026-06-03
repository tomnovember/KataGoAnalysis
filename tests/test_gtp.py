"""foxgo.engine.gtp 回归测试：样本取自 KataGo v1.16.4 真实输出。

集中了 KataGo GTP 输出解析，这里钉死格式契约。运行：pytest tests/test_gtp.py
"""
import io

from foxgo.engine import gtp

# 真实 info 行（v1.16.4 实测）
REAL_INFO = (
    "info move R3 visits 1 edgeVisits 1 utility 0.30582 winrate 0.650754 "
    "scoreMean 0.84811 scoreStdev 12.7447 scoreLead 0.84811 scoreSelfplay "
    "1.50044 prior 0.0201963 lcb -0.599246 utilityLcb -3.19418 weight 3.66803 "
    "order 0 pv R3 D3"
)
# 一行多候选（kata-analyze 常见）
MULTI_INFO = (
    "info move D3 visits 968 winrate 0.648 scoreLead 0.81 prior 0.3 lcb 0.64 "
    "order 0 pv D3 Q16 "
    "info move C4 visits 12 winrate 0.629 scoreLead 0.82 prior 0.1 lcb 0.55 "
    "order 1 pv C4"
)


def test_parse_kv():
    assert gtp.parse_kv(["a", "1", "b", "2"]) == {"a": "1", "b": "2"}
    assert gtp.parse_kv(["a", "1", "dangling"]) == {"a": "1"}


def test_parse_info_lines_single():
    moves = gtp.parse_info_lines([REAL_INFO])
    assert set(moves) == {"R3"}
    m = moves["R3"]
    assert m["move"] == "R3"
    assert abs(m["winrate"] - 0.650754) < 1e-6
    assert abs(m["scoreLead"] - 0.84811) < 1e-6
    assert m["visits"] == 1
    assert m["order"] == 0
    assert m["pv"] == ["R3", "D3"]


def test_parse_info_lines_multi_candidate():
    moves = gtp.parse_info_lines([MULTI_INFO])
    assert set(moves) == {"D3", "C4"}
    assert moves["D3"]["visits"] == 968 and moves["D3"]["pv"] == ["D3", "Q16"]
    assert moves["C4"]["order"] == 1 and moves["C4"]["pv"] == ["C4"]


def test_parse_info_lines_later_overwrites():
    lo = "info move D3 visits 6 winrate 0.60 order 0 pv D3"
    hi = "info move D3 visits 968 winrate 0.648 order 0 pv D3"
    assert gtp.parse_info_lines([lo, hi])["D3"]["visits"] == 968


def test_parse_info_lines_ignores_non_info():
    assert gtp.parse_info_lines(["rootInfo visits 100 winrate 0.6", ""]) == {}


def test_parse_info_lines_pass_move():
    moves = gtp.parse_info_lines(
        ["info move pass visits 5 winrate 0.5 order 0 pv pass"])
    assert "pass" in moves and moves["pass"]["visits"] == 5


def test_parse_floats():
    assert gtp.parse_floats("policy 0.1 0.2 0.3", 3) == [0.1, 0.2, 0.3]
    assert gtp.parse_floats("policy 0.1 0.2", 3) is None
    assert gtp.parse_floats("policy 0.1 0.2 0.3 0.4", 3, truncate=True) == [0.1, 0.2, 0.3]
    assert gtp.parse_floats("policy 0.1 0.2", 3, truncate=True) is None


# --- 同步读取（fake stdout）-------------------------------------------------

def _stdout(text: str):
    return io.BytesIO(text.encode("utf-8"))


def test_read_response_ok():
    ok, body = gtp.read_response(_stdout("= KataGo\n\n"), lambda: False)
    assert ok is True and body == "KataGo"


def test_read_response_error():
    ok, body = gtp.read_response(_stdout("? unknown command\n\n"), lambda: False)
    assert ok is False and body == "unknown command"


def test_read_response_multiline_and_skips_leading_blanks():
    ok, body = gtp.read_response(_stdout("\n\n= a\nb\n\n"), lambda: False)
    assert ok is True and body == "a\nb"


def test_read_response_eof():
    ok, _ = gtp.read_response(_stdout(""), lambda: False)
    assert ok is False
