"""Render stage-local, verified work. A plan never proves participation or consensus."""
import re

from progress import NAMES, ROLES, identity
from workflow import require, text

TOPICS = {"draft-review":"起草与复核", "handoff":"交接与使用", "review":"复核与处理", "split":"合并与验证",
          "alternatives":"方案取舍", "independent-check":"结果比对", "dispute":"分歧与裁决"}
FOLLOW = {"focus":"追问", "revise":"修订", "merge":"合并"}


def concise(value):
    return text(value) and len(value) <= 100 and len(value.splitlines()) == 1


def capture(state, report, models):
    p = state["plan"]
    host = p.get("host", "gpt")
    jobs = state["jobs"]
    valid = {j["id"]:j for j in jobs if j["id"] in models and j.get("report")
             and j["status"] == "succeeded" and not j.get("mismatch")}
    local = report.get("host_work")
    own = report.get("same_side_work", {})
    topic = report.get("focus_topic")
    detailed = "actions" in state["brief"].get("signals", {}) and jobs
    needed = {key for key,j in valid.items() if j["who"] == host}
    require(isinstance(own, dict) and set(own) <= needed and all(concise(v) for v in own.values()),
            "same_side_work 只可按本阶段已核实的同侧助手编号逐项填写。")
    require(local is None or concise(local), "host_work 应为主会话实际工作，单行不超过 100 字。")
    if detailed:
        require(local and set(own) == needed, "请填写主会话实际工作及每条已核实的同侧助手贡献。")
        if len(valid) == len(jobs) and report["author"] != "undecided":
            require(report.get("decisions"), "请写明实际取舍及理由，不从两份回报推定采纳。")
    work = {**own, **report.get("partner_work", {})}
    if detailed:
        summaries = [local, report["impact"], *work.values(), *report.get("decisions", [])]
        require(not any(re.search(r"双方(?:经过?|已)?(?:直接)?(?:讨论|互相|达成共识)|经讨论一致", v)
                        for v in summaries),
                "请分别记录各方回报、主会话追问及实际取舍，不代称双方讨论或共识。")
    events = []
    for j in jobs:
        key, role = j["id"], j["role"]
        event = {"id":key, "who":j["who"], "role":role, "sent":bool(j.get("dispatchId"))}
        if key in valid:
            if role in FOLLOW:
                parents = [prev for prev in valid.values() if j.get("parent") and
                           prev.get("dispatchId") == j["parent"] and prev["who"] == j["who"]
                           and prev["id"] != key]
                require(len(parents) == 1, "追加回报须关联本阶段同一助手的已核实原派发。")
                event["reply_to"] = parents[0]["id"]
            event.update(status="succeeded", summary=work.get(key), **models[key])
        else:
            event["status"] = "failed" if j["status"] == "failed" else "unverified"
        events.append(event)
    replied = any(e["role"] == "focus" and e.get("reply_to") for e in events)
    require(topic is None or (replied and concise(topic)), "仅有效追问回报可以登记 focus_topic。")
    require(not detailed or not replied or topic, "请简述实际追问的关键问题。")
    return {"host_work":local, "events":events, "focus_topic":topic}


def stage_lines(record):
    facts = record.get("contributions")
    if not facts:
        return [w["summary"] for w in record.get("partner_work", []) if w.get("summary")]
    host = NAMES[record.get("host","gpt")]
    events = facts["events"]
    lines = []
    for e in events:
        who, role = NAMES[e["who"]], e["role"]
        if e["status"] != "succeeded":
            status = "未获有效回报" if e["sent"] else "未启动"
            lines.append(who + " 的" + FOLLOW.get(role, ROLES[role]) + status)
            continue
        action = e.get("summary") or (ROLES[role] + "已回报，具体贡献未登记")
        label = identity(e)
        if role == "focus":
            topic = facts.get("focus_topic") or "已登记的分歧"
            lines.append(f'{host} 主会话追问「{topic}」，{label} 回应时指出{action}')
        else:
            prefix = {"revise":"按反馈修订，", "merge":"接收交接后合并，"}.get(role, "")
            lines.append(f"{label} {prefix}{action}")
    if facts["host_work"]:
        lines.append(f'{host} 主会话{facts["host_work"]}')
    if events and not any(e["role"] in FOLLOW for e in events):
        if len(events) == 2 and all(e["status"] == "succeeded" for e in events):
            lines.append("两路独立交付，未追加追问" if record.get("need") == "split"
                         else "双方独立作答，由主会话比对，未追加追问")
        elif all(e["status"] == "succeeded" for e in events):
            lines.append("单次交接，未追加追问")
    return lines


def render(state, result):
    """Stages are separate, including unresolved items and partial participation."""
    sections = []
    stages = state.get("history", []) + [result]
    for index, rec in enumerate(stages, 1):
        lines = stage_lines(rec)
        mode = rec.get("need")
        prefix = f"第{index}阶段 " if len(stages) > 1 else ""
        if rec.get("reviewed_sha256"):
            lines.append("核查覆盖草稿 " + rec["reviewed_sha256"][:12] + "，后续修改需另核")
        if rec.get("decisions"):
            decision = "，".join(d.rstrip("。") for d in rec["decisions"])
            lines.append("【" + TOPICS.get(mode, "处理依据") + "】" + decision)
        if rec.get("impact") and rec["impact"] not in rec.get("decisions", []):
            lines.append(rec["impact"])
        if lines:
            sections.append(prefix + "。\n".join(v.strip().rstrip("。") for v in lines) + "。")
    if result.get("open"):
        sections.append(("【部分完成】" if result["outcome"] == "partial" else "【未决】") +
                        "、".join(v.rstrip("。") for v in result["open"]) + "。")
    return "\n".join(sections)
