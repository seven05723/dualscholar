"""Short, task-scoped text for the native worker list and the coordinating chat."""
from __future__ import annotations

ROLES = {"part": "互补子任务", "merge": "合并定稿", "author": "主创", "review": "独立复核", "evidence": "整理证据",
         "alternative": "独立提案", "deduce": "独立推导", "test": "独立验算",
         "position": "独立判断", "focus": "回应质询", "revise": "修订原稿"}
NAMES = {"gemini": "Gemini", "gpt": "GPT"}


def target(job):
    model = job.get("requested_model")
    name = model or NAMES[job["who"]]
    return name + (" · " + job["requested_effort"] if job.get("requested_effort") else "")


def title(job):
    """Task title and follow-up subject describe intent, never verified execution."""
    if job.get("title_task"):
        suffix = "（指定型号）" if job.get("selection_source") in ("personal", "request") else ""
        return " · ".join((job["route"].title(), NAMES[job["who"]], job["title_task"])) + suffix
    label = ("指定 " if job.get("requested_model") else "") + target(job)
    return "DualScholar · " + ROLES[job["role"]] + " · " + label


def identity(job):
    model = job.get("model")
    if not model:
        return NAMES[job["who"]] + "（型号待核实）"
    if model.lower() == job["who"]:
        return NAMES[job["who"]] + "（仅核实家族）"
    if job.get("effort"):
        return model + " · " + job["effort"]
    return model + ("（档位待核实）" if job.get("requested_effort") else "")


def notice(state):
    """Only the current batch is live. The last record hands results back to the host."""
    if state.get("final") or state.get("interim") or not state["jobs"]:
        return None
    jobs = [j for j in state["jobs"] if j["id"].startswith(str(state["batch"]) + "-")]
    if not jobs:
        return None
    host = NAMES[state["plan"].get("host", "gpt")]
    messages = []
    for job in jobs:
        name = NAMES[job["who"]]
        role = job.get("title_task") or ROLES[job["role"]]
        if role == ROLES[job["role"]]:
            role = job.get("output") or role
        status = job["status"]
        if status == "prepared":
            messages.append(f"拟交给 {target(job)} {role}")
        elif status == "waiting":
            messages.append(f"{identity(job)} · {role}任务已派发")
        elif status == "succeeded":
            messages.append(f"{identity(job)} · {role}已回报")
        elif status == "failed":
            messages.append(f"{name} · {role}未完成")
        else:
            messages.append(f"{name} · {role}待核查，勿重发")
    done = all(j["status"] in ("succeeded", "failed") for j in jobs)
    pending = all(j["status"] == "prepared" for j in jobs)
    line = " ｜ ".join(messages)
    if done:
        return line + f" → {host} 核验"
    if pending:
        return line
    if len(jobs) > 1:
        return "并行分工 · " + line
    return (host + " → " if jobs[0]["status"] == "waiting" else "") + line


def partner_work(state, models, descriptions, *, closing=False):
    """Coordinator summaries are keyed by actual job ID, not inferred from the author."""
    from workflow import require, text
    host = state["plan"].get("host", "gpt")
    jobs = [j for j in state["jobs"] if j["who"] != host]
    eligible = {j["id"] for j in jobs if j["id"] in models and j.get("report")}
    require(isinstance(descriptions, dict) and set(descriptions) <= eligible and all(
        text(v) and len(v) <= 100 and len(v.splitlines()) == 1 for v in descriptions.values()),
        "partner_work 须按已核实对侧回报编号给出简短单行贡献。")
    if closing:
        from workflow import V12_PLUS
        if state.get("policy_version", state.get("version")) in V12_PLUS:
            require(set(descriptions) == eligible, "partner_work 需逐项覆盖已核实的对侧回报。")
    records = []
    for j in jobs:
        status = ("succeeded" if j["id"] in eligible else
                  "unverified" if j["status"] == "succeeded" else j["status"])
        records.append({"id": j["id"], "who": j["who"], "role": j["role"], "status": status,
                        "stage": state["brief"].get("stage", "起始阶段"),
                        "sent": bool(j.get("dispatchId")), **models.get(j["id"], {}),
                        "summary": descriptions.get(j["id"])})
    return records


def closing_line(state, result=None):
    if result is None:
        result = state.get("final") or state.get("interim")
    if result and result.get("closing_line"):
        return result["closing_line"]
    work = [w for item in state.get("history", []) for w in item.get("partner_work", [])]
    if result:
        work.extend(result.get("partner_work", []))
    else:
        settled = {j["id"]: j for j in state["jobs"] if j["status"] == "succeeded"
                   and j.get("model") and not j.get("mismatch")}
        work.extend(partner_work(state, settled, {}))
    parts = []
    for w in work:
        name, role = NAMES[w["who"]], ROLES[w["role"]]
        if w["status"] == "succeeded":
            label = identity(w)
            if w.get("model") and w["model"].lower() != w["who"] and not w.get("effort"):
                label += "（档位未核实）"
            contribution = (w.get("summary") or "已回报").rstrip("。")
            parts.append(f"{label} 负责{role}，{contribution}")
        else:
            status = {"prepared": "尚未派发", "waiting": "已派发，尚未回报",
                      "unverified": "回报身份待核实", "failed": "未完成" if w.get("sent") else "未启动"}
            parts.append(f"{name} 的{role}{status.get(w['status'], '派发状态待核实')}")
    if not parts:
        reason = "共享权限受限" if state["plan"]["blocked"] else state["brief"].get("solo_basis")
        parts.append(("未启动搭档，" + " ".join(reason.split())[:90]) if reason else "未记录可核实的搭档贡献")
    if parts and work and state["plan"]["blocked"]:
        parts.append("当前阶段受共享限制未派发")
    if result and result["outcome"] != "complete":
        parts.append("仍有未决项" if result["outcome"] == "open" else "协作未完整完成")
    return "，".join(parts).rstrip("。") + "。"
