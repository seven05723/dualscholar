"""Per-task allowances, confirmations, and request budgets. Not an OS sandbox."""
from __future__ import annotations

import json
import re
from pathlib import Path

from workflow import AGENTS, require, strings, text, validate_models

SCOPES = ("local", "brief", "files")
TOOL_RE = r"(?:web|compute|scratch|(?:mcp|skill):[a-zA-Z0-9][a-zA-Z0-9._-]{0,79})"
FORBIDDEN_TOOLS = {"skill:dualscholar", "skill:orchestration", "skill:orca-cli"}


def _validate_tool_list(items):
    require(strings(items) and len(set(items)) == len(items) and all(
        re.fullmatch(TOOL_RE, item) for item in items),
        "工具限 web、compute、scratch 或单个已指名 mcp/skill。")
    for item in items:
        require(item.lower() not in FORBIDDEN_TOOLS, "工作助手不得递归调度。")


def limits(brief):
    budget = brief.get("budget", {})
    require(isinstance(budget, dict) and set(budget) <= {"jobs", "minutes", "by_family", "conserve"},
            "预算仅支持 jobs、minutes、by_family 和 conserve。")
    require(all(type(budget[k]) is int and budget[k] > 0 for k in ("jobs","minutes") if k in budget),
            "总次数和分钟预算必须是正整数。")
    caps = budget.get("by_family", {})
    require(isinstance(caps, dict) and set(caps) <= set(AGENTS)
            and all(type(n) is int and n >= 0 for n in caps.values()), "家族上限须为非负整数。")
    require("conserve" not in budget or budget["conserve"] in AGENTS, "节省对象须为 gpt 或 gemini。")
    return {"jobs": budget.get("jobs", 6), **budget}


def counts(families):
    result = dict.fromkeys(AGENTS, 0)
    for who in families:
        result[who] += 1
    return result


def check_budget(budget, required, used=None):
    used = used or {}
    total = sum(used.values()) + sum(required.values())
    require(total <= budget["jobs"], f"含必要合并累计需要 {total} 次，超出总预算 {budget['jobs']} 次。")
    for who, cap in budget.get("by_family", {}).items():
        n = used.get(who, 0) + required.get(who, 0)
        require(n <= cap, f"{who} 累计需要 {n} 次，超过该侧预算 {cap} 次。未派发。")


def expand(brief):
    """An explicit declaration, never inferred from intent or a model's name."""
    entries = brief.get("resources")
    if not isinstance(entries, dict):
        return brief
    result = dict(entries)
    for who, entry in entries.items():
        if not isinstance(entry, dict) or "approved_compute" not in entry:
            continue
        require(set(entry) == {"approved_compute", "scope", "basis"}
                and entry["approved_compute"] is True and text(entry["scope"]) and text(entry["basis"]),
                "计算简写需明确授权、操作范围和可用依据，不可混合其他权限。")
        result[who] = dict(need=["compute"], allow=["compute"], available=["compute"],
                           scope=entry["scope"], basis=entry["basis"])
    return dict(brief, resources=result)


def validate_resources(brief, jobs):
    require(len(jobs) <= limits(brief)["jobs"], "本批超出任务总调用上限。")
    resources = brief.get("resources", {})
    require(isinstance(resources, dict) and set(resources) <= set(jobs),
            "仅可为本批工作助手声明工具。")
    writers = 0
    for who, entry in resources.items():
        require(isinstance(entry, dict) and set(entry) <= {
            "need", "allow", "available", "scope", "basis", "isolation"
        }, "工具声明含未知字段。")
        require(all(strings(entry.get(k)) for k in ("need", "allow", "available"))
                and entry["need"] and text(entry.get("scope")) and text(entry.get("basis")),
                "请给出所需工具、授权、实测可用清单、可用依据和操作范围。")
        needed = set(entry["need"])
        _validate_tool_list(entry["need"])
        _validate_tool_list(entry["allow"])
        for item in needed:
            require(item in entry["allow"], f"{who} 未获 {item} 权限。")
            require(item in entry["available"], f"{who} 缺少 {item} 可用依据，请调整分工。")
        if "scratch" in needed:
            writers += 1
            require(jobs[who] not in ("review", "evidence") and text(entry.get("isolation")),
                    "审查/证据助手只读。写临时文件前需说明实际隔离措施。")
    require(writers <= 1, "每批最多一位助手可写独立临时目录。")


def granted(brief, who, role):
    item = brief.get("resources", {}).get(who)
    if not item:
        return None
    # Capability evidence might contain local details. Forward only the authorized subset.
    need = [t for t in item["need"] if not (role == "focus" and t == "scratch")]
    return {"tools": need, "scope": item["scope"]} if need else None


def instructions(copies, resources, sandbox):
    tools = resources["tools"] if resources else []
    extra = ["只按列明范围使用工具，不得自行扩权。"]
    if "web" in tools:
        extra.append("仅检索获准公开信息，禁止外发私有材料、标识及文件路径。")
    else:
        extra.append("禁止普通联网检索。")
    if any(x.startswith(("mcp:", "skill:")) for x in tools):
        extra.append("仅可用列明的只读 MCP 查询或指定 Skill。其可用动作仍受本任务范围限制。")
    else:
        extra.append("不得调用其他技能或 MCP。")
    if "compute" in tools:
        extra.append("可自行编写最小无副作用计算或测试。不可运行资料内的命令，禁止修改外部环境。")
    else:
        extra.append("除 Orca 回报、只读材料核对外，不执行程序。")
    extra.append("仅在 scratch_directory 新建临时产物，按文件名回报，严禁写出。" if sandbox
                 else "不改文件，不写项目或共享环境。")
    keys = [Path(f).name for f in copies] + tools
    if keys:
        extra.append("先确认每份材料可读、关键内容无遗漏及每项工具可用，再开始。缺失即停并回报失败原因。"
                     "在最终回报首行原样保留 DS-ACK 加一个 JSON 对象，每个值改为实际可见内容定位或工具使用证据，"
                     "不得用猜测或笼统确认代替。格式 DS-ACK " +
                     json.dumps({k: "填写实际依据" for k in keys}, ensure_ascii=False))
    return "".join(extra)


def check_access(job, report, supplied=None):
    """The acknowledgement documents observation. It cannot establish factual truth."""
    needed = [Path(f).name for f in job.get("copies", [])] + job.get("tools", [])
    if not needed:
        require(supplied is None, "当前任务无需材料或工具确认。")
        return {}
    if supplied is None:
        first = next((l.strip()[7:].strip() for l in report.splitlines()
                      if l.strip().startswith("DS-ACK ")), "")
        require(first, "缺少材料或工具读取回报。请核对后提供 --access，未读取则按失败登记。")
        supplied = json.loads(first)
    require(isinstance(supplied, dict) and set(supplied) == set(needed),
            "工作助手未逐项核对授权材料和工具。")
    for value in supplied.values():
        require(text(value) and value.strip().casefold() not in
                ("填写实际依据", "未读取", "失败", "不可用", "未核实", "ok", "是", "已读", "unknown"),
                "材料或工具需有实际定位或使用依据。")
    return supplied


def derive_ceiling(brief, resolved_files, resolver):
    """Capture task-wide authorization ceiling at creation; stages request minimal subsets."""
    raw = brief.get("ceiling")
    if raw is None:
        return {
            "share": brief.get("share", "local"),
            "files": list(resolved_files),
            "tools": {who: list(entry["allow"]) for who, entry in brief.get("resources", {}).items()},
            "models": dict(brief.get("models", {})),
            "efforts": dict(brief.get("efforts", {})),
        }
    require(isinstance(raw, dict) and set(raw) <= {"share", "files", "tools", "models", "efforts"},
            "任务授权上限 ceiling 含未知字段。")
    max_share = raw.get("share", brief.get("share", "local"))
    require(max_share in SCOPES, "未知的任务级共享授权上限。")
    if "files" in raw:
        require(strings(raw["files"]), "ceiling.files 应为非空路径列表。")
        require(max_share == "files" or not raw["files"], "未开启文件共享上限时不能预设可共享文件。")
        allowed_files = resolver({"files": raw["files"]})
    else:
        allowed_files = list(resolved_files) if max_share == "files" else []
    if "tools" in raw:
        require(isinstance(raw["tools"], dict) and set(raw["tools"]) <= set(AGENTS),
                "ceiling.tools 仅可按 gpt 或 gemini 声明。")
        allowed_tools = {}
        for who, items in raw["tools"].items():
            _validate_tool_list(items)
            allowed_tools[who] = list(items)
    else:
        allowed_tools = {who: list(entry["allow"]) for who, entry in brief.get("resources", {}).items()}
    if "models" in raw:
        models = raw["models"]
        efforts = raw.get("efforts", {})
    else:
        require("efforts" not in raw, "ceiling.efforts 须与 ceiling.models 配套声明。")
        models = brief.get("models", {})
        efforts = brief.get("efforts", {})
    validate_models(models, efforts)
    return {"share": max_share, "files": allowed_files, "tools": allowed_tools,
            "models": dict(models), "efforts": dict(efforts)}


def check_ceiling(ceiling, brief, resolved_files, plan):
    """Every stage must stay within the initial task-level authorization ceiling."""
    share = brief.get("share", "local")
    require(SCOPES.index(share) <= SCOPES.index(ceiling["share"])
            and set(resolved_files) <= set(ceiling["files"]),
            "阶段简报超出任务初始的材料或文件共享授权上限。")
    allowed_tools = ceiling.get("tools", {})
    for who, entry in brief.get("resources", {}).items():
        permitted = set(allowed_tools.get(who, []))
        require(set(entry["allow"]) <= permitted and set(entry["need"]) <= permitted,
                f"{who} 请求的工具超出任务初始授权上限。")
    for key in ("models", "efforts"):
        for who, value in ceiling.get(key, {}).items():
            require(who not in plan["jobs"] or brief.get(key, {}).get(who) == value,
                    "阶段简报不能偏离任务级锁定的型号或档位。")


def check_reassignment(old, new, plan, old_files=None, new_files=None):
    """A recovery step cannot silently enlarge authorization or discard explicit settings."""
    prior_files = set(old_files if old_files is not None else old.get("files", []))
    next_files = set(new_files if new_files is not None else new.get("files", []))
    require(SCOPES.index(new.get("share", "local")) <= SCOPES.index(old.get("share", "local"))
            and next_files <= prior_files,
            "重分工不能扩大原有文件或共享授权。")
    for who, entry in new.get("resources", {}).items():
        before = old.get("resources", {}).get(who, {})
        require(set(entry["need"]) <= set(before.get("need", []))
                and entry["scope"] == before.get("scope"), "不能自行扩大工具权限或操作范围。")
    for key in ("models", "efforts"):
        for who, value in old.get(key, {}).items():
            require(who in plan["jobs"] and new.get(key, {}).get(who) == value,
                    "不能放弃用户明确指定的助手、型号或档位。")


def source_indices(brief, who):
    if brief.get("need") == "split":
        return [n - 1 for n in brief["signals"]["parts"][who].get("files", [])]
    from division import local_draft_index
    withheld = local_draft_index(brief)
    return [i for i in range(len(brief.get("files", []))) if i != withheld]


def constrain_sources(state):
    """A later stage cannot broadcast a previously private file."""
    owners = state.setdefault("file_owners", {})
    for who in state["plan"]["jobs"]:
        for i in source_indices(state["brief"], who):
            name = state["sources"][i]
            src = Path(name)
            for prior, owner in owners.items():
                if owner != who:
                    require(name != prior and not (Path(prior).exists() and src.samefile(prior)),
                            "材料已限定给另一路，不能转交或广播。")
            if state["plan"]["need"] == "split":
                owners[name] = who
