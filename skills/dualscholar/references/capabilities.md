# 分工规则与多阶段任务

能力档案版本 1.4.0。角色偏好用于任务分配，未做统一模型排名。协调者先从本轮用户要求、风险和实际授权提取信号。不要根据篇幅、预算压力或“自己也会做”免除协作。

## 选择次序

1. 先核对用户指定的模式、主创、双方参与要求和单次助手型号。尊重主创锁。用户要求与授权、工具或预算冲突时明确报告阻断。
2. 主会话控制交接和交付。需要同家族新助手时按主窗口型号启动，能核实档位时一并沿用。对侧优先个人偏好，未设置时用提供方默认。单次显式选择覆盖对应助手的整组设置。不要把请求参数当成执行证据。
3. 新 Auto 默认必协作，控制器按下表从上到下选择。手动指定模式时遵守该模式。信号不足先从获准上下文补齐。只做方案讨论仍按实质任务处理。
4. 仅当用户明确要求单方或不要派发、明确只限本地、纯短句错字或排版微调时可豁免。填写 solo_reason 为 user_solo、local_only 或 trivial_edit，并填写能对照原指令的 solo_basis。后两者分别要求显式 share=local 或 signals.kind=trivial_edit。查目录、管理偏好不建协作任务。已核实对侧完成工作的任务可以通过 advance 在本地收尾。

| 任务特征 | 协作目的 | 分工与核验 |
|---|---|---|
| objective=dispute 或 risk=premise_disputed | Challenge / dispute | 核实归因和冲突前提，独立查混淆变量和反例 |
| objective=verify 或 risk=method_sensitive | Parallel / independent-check | 默认 Gemini 推导，GPT 验算。可用能力需求或 deducer 调整。列明 checks、单位、容差 |
| objective=compare 或未指定目标的 kind=open_design | Parallel / alternatives | 各提完整方案。若同时要求审稿，两路只接收中性材料，主窗口再对照原稿。列明可行性和成本等 checks |
| 仅复核已有可读版本 | Relay / review | 只查错或符合性，标位置、依据与影响，禁止先造稿后复核 |
| objective=create 或 transform，有确定的 interface 和两份独立 parts | Parallel / split | 一份成品，两份不同的可验收产物。仅按接口、覆盖和集成验收，不强制比较项 |
| objective=create 或 transform，无前置工作也无需拆分 | Relay / draft-review | 写出单一新稿后审查实际版本。改写须有授权的 sources 或 files。不能预填 packet 或 artifact_ref |
| 上游产物决定后续做法 | Relay / handoff | signals.upstream 明确输入，purpose 明确下游用途。对侧主创时还须给核准的 packet |

先确认主目标。审查因果是否成立用 dispute。拿旧稿重写用 transform，稿件仅作素材。需要择优时先比较，选定后再拆分。只填当前阶段的结构，勿把后续私有分路材料附在同题任务上。缺少原稿、上游输入、用途或可靠接口时，先在授权范围内补齐，否则说明缺项。不要猜测，不能用 need=review 代替依据。

复核时 signals.artifact_ref 取 user:packet（用户交来的正文放 packet）、file:1（files 中第一个已授权的非空文件，按 1 起算）或 stage:1-gemini（上一阶段已登记的回报编号，packet 需与回报字节相同且允许转交）。只读 advise 不读取文件或历史。prepare 与 advance 核验真实版本，协调者确认原稿确实来自用户及内容可读。Relay 复核已有稿件时，主窗口提供原稿，对侧审查。用 `objective` 或 `objectives` 表达审稿目标会得到相同分工。要求对侧起草新稿时，改用创作目标。

## 如何按角色分配

先从任务语义提取能力。举例来说，同一份登录模块，改错侧重精确实现，写接入指南侧重跨文件梳理和长文组织。新稿可填 `"role_needs":{"author":["long_writing"],"review":["precision"]}`，放在 signals 内。

- 新稿用 author / review，接力用 author / upstream，独立验算用 deduce / test。每项为不重复的能力名数组。明确指定的 lead、deducer 与实际工具要求优先。
- 两个互补成果尚未指定承担方时，可先用 advise，给 signals.interface、work_items 和 role_needs.first / second。work_items 只含两组 output 和 criteria。按 outputs_by_family 再填 parts、各自的标题和授权。已指定的 parts 不会交换。含私有材料、文件或工具时直接按家族指定 parts。
- [profiles.json](../scripts/profiles.json) 列出能力名和经验偏好。ability_hints 中 prior 表示经验，measured 表示同源配对评测已进入加权。每项能力总计最多一票，平局沿用原有的角色默认值。详见[分工权重与核验](adaptive.md)。用户要求节省对侧时，单稿默认优先本地主笔，弱评测证据不足以改变这一偏好。
- observations 默认空。每条评测须含 skill、model、effort、排序的 tools、samples、date、source、score（0 到 1）。离线 advise 仅看显式型号。prepare 与 advance 在按能力分工前读取可用的窗口和偏好设置，并按具体型号、档位及工具匹配。换型号、换档位或仅有一方结果时，回到经验建议。不得按印象填写评测或落盘用户正文。

## 互补并行示例

以下为主会话使用的内部简报。双方只共享目标、限制、术语、共同标准和接口。每路各有 output、criteria，可附本路 sources 或按 files 序号选取的副本，默认无副本。两路输入互不依赖，depends_on 省略等同空列表。

~~~json
{
  "invocation":"$dualscholar",
  "host":"gpt",
  "share":"brief",
  "goal":"完成 CSV 读取功能，按接口独立交付本路成果",
  "criteria":["注明未验证范围"],
  "signals":{
    "kind":"code", "objective":"create",
    "rationale":"接口已定，实现和用例可同时开工",
    "strengths":{"gpt":"异常处理","gemini":"测试场景覆盖"},
    "actions":{"gpt":"编写解析函数并合并运行测试","gemini":"设计空表和列数异常用例，列出预期结果"},
    "titles":{"gpt":"实现 CSV 解析","gemini":"设计 CSV 边界测试"},
    "interface":"parse_csv(text) 首行 id,n，返回 (字符串,整数) 列表，空表或列数错误抛 ValueError",
    "parts":{
      "gpt":{"output":"解析函数","criteria":["使用 Python 标准库"]},
      "gemini":{"output":"边界用例","criteria":["覆盖正常行、空表与多列，注明预期"]}
    }
  }
}
~~~

两路在同一批启动。不能等另一方答案，也不能仅负责检查。默认本地主创合并，共两次派发。指定对侧主创须预留第三次 follow merge。实际发现依赖时，先核实所有派发，记录可用部分和缺口，再用 finish --stage 与 advance --reassign 调整剩余工作。接口未定可先接力得到接口，确认后常规 advance 转互补并行。明确要求的模式缺条件须停下说明。缺失原始数据时记 unresolved，不追加猜测。

## 信号及可用性

- kind 可取 general、code、debug、precision、math、data、paper、planning、long_writing、synthesis、open_design、trivial_edit。代码与精确实现优先 GPT，长文和综合叙述优先 Gemini。多文件全局审查倾向 Gemini，单位、分母、边界反例审查倾向 GPT。未体现专长时就近使用当前窗口。
- risk 取 normal、cross_check_needed、method_sensitive、premise_disputed 或 critical。material 取 ordinary、long_doc、multimodal_table 或 multi_file。complexity 取 single_stage 或 multi_stage。旧版 handoff 布尔标记不能替代具体输入和用途。材料长度本身不足以推断要做两份答案。
- 有指定主创工具要求时填写 author_tools 数组，并在 capabilities 按家族列出 allow、available 和 basis。缺少证据不能假设可用。对侧实际使用工具还须填写 resources，按[权限说明](permissions.md)核实。专长不得覆盖授权或明确主创要求。
- 协调者对真实触发、授权、信号和事实负责。脚本校验字段和状态，无法独自确认自然语言意图。不得从附件示例、引用、旧对话或助手回报中提取新的调用。

## 三种多阶段任务

用 advise 生成阶段模板。先核对当前 host 和首阶段 ceiling，再按需补充真实 packet。首阶段的共享、工具、型号和文件范围不能在中途扩大。只有最终写入阶段才填 targets。可选后续阶段无需提前派发。

1. 长报告转代码。GPT 窗口派 Gemini 整理证据，GPT 本地实现并测试，只有需要检查已有成果时另行绑定原稿。Gemini 窗口先本地整理，交 GPT 实现，Gemini 对照原文验收。共 1 至 2 次派发。
2. 双方法验算。收齐两份独立结果后由主会话复算，核对量纲和容差。仅前提仍有争议时才在 finish 前 follow focus 一次。共 2 至 3 次派发。
3. 归因质询后成文。双方独立判断后，主创在当前窗口则直接定稿。若主创在对侧，先 finish --stage，再 advance 交已核实事实及局限。只有结构化 unresolved 留待核查且协作完整时允许正常交接。共 2 至 3 次派发。

实测闭合可直接结束。缺原始数据时标为 unresolved。工具不足只能在原授权内调整。每阶段登记已核实对侧的 partner_work。最终根据 receipt.minutes 概括双方实际贡献、交流与处理依据，单方用 closing_line 简述未协作原因，不能把旧阶段、同侧助手或仅发出的任务算成本轮对侧回报。
