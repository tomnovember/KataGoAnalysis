# KataGoAnalysis

> Windows 桌面工具：实时识别野狐围棋客户端的盘面 → 调用本地 KataGo 分析 → 在 sidebar 显示胜率和推荐手。
> 含独立对弈窗口：双人打谱 / 人机对弈 / 自对弈 / 让子棋 / SGF 加载导出 / 数子。

**版权所有 © 2026 唐梦** <tomnovember@qq.com>
许可证：[PolyForm Noncommercial 1.0.0](./LICENSE) — 个人 / 学习 / 研究等**非商业用途**免费，商业用途需另行授权。

---

## 它是什么

KataGoAnalysis 是一个野狐围棋的本地分析工具：

- **直播模式**：在野狐客户端旁边贴一个 sidebar，自动识别当前盘面，调本地 KataGo 算胜率 / 推荐手 / 目差 / 领地等。
- **对弈窗口**：独立棋盘，支持双 human 打谱 / 人机对弈 / 双 KataGo 自对弈 / 让子棋 / SGF 加载导出 / 数子。

工具是单机的，不联网，不存对局。

---

## 系统要求

- **OS**：Windows 10 / 11 x64
- **GPU**：建议 NVIDIA（CUDA / TensorRT），AMD / Intel 用 OpenCL，无独显用 CPU Eigen 版（慢）
- **显存**：≥ 4 GB（双 KataGo 自对弈约 3 GB）
- **Python**：3.10+（仅从源码运行时需要；用 Release 的 exe 不需要）

---

## 安装

### 方式 A：直接用打包好的 exe（推荐）

1. 去本仓库的 [Releases](../../releases) 下载最新的 `KataGoAnalysis-vX.Y.Z-windows.zip`
2. 解压到任意目录
3. 按下面「KataGo 准备」和「野狐准备」配好外部依赖
4. 双击解压目录里的 `KataGoAnalysis.exe`
5. 第一次启动会弹设置对话框引导你配 KataGo / network / 野狐路径，保存后重启工具

### 方式 B：从源码运行

```cmd
git clone https://github.com/<你的用户名>/KataGoAnalysis.git
cd KataGoAnalysis
pip install -r requirements.txt
python -m foxgo.app.main
```

或者直接双击 `启动KataGoAnalysis.bat`。

### KataGo 准备

工具不带 KataGo，需要自己装：

1. 去 [KataGo Releases](https://github.com/lightvector/KataGo/releases/latest) 下载对应显卡的版本：
   - NVIDIA GTX 16xx / RTX 20xx+ → **TensorRT 版**（最快）
   - NVIDIA 但 TRT 装不上 → **CUDA 版**
   - AMD / Intel → **OpenCL 版**
   - 无独显 → **Eigen 版**（CPU，慢）
2. 解压到任意目录（如 `C:\KataGo\`）
3. 去 [KataGo Training](https://katagotraining.org/networks/) 下载一个 network 模型放到 KataGo 目录下
4. 第一次启动时在设置对话框里浏览选择这两个路径

### 野狐准备

工具识别野狐围棋客户端的盘面。装野狐围棋 PC 客户端：[野狐围棋官网](https://www.foxwq.com/)。

---

## 使用

### 直播模式（默认）

1. 启动野狐围棋，进对局 / 复盘界面
2. 启动 KataGoAnalysis
3. sidebar 自动识别盘面 + 显示分析

### 对弈模式

点 sidebar 底部 **「对弈」** 按钮 → 弹出独立棋盘窗口：

- **黑棋手 / 白棋手** 下拉切换：人 / KataGo
- 配好后点 **「应用」** + **「开始新对局」**
- 双人 = 打谱；一人一 KataGo = 标准对弈；双 KataGo = 自对弈
- 每方为 KataGo 时可选 **出招模式**：默认（客观最强）/ 激进（PDA 搏杀，1-3 档）

### 默认 / 激进模式

直播与对弈都有 **默认 / 激进** 两档。默认＝客观最强分析；**激进**＝调高
playoutDoublingAdvantage（PDA 1/2/3 档），让 KataGo 偏向搏杀、利于落后 / 让子方主动出击
——注意激进档下胜率 / 目数是被 PDA 扭曲后的评估，不再客观。

### 热键

| 键 | 作用 |
|---|---|
| `F2` | 推荐数循环切换（0 / 1 / 3 / 5） |
| `F5` | 重布局 + 重新识别 |
| `Esc` | 退出工具 |

---

## 设置

sidebar 右下角 **「设置」** 按钮里：

- KataGo 可执行 / network 模型 / 配置文件 路径
- 野狐 exe 路径（用于「启动野狐」按钮）
- KataGo 线程数（点 **「运行 GPU Benchmark」** 自动测算最优值）
- 基准 visits/秒

配置写入 `%APPDATA%\foxgo\settings.json`，**修改后需要重启工具生效**。

---

## 已知限制

- 仅 Windows，不支持 Mac / Linux（依赖 win32 API + PrintWindow）
- 仅 19 路棋盘
- 仅识别野狐客户端，不支持 OGS / 弈城 / KGS 等其他平台
- 野狐客户端 UI 大改版后识别可能失败（提子数 OCR + 棋盘定位需要重新校准）

---

## 项目结构

```
foxgo/                  主代码（Python 模块，~8000 行）
foxgo/DESIGN.md         架构设计文档（模块依赖 / 信号拓扑 / 线程模型）
启动KataGoAnalysis.bat  从源码启动的快捷脚本
LICENSE                 PolyForm Noncommercial 1.0.0
README.md               本文件
requirements.txt        Python 依赖列表
```

技术细节见 [foxgo/DESIGN.md](./foxgo/DESIGN.md)。

---

## 许可证 & 商业授权

本项目以 [**PolyForm Noncommercial License 1.0.0**](./LICENSE) 发布。

**允许的用途**：
- 个人学习 / 研究 / 兴趣使用
- 慈善组织 / 教育机构 / 公共研究机构 / 政府机构
- 修改源码 / 二次开发 / 分发修改后的代码（保持本许可证）

**禁止的用途**：
- 任何形式的商业用途（销售 / 商业服务 / 集成进商业产品 / 商业培训等）

商业授权请联系：tomnovember@qq.com

---

## 反馈

- Bug 报告：[Issues](../../issues)
- 功能建议：[Issues](../../issues)
- 安全相关：邮件 tomnovember@qq.com
