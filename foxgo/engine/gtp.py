"""KataGo GTP 协议层：输出解析 + 同步读取（analysis / play 共享）。

把"KataGo 吐什么格式"的知识集中在这一处——核实 / 适配 KataGo 行为只看这里。

两段：
  1. 纯解析（零 I/O，可脱 KataGo 单测）：parse_kv / parse_info_lines / parse_floats
  2. 同步读取（注入 stdout + stop_flag 回调）：read_response

所有胜率均 SIDETOMOVE 视角；坐标为 KataGo 字母式（如 "Q16"）。
"""
from __future__ import annotations

from typing import Callable, Optional


# ===========================================================================
# 1. 纯解析（无 I/O）
# ===========================================================================

def parse_kv(tokens: list[str]) -> dict[str, str]:
    """['k1','v1','k2','v2',...] → dict。末尾奇数 token 截掉。"""
    d: dict[str, str] = {}
    i = 0
    while i + 1 < len(tokens):
        d[tokens[i]] = tokens[i + 1]
        i += 2
    return d


def parse_floats(
    line: str, expected_n: int, truncate: bool = False,
) -> Optional[list[float]]:
    """解析 'header v1 v2 ...' 形式。

    truncate=False：长度 != expected_n 视为失败返回 None。
    truncate=True：长度 >= expected_n 取前 expected_n 个；否则失败 None。
    """
    try:
        vals = [float(x) for x in line.split()[1:]]
    except ValueError:
        return None
    if truncate:
        return vals[:expected_n] if len(vals) >= expected_n else None
    return vals if len(vals) == expected_n else None


def parse_info_lines(lines: list[str]) -> dict[str, dict]:
    """kata-analyze 的 info 行 → {move: {move,winrate,scoreLead,lcb,prior,visits,
    order,pv}}。winrate / scoreLead 均 SIDETOMOVE 视角。

    一行可能含多个候选（info move M1 ... info move M2 ...）；同一手后出现的覆盖先
    出现的——批次按 visits 递增吐，故"后者"=最收敛那份。
    """
    moves: dict[str, dict] = {}
    for line in lines:
        if not line.startswith("info"):
            continue
        tokens = line.split()
        starts = [
            i for i, t in enumerate(tokens)
            if t == "info" and i + 1 < len(tokens) and tokens[i + 1] == "move"
        ]
        for k, start in enumerate(starts):
            end = starts[k + 1] if k + 1 < len(starts) else len(tokens)
            block = tokens[start:end]
            if len(block) < 3:
                continue
            coord = block[2]
            pv_block: list[str] = []
            try:
                pv = block.index("pv")
                kvtok = block[1:pv]
                pv_block = block[pv + 1:]
            except ValueError:
                kvtok = block[1:]
            kv = parse_kv(kvtok)
            try:
                moves[coord] = {
                    "move":      coord,
                    "winrate":   float(kv.get("winrate", 0.5)),
                    "scoreLead": float(kv.get("scoreLead", 0.0)),
                    "lcb":       float(kv.get("lcb", 0.5)),
                    "prior":     float(kv.get("prior", 0.0)),
                    "visits":    int(float(kv.get("visits", 0))),
                    "order":     int(float(kv.get("order", 999))),
                    "pv":        pv_block,
                }
            except ValueError:
                continue
    return moves


# ===========================================================================
# 2. 同步读取（注入 stdout + stop_flag）
# ===========================================================================

def read_response(stdout, stop_flag: Callable[[], bool]) -> tuple[bool, str]:
    """阻塞读一条普通 GTP 响应（'='/'?' 起，空行止）。返回 (ok, body)。

    首个 '='/'?' 之前的行（含空行、上一条响应的残留）一律跳过。
    """
    first: Optional[str] = None
    body: list[str] = []
    while not stop_flag():
        raw = stdout.readline()
        if not raw:
            return False, "EOF"
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        if first is None:
            if line == "":
                continue
            if not (line.startswith("=") or line.startswith("?")):
                continue   # 跳过非响应行
            first = line
            stripped = line[2:] if len(line) >= 2 and line[1] == " " else line[1:]
            if stripped:
                body.append(stripped)
            continue
        if line == "":
            return first.startswith("="), "\n".join(body)
        body.append(line)
    return False, "stopped"
