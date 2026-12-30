# DualScholar

> 在 Orca 的 **GPT** 或 **Gemini** 主会话中，手动发起双模型（GPT + Gemini）结构化协作的 Agent Skill。  
> Structured GPT + Gemini collaboration skill for local Orca sessions (`Auto` / `Relay` / `Parallel` / `Challenge`).

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B%20stdlib%20only-3776AB.svg)
![Tests](https://img.shields.io/badge/Offline%20Tests-153%20passed-brightgreen.svg)

---

## 为什么做 DualScholar？ / Why DualScholar

平时同时用 GPT 和 Gemini 干活，最常见的三个痛点：

1. **手动当“人肉传话筒”**：在两个窗口来回复制上下文、切模型按钮，既打断思路又容易漏条件。
2. **协作流于形式**：很多双模型提示词默认让一个先写完、另一个走过场式“复核”，甚至把两份各自独立的回答硬写成“双方深入讨论后达成共识”。
3. **缺少可控边界**：谁改文件、传了哪些材料、到底有没有真的调用对侧模型、最多派发几次，全靠模型自觉。

**DualScholar** 在本地内置了一套零第三方依赖的 Python 协作控制器：
- **双向发起**：在 Orca 的 GPT 或 Gemini 任一主窗口都能直接用，不切主窗口模型按钮。
- **按任务结构自动选路**：不再一味复核，支持**互补并行**（例如一边写实现、一边设计边界测试）、**分工接力**、**独立验算**与**交叉质询**。
- **过程透明、拒绝虚构共识**：开头说清分工与优势，后台任务直显模式与工作内容，结尾按真实回执生成「双模型协作纪要」。

---

## 一键安装 / Quick Install

### 方式一：Orca 推荐（一次接入 Codex + Antigravity 双入口）

```bash
curl -fsSL https://raw.githubusercontent.com/seven05723/dualscholar/main/install.sh | bash
```

脚本会将仓库克隆到 `~/.local/share/dualscholar`，自动创建以下两个软链接并做版本自检：
- `~/.codex/skills/dualscholar`
- `~/.gemini/config/skills/dualscholar`

### 方式二：通过 `npx skills` 安装

```bash
npx skills add seven05723/dualscholar
```

> 提示：若你的 Orca Antigravity 仅扫描 `~/.gemini/config/skills`，建议使用方式一，或手动将安装目录链接到该路径。

### 方式三：本地克隆安装

```bash
git clone https://github.com/seven05723/dualscholar.git
cd dualscholar
./install.sh --local
```

---

## 运行效果示例 / What It Looks Like

以一次**互补并行**（按统一接口实现模块 + 独立设计边界测试）为例，使用 DualScholar 时你会看到三处清晰信息：

### 1. 开头一句话：说清模式、分工依据与双方优势

> **【DualScholar · Auto → Parallel｜互补并行】** 动压换算接口已定，代码实现与边界用例可并行拆解：GPT 发挥数值类型防御与边界异常处理优势，按接口编写 `calc_q(rho, v)` 函数并拦截非法类型与非有限实数；Gemini 发挥物理工况与异常输入场景覆盖优势，独立设计常规工况、驻点及非法输入的 6 组验收用例，最后由主会话合并实测（预计派发 2 次）。

### 2. 后台任务标题：一眼看懂模式、模型与具体工作

```text
Parallel · GPT · 实现动压换算函数
Parallel · Gemini · 设计动压换算边界用例
```

### 3. 结尾「双模型协作纪要」：只记真实发生过的贡献与取舍

> **双模型协作纪要**
> - **GPT（工作助手）**：交付纯标准库 `calc_q(rho, v)` 实现，拦截 `bool`、`NaN`/`±inf` 与非正密度/负风速，并注明有限浮点乘法溢出时原表达式返回 `inf`。
> - **Gemini（工作助手）**：独立设计 6 组边界验收用例，并在未决项中指出对称异常参数与超大有限值平方溢出为 `inf` 的后置处理风险。
> - **合并与定稿**：两路独立交付，未追加追问。主会话合并实测确认原实现 12/12 输入校验通过，并采纳溢出风险提示补充 `isfinite` 结果校验，最终 13 组测试全部通过。

---

## 怎么用 / Usage

安装后**新开一个 Orca 对话**（GPT 或 Gemini 主窗口均可），直接以 `$dualscholar` 或 `/dualscholar` 开头输入任务：

| 场景 | 输入示例 | 自动/对应模式 |
|---|---|---|
| 自动选择模式 | `$dualscholar 检查这条实验耗时结论的分母口径，自动选择协作方式并说明理由。` | Auto 自动判断 |
| 互补并行（代码 + 测试） | `$dualscholar 按接口实现 CSV 解析函数并独立设计边界测试，由主会话合并实测。` | Parallel · 互补并行 |
| 分工接力 | `$dualscholar 分工接力。先由 Gemini 提取附件里的实验参数与单位，再交给 GPT 推导并验证。` | Relay · 分工接力 |
| 独立验算 | `$dualscholar 独立并行验算。Gemini 从定义解析推导，GPT 用数值与边界反例独立核验。` | Parallel · 独立验算 |
| 独立提案 | `$dualscholar 独立并行。双方各交一份架构方案，按可复现性、成本与风险比较。` | Parallel · 独立提案 |
| 交叉质询 | `$dualscholar 交叉质询。这组实验变化能否证明因果关系？双方独立列出最关键的反例与遗漏变量。` | Challenge · 交叉质询 |
| 查看/设置搭档偏好 | `$dualscholar 查看可用模型和推理档位` | 型号与偏好管理 |

> 普通聊天、引用或仅提及技能名不会自动触发；只有在你显式输入 `$dualscholar` 或 `/dualscholar` 时才会启用。

---

## 四种协作模式 / Modes

| 模式 | 适用场景 | 额外初始派发 |
|---|---|---|
| **Auto 自动判断** | 默认必协作，按最终交付目标与依赖关系自动选路；仅当主要目标是检查且已有可读原稿时才走独立复核。 | 0、1 或 2 |
| **Relay 接力复核** | 「分工接力」（上游整理证据 → 下游创作/实现）或「主创复核」（一方出稿 → 另一方独立挑错）。 | 1 |
| **Parallel 独立并行** | 并发启动两个新上下文，支持「独立提案」「独立验算」及按接口分拆的「互补并行」。 | 2 |
| **Challenge 交叉质询** | 双方先不预设立场独立判断关键前提与反例，确有实质分歧时再聚焦追问一次，允许有据保留分歧。 | 直接发起 2 |

---

## 运行前提与安全边界 / Prerequisites & Boundaries

### 运行前提
- 本机已安装 **Orca**，并配置好可用的 **Codex (GPT)** 与 **Antigravity (Gemini)** 代理
- **Python 3.9+**（纯标准库，零第三方依赖）
- 当前已在 **macOS** 完成 GPT / Gemini 双向实机验证（Linux 命令分支已预留，未全量实测）

### 控制器机制与边界说明
- **可核验控制**：一次性 `confirm` 防重派发、默认 6 次派发预算上限、多阶段授权 `ceiling` 继承、文件副本 SHA-256 校验、原生回执型号核验（不轻信标题或助手自称）。
- **无系统级沙箱**：跨模型材料隔离与工具只读限制依赖助手遵守提示词规则，本 Skill 不提供操作系统级沙箱；敏感或禁止跨端流转的材料请保留在单侧本地会话。
- **可选私有库补证**：当 Orca 原生回执缺少模型字段时，`scripts/identity.py` 会按 `ORCA_USER_DATA_PATH` 以只读模式（`?mode=ro`）查询本地会话元数据；若不可用则安全降级为人工核对。

---

## 本地测试 / Tests

本仓库自带 153 项离线单元测试（使用独立 fake Orca CLI，不启动真实助手、不消耗额度）：

```bash
python3 -B -m unittest discover -s tests -q
```

## License

[MIT](LICENSE)
