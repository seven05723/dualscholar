# DualScholar

> 在 Orca 的 **GPT** 或 **Gemini** 主会话中，手动发起双模型（GPT + Gemini）结构化协作的 Agent Skill。  
> Structured GPT + Gemini collaboration skill for local Orca sessions (Auto / Relay / Parallel / Challenge).

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

## 一键安装 / Quick Install

### 方式一：Orca 推荐（自动接入 Codex + Antigravity 双入口）

```bash
curl -fsSL https://raw.githubusercontent.com/seven05723/dualscholar/main/install.sh | bash
```

脚本会将仓库克隆到 `~/.local/share/dualscholar`，自动创建以下两个软链接并校验版本：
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

## 运行前提 / Prerequisites

- 本机已安装 **Orca**，并配置好可用的 **Codex (GPT)** 与 **Antigravity (Gemini)** 账号/代理
- **Python 3.9+**（纯标准库，零第三方依赖）
- 当前已在 **macOS** 环境完成双向实机验证（Linux 命令行分支已预留，未全量实测）

---

## 怎么用 / Usage

安装后**新开一个 Orca 对话**（GPT 或 Gemini 主窗口均可），直接以 `$dualscholar` 或 `/dualscholar` 开头输入任务：

| 场景 | 输入示例 |
|---|---|
| 自动选择模式 | `$dualscholar 检查这条实验耗时结论的分母口径，自动选择协作方式并说明理由。` |
| 互补并行（代码 + 测试） | `$dualscholar 按接口实现 CSV 解析函数并独立设计边界测试，由主会话合并实测。` |
| 分工接力 | `$dualscholar 分工接力。先由 Gemini 提取附件里的实验参数与单位，再交给 GPT 推导并验证。` |
| 独立验算 | `$dualscholar 独立并行验算。Gemini 从定义解析推导，GPT 用数值与边界反例独立核验。` |
| 交叉质询 | `$dualscholar 交叉质询。这组实验变化能否证明因果关系？双方独立列出最关键的反例与遗漏变量。` |
| 查看/管理搭档模型偏好 | `$dualscholar 查看可用模型和推理档位` |

> 普通聊天、引用或仅提及技能名不会自动触发；只有显式输入 `$dualscholar` 或 `/dualscholar` 时才启用。

---

## 四种协作模式 / Modes

| 模式 | 说明 |
|---|---|
| **Auto 自动判断** | 默认必协作，按交付目标与依赖关系自动选路；仅当主要目标是检查且已有可读原稿时才走独立复核。 |
| **Relay 接力复核** | 支持「分工接力」（上游整理证据 → 下游创作/实现）与「主创复核」（一方出稿 → 另一方独立挑错）。 |
| **Parallel 独立并行** | 并发启动两个新上下文：支持「独立提案」「独立验算」和按统一接口拆分的「互补并行」。 |
| **Challenge 交叉质询** | 双方先独立判断关键命题与反例，有实质分歧时聚焦追问一次，允许有据保留分歧。 |

---

## 特性与安全边界 / Highlights & Boundaries

- **透明协作展示**：开场一句话说明模式、分工依据、双方优势与产物；后台任务标题直显模式与本路任务；结尾附「双模型协作纪要」，未追问不虚构“双方讨论达成共识”。
- **可核验的本地控制器**：一次性 `confirm` 防重派发、预算上限（默认 6 次）、阶段授权 `ceiling` 继承、文件副本 SHA-256 校验、原生回执型号核验（不轻信标题或模型自称）。
- **无系统级沙箱**：跨模型材料隔离与工具只读限制依赖助手遵守提示词规则，本 Skill 不提供操作系统级沙箱。敏感或禁止跨端流转的材料请保留在单侧本地会话。
- **可选私有库补证**：当 Orca 原生回执缺少模型字段时，`scripts/identity.py` 会按 `ORCA_USER_DATA_PATH` 以只读模式（`?mode=ro`）查询本地会话元数据；若不可用则安全降级为人工核对。

---

## 本地测试 / Tests

本仓库自带 153 项离线单元测试（使用独立 fake Orca CLI，不启动真实助手、不消耗额度）：

```bash
python3 -B -m unittest discover -s tests -q
```

## License

[MIT](LICENSE)
