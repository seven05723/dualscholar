"""Deterministic routing for coordinator-supplied signals. No provider calls or user material reads."""
from workflow import AGENTS, DEFAULT_NEED, NEEDS, max_calls, partner, plan, require, strings, text

from abilities import PREFERRED, PROFILE as CONFIG, allocation

PROFILE = CONFIG["revision"]
OPTIONS = {
    "kind": ("general", "code", "precision", "long_writing", "synthesis", "open_design",
             "trivial_edit", "math", "data", "paper", "planning", "debug"),
    "risk": ("normal", "cross_check_needed", "method_sensitive", "premise_disputed", "critical"),
    "material": ("ordinary", "long_doc", "multimodal_table", "multi_file"),
    "complexity": ("single_stage", "multi_stage"),
}


def decide(b, mode, host, *, reviewed=False, v12=False, candidates=None):
    import division
    s = b.get("signals", {})
    require(isinstance(s, dict) and set(s) <= set(OPTIONS) | (set() if v12 else division.FIELDS) | {"author_tools", "capabilities", "handoff"},
            "任务特征 signals 含未知字段。")
    for k, choices in OPTIONS.items():
        require(k not in s or s[k] in choices, f"未知信号 {k}。")
    require(type(s.get("handoff", False)) is bool, "handoff 需为布尔值。")
    kind, risk = s.get("kind"), s.get("risk")
    other = partner(host)
    solo = b.get("solo_reason")
    if "solo_reason" in b or "solo_basis" in b:
        require(solo in ("user_solo", "local_only", "trivial_edit") and text(b.get("solo_basis")),
                "单方需给出合法 solo_reason 和实际依据 solo_basis。")
        require(mode == "auto" and b.get("need", "none") == "none"
                and b.get("lead", "auto") in (host, "auto"), "单方理由和明确分工冲突。")
        if solo == "local_only":
            require(b.get("share") == "local", "仅本地须明确 share=local。")
        if solo == "trivial_edit":
            require(kind == "trivial_edit" and risk in (None, "normal")
                    and not any(b.get(k) for k in ("checks", "files", "resources", "packet"))
                    and s.get("complexity", "single_stage") == "single_stage"
                    and s.get("material", "ordinary") == "ordinary" and not s.get("handoff") and not division.FIELDS.intersection(s),
                    "只有明确的简单文字微调可以豁免。")
        if not b.get("both"):
            return "none", host, solo
        require(solo == "local_only", "明确双模型要求与单方冲突。")
    elif b.get("need") == "none" and not b.get("both"):
        require(reviewed and mode == "auto" and b.get("share") == "local"
                and b.get("lead", "auto") in (host, "auto"), "单方收尾须有已核实的对侧回报。")
        return "none", host, "已协作，本地收尾"

    need = b.get("need")
    if not v12:
        need, basis = division.select(b, mode)
    elif mode != "auto":
        need = need if need is not None else DEFAULT_NEED[mode]
        basis = "明确指定模式"
    elif risk == "premise_disputed":
        need, basis = "dispute", "前提或归因存在争议"
    elif risk == "method_sensitive":
        need, basis = "independent-check", "需按不同方法独立验算"
    elif kind == "open_design":
        need, basis = "alternatives", "独立提出并比较方案"
    elif s.get("handoff") or (s.get("material") in ("long_doc", "multimodal_table")
                            and (kind in PREFERRED or s.get("complexity") == "multi_stage")):
        need, basis = "handoff", "材料提取与下游产出分工"
    elif need and need != "none":
        basis = "按协作目的分工"
    else:
        need, basis = "review", "实质任务默认独立复核"
    require(need in NEEDS and need != "none", "无效协作目的。")
    lead = b.get("lead", "auto")
    if lead == "auto" and not v12 and need in ("draft-review", "handoff"):
        lead, _ = allocation(b, need, host, candidates)
    elif lead == "auto" and not v12 and need == "split":
        lead = host
    elif lead == "auto" and not v12 and need == "review" and (
            mode == "auto" or "packet" in b or "artifact_ref" in s or "review" in division.objectives(s)):
        lead = host
    elif lead == "auto":
        lead = ("open" if NEEDS[need] in ("parallel", "challenge") else
                PREFERRED.get(kind) or PREFERRED.get(b.get("focus")) or
                ("gpt" if (need == "handoff" and s) or s.get("material") == "multi_file" else host))
    tools, caps = s.get("author_tools", []), s.get("capabilities", {})
    require(strings(tools) and isinstance(caps, dict) and set(caps) <= set(AGENTS), "无效主创工具要求。")
    if tools:
        require(isinstance(b.get("resources", {}), dict) and
                isinstance(b.get("resources", {}).get(other, {}), dict), "无效资源声明。")
        eligible = []
        for who, cap in caps.items():
            require(isinstance(cap, dict) and all(strings(cap.get(k)) for k in ("allow", "available"))
                    and text(cap.get("basis")), "缺少权限及可用性依据。")
            if set(tools) <= set(cap["allow"]) & set(cap["available"]):
                eligible.append(who)
        if b.get("lead", "auto") == "auto" and lead not in eligible and eligible:
            lead = host if host in eligible else eligible[0]
        require(lead in eligible, "指定主创缺少工具权限或可用依据。")
        if lead == other or NEEDS[need] in ("parallel", "challenge"):
            require(set(tools) <= set(b.get("resources", {}).get(lead, {}).get("need", [])),
                    "后台主创还需在 resources 明确本阶段授权。")
    if need == "draft-review" and lead == host and b.get("budget", {}).get("conserve")==other:
        basis += "，对侧仅做定向复核"
    return need, lead, basis


def advise(task, *, candidates=None):
    """Return templates, never manufacture evidence, authority or a review packet."""
    import permissions
    require(isinstance(task, dict) and task.get("host") in AGENTS, "请明确 host。")
    b = dict(task)
    host, other = b["host"], partner(b["host"])
    s = b.get("signals", {})
    try:
        b = permissions.expand(b)
        permissions.limits(b)
        p = plan(b, preview=True, candidates=candidates)
        require(not p["blocked"], "缺少跨模型共享授权。")
        ceiling = permissions.derive_ceiling(b, b.get("files", []), lambda x: x["files"])
        permissions.check_ceiling(ceiling, b, b.get("files", []), p)
        b["ceiling"] = ceiling
        need, lead = p["need"], p["lead"]
        stages = [{"action": "prepare", "brief": b, "jobs": p["jobs"],
                   "needs_packet": p["needs_packet"]}]
        plans = [p]
        calls = limit = p["estimated_calls"]
        if p.get("awaiting_draft"):
            stages.append({"action":"在本轮 draft_path 写入获准正文，再 bind-draft 并预览复核简报"})
        if p.get("merge_required"):
            stages.append({"action":"收齐后 follow merge", "to":lead})
        stop = ["实测闭合后 finish，已登记阶段可 seal", "缺数据保留 unresolved，不追加猜测"]
        expected = p["estimated_by_family"].copy()
        budget = permissions.limits(b)
        if need == "draft-review" and lead != host:
            stages.append({"action":"核查主创回报，按原文摘要登记核查依据"})
            if limit < budget["jobs"] and expected[other] < budget.get("by_family", {}).get(other, budget["jobs"]):
                limit += 1
                stop.append("仅有实质问题时可交原主创修订一次，修订稿须重新核查")
        if s.get("complexity") == "multi_stage":
            def followup(action, purpose, author):
                nonlocal limit
                if limit >= permissions.limits(b)["jobs"]:
                    stop.append("调用预算不足，禁止追加派发")
                    return False
                nxt = {k: v for k, v in b.items() if k in
                       ("invocation", "host", "goal", "criteria", "locked_lead", "limits", "terms")}
                nxt.update(stage=action, mode="relay", need=purpose, lead=author, share="brief")
                for k in ("models", "efforts"):
                    if other in ceiling[k]:
                        nxt[k] = {other: ceiling[k][other]}
                require(not b.get("locked_lead") or author == lead, "不能更换锁定主创。")
                check = plan(nxt, preview=True)
                permissions.check_ceiling(ceiling, nxt, [], check)
                for who, n in check["estimated_by_family"].items():
                    expected[who] += n
                permissions.check_budget(budget, expected)
                plans.append(check)
                stages.append({"action": "advance", "brief": nxt, "jobs": check["jobs"],
                               "needs_packet": check["needs_packet"]})
                limit += 1
                return True

            if need == "handoff":
                if host != lead:
                    stages.insert(0, {"action": "本地提取并核对，填入 packet"})
                    stages.append({"action": "本地对照来源验收"})
                else:
                    stages.append({"action": "本地实现并测试"})
                    stop.append("仅需审查已有版本时，另行绑定待审件")
            elif need == "independent-check":
                stages.append({"action": "本地复算并核对量纲及容差"})
                if limit < budget["jobs"] and any(expected[w] < budget.get("by_family", {}).get(w, budget["jobs"]) for w in AGENTS):
                    stages.append({"action": "仅前提仍冲突时在 finish 前 follow focus 一次"})
                    limit += 1
            elif need == "dispute":
                can_remote = (limit < budget["jobs"]
                              and expected[other] < budget.get("by_family", {}).get(other, budget["jobs"])
                              and budget.get("conserve") != other)
                author = lead if lead in AGENTS else (PREFERRED.get(s.get("kind"), host) if can_remote else host)
                if author == host:
                    stages.append({"action": "本地成文，保留未决项"})
                else:
                    require(followup("按已核实事实成文", "handoff", author), "预算不足以交给指定主创成文。")
                    calls += 1
        return {**p, "estimated_by_family":expected, "profile": PROFILE, "should_collaborate": bool(calls),
                "stages": stages, "estimated_calls": calls, "planned_max_calls": limit,
                "max_calls": max_calls(budget, expected, plans), "stop_if": stop,
                "infeasible_reason": None, "closing_line": "仅预览分工，未启动助手。"}
    except (TypeError, ValueError) as exc:
        return {"should_collaborate": False, "infeasible_reason": str(exc), "estimated_calls": 0,
                "stages": [], "closing_line": "分工条件不足，未启动助手。"}
