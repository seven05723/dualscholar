# DualScholar 1.4.1 自适应协作

用户仍然只需引用技能并描述科研任务。协调者把语义、风险和权限写进简报，Python 控制器比较分工并检查约束。以下字段由协调者负责填写。所有示例均为离线示意。

## 同时有几项目标时

例如用户说「审一下论文方案，判断现有数据能不能支持因果结论」。把核对原稿和判断因果都保留在目标里。以下简报可以交给 `advise --task` 检查。

```json
{
  "invocation": "$dualscholar",
  "host": "gpt",
  "goal": "审查论文方案，判断现有数据能否支持因果结论",
  "criteria": ["标出混淆因素与缺少的对照", "指出原稿需要修改的表述"],
  "share": "brief",
  "sources": ["两组采用不同抽样方法，只有各组均值"],
  "checks": ["两组是否可比"],
  "signals": {
    "objectives": ["review", "dispute"],
    "difficulty": "complex",
    "validation": {"两组是否可比": "source"}
  }
}
```

Auto 优先安排 Challenge，独立审视能否比较，再由主会话对照原稿。没有原稿时，只能交付证据判断，稿件修改须保留未决。旧字段 `objective` 可与 `objectives` 合用。争议优先于独立复算，两者优先于普通审稿。手动指定模式直接遵守。计划中 `objectives` 列出全部目标，当前阶段只选一种协作方式，后续阶段按实际依赖安排。多目标任务会列出 `objective_checks`。如果风险信号改变首阶段分工，仍须核对用户原本要的成果。例如要求写讨论段，先核查归因后还要验收 `objective:create`。只查清归因时，讨论段仍列为未完成。按下方规则逐项验收。

审稿转入独立判断时，原稿留在主窗口。正文用 `artifact_ref=user:packet`，文件用 `artifact_ref=file:1` 绑定清单中第一个文件。其余 `files` 和 `sources` 只放获准的中性材料。两路助手及后续追问都不会收到绑定的原稿文件。普通 Relay 复核仍会发送待审稿。分工接力和互补并行不接收待审版本引用，若同时要求审稿，须在后续复核阶段绑定原稿并验收。

没有中性材料时，先补充数据。独立提案、独立验算和交叉质询都会比对本任务各阶段已登记的稿件摘要，拦截与原稿字节相同的附件、整条材料或追问。恢复旧批次后，派发前还会重查实际简报。摘录、改写或题面里的暗示仍需协调者检查。

用户要求单方复核时，保留 `review` 目标，用同样的方式绑定正文或获准文件。主窗口自行核对并登记 `objective:review`，不派发助手。缺稿时保留未决项。

### 复合任务如何验收

上述任务在 verification 中既要给出「两组是否可比」的来源证据，也要分别登记两个交付目标。没有原稿时，下列记录会保留 open。示意摘录只对应示例简报。

```json
{
  "两组是否可比": {"method":"source","locator":"简报材料第 1 项","excerpt":"两组采用不同抽样方法","evidence":"两组抽样方法不一致"},
  "objective:dispute": {"method":"source","evidence":"组均值无法排除抽样差异，不能据此确定因果关系"},
  "objective:review": {"method":"unresolved","evidence":"尚未取得论文方案原稿"}
}
```

遗漏的目标会自动记为 unresolved。审稿目标须有实际绑定的稿件。取得原稿后可以在新阶段绑定并核验，在 verification 中补上同名项目并在 decisions 记录补证依据。已绑定的原稿须与先前版本一致。缺少原稿时，后续另写的新稿及其复核记录不能消除原有缺口。后续阶段不能更换同一核验项的类型。不同的核验需求使用不同名称。

## 如何解释角色选择

- `advise` 只使用简报中的显式设置。按 `role_needs` 分工时，`prepare --preview-only` 和 `advance` 先解析候选型号，再对照能力档案。临时选型覆盖原有整组偏好。档位或型号未知、工具不匹配、缺少同源记录时保留经验判断。
- 用 `decision`、`jobs`、`lead` 和 `ability_hints` 说明为什么这样分工。候选信息只保留在本地。执行后仍按回执验证真实身份。能力档案沿用 1.4.0 的 12 项经验偏好，尚未录入配对评测分数。
- 每项能力总计一票。两侧有效样本数的较小值为 n，得分绝对差为 d。n 小于 3 或 d 小于 0.02 时，全部使用经验。其余情况下评测占比为 `n/(n+1) × min(1, d/0.2)`，余量归经验。第二角色的优势支持另一方承担第一角色。分差使用十进制比较。用户明确要求节省对侧时，只有支持对侧主创的评测权重减去支持本地主创的权重超过半票，才允许自动起草分工偏离该偏好。明确指定和工具权限仍优先。阈值是暂定的工程规则，未校准为置信度。

## 执行深度和证据

`signals.difficulty` 取 simple、normal 或 complex。风险与难度共同确定最低深度，`signals.depth` 可以提高要求。深度改变工作指引和验收标准，保留原来的四种协作模式、派发上限与授权。

| 深度 | 触发条件 | 要求 |
|---|---|---|
| light | 简单且风险普通 | 定点检查，不扩写无关内容 |
| standard | 常规任务 | 按交付条件检查 |
| deep | 复杂、多阶段、方法敏感或有前提争议 | 核对假设、反例、可复现步骤 |
| strict | risk 设为 critical 或显式指定严格 | 每个 checks 项目必须预先声明 validation |

在 `signals.validation` 中把核验项名称映射到下列类型。严格模式必须覆盖全部 checks。结果按[验收指南](verification.md)写入 verification，每项仍要有 evidence。未通过或缺证据时用 unresolved 并保留缺口。同名项目跨阶段补证时沿用原类型。

| 类型 | method | 补充字段 |
|---|---|---|
| number | calculation | observed、reference、atol 为有限数值，unit 写统一单位。绝对差不得超过非负容差 |
| units | calculation | actual_dim、expected_dim 为相同的非零整数指数表。速度写作 `{"L":1,"T":-1}`，无量纲用空对象。基本量键为 M、L、T、I、Theta、N、J |
| source | source | locator 明确原文位置，excerpt 记录对应短摘录 |
| test | test | command、result 记录执行内容与结果，passed 为 true |

控制器只比对已提交的数值和量纲，检查引用和测试记录是否完整。协调者必须实际查证原文、独立复算并检查容差依据。回报中的命令文本不会自动执行。

单方任务也记录 `files` 中每个原件的版本，无须为此派发助手。阶段切换、正式交付、最终验收和封存都会检查本轮及此前阶段留存的原件、副本和有效回报摘要。输入变更后须基于新版本重新准备任务，不能用旧回执确认新结论。

## 何时继续

运行 `assess RUN --feedback FILE`。命令只读，返回建议与本次派发数 0。反馈由协调者按真实情况填写，不能用建议代替派发或验收。

- `{"event":"conflict","target":"gemini","expected":"从原文核对分组依据"}` 可以建议 focus。correction 还须给 issue，按权限交原主创 revise。有必要合并时先 merge。
- `method_failed` 先说明预期新增证据并登记阶段结果，再附 `next_brief` 预检一次计划外重分工。当前阶段已声明 `targets` 时不能转为中间阶段登记，`assess` 会保留 `unresolved` 并提示正式交付阶段限制。预检和 `advance --reassign` 都会解析模型偏好，并核对预算、主创锁和权限。偏好无法解析时先处理提示，预检不会派发。
- missing_data 或没有新增证据时保留缺口。状态不明走 recover，不能重发。`sufficient` 在登记前提示核验。登记后有未决项时返回 `unresolved` 和缺口，全部通过才建议封存。切换阶段时查看 `transition.pending_checks` 了解交接时未完成的项目，最新结果以本阶段回执为准。
- 仅对已登记、版本未变且身份已核实的阶段，用 review_scope、stage_receipt.review_key、changed 列表和 dependencies 全量依赖表提示复查范围。变化项、本阶段或前序仍待补证的同名未决项及其下游进入 recheck，其余仅列为 reference_only。缺少依赖、材料或草稿发生变化时，重新绑定并核验。不要把旧回执复制到新稿充当验收。
