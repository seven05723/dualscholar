"""Use only the current dispatch and its exact session to fill gaps in worker metadata."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3

from workflow import AGENTS, family, require, valid_token, same_choice


def raw_session_model(session_id, who, start_ms=None, *, window=False):
    """Optional local schema. Missing, old, resumed or ambiguous sessions prove nothing."""
    directory = os.environ.get("ORCA_USER_DATA_PATH")
    if os.getenv("DUALSCHOLAR_DISABLE_SQLITE") == "1" or not directory or not valid_token(session_id):
        return None
    database = Path(directory) / "agent-session-domain.db"
    if not database.is_absolute() or not database.is_file() or database.is_symlink():
        return None
    try:
        con = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            row = con.execute(
                "SELECT record_json FROM agent_session_records WHERE session_id=?",
                (session_id,)).fetchone()
        finally:
            con.close()
        if not row:
            return None
        record = json.loads(row[0])
        if window:
            if record.get("provider") != AGENTS[who] or record.get("sessionId") != session_id:
                return None
            return record.get("options")
        chain = record.get("providerHandleChain", [])
        if (record.get("provider") != AGENTS[who] or record.get("sessionId") != session_id
                or len(chain) != 1 or chain[0].get("origin") != "created"
                or (start_ms and record.get("createdAt", 0) < start_ms - 5000)):
            return None
        handle = chain[0]["handle"]
        if handle.get("agent") != AGENTS[who]:
            return None
        concrete = json.loads(handle.get("resumeCursor") or "{}").get("model")
    except (sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, OSError):
        return None
    return concrete if valid_token(concrete) else None


def conversation_model(session_id, who, start_ms=None, expected=None):
    concrete = raw_session_model(session_id, who, start_ms)
    if not family(who, concrete):
        return {}
    if who == "gemini":
        expected = expected or {}
        model = expected.get("requested_model") or expected.get("model")
        level = expected.get("requested_effort") or expected.get("effort")
        if model == concrete:
            return {"model": concrete}
        if model and level and concrete == f"{model}-{level}":
            return {"model": model, "effort": level}
        match = re.fullmatch(r"(gemini-[\w.-]+)-(low|medium|high|xhigh|max)", concrete)
        if match:
            return {"model": match.group(1), "effort": match.group(2)}
    return {"model": concrete}


def check_payload(job, number, task, failed, payload):
    require(isinstance(payload, dict) and payload.get("taskId") == task
            and payload.get("dispatchId") == number and task and number, "回报的任务或派发编号不符。")
    require(payload.get("outcome") in (("failed", "cancelled", "canceled") if failed else ("succeeded",)),
            "回报结果与登记类型冲突。")
    settings = payload.get("workerSettings") or {}
    runtime = settings.get("runtime") if isinstance(settings, dict) else None
    if isinstance(runtime, dict) and runtime.get("source") == "admitted":
        return {k: runtime[k] for k in ("model", "effort") if valid_token(runtime.get(k))}
    return {}


def observed(job, number, task, may_read_session=True):
    """Run once after a native completion, never check an inbox or dispatch new work."""
    require(number and number == job.get("dispatchId") and task and task == job.get("taskId"),
            "核实前需匹配原任务与派发编号。")
    import orca_transport
    raw = orca_transport.inspect_local("orchestration", "worker-show", "--dispatch", number, "--full")
    proj = raw.get("projection") or {}
    worker = raw.get("worker") or {}
    require(proj.get("dispatchId") == number and proj.get("taskId") == task
            and worker.get("dispatchId", number) == number, "Orca 返回了不匹配的任务。")
    require(proj.get("outcome") == "succeeded", "尚未确认本次助手成功完成，请等待原生回报。")
    provider = proj.get("provider") or {}
    require(provider.get("id", AGENTS[job["who"]]) == AGENTS[job["who"]],
            "工作助手与已确认的任务不符。")
    effective = {k: provider[k] for k in ("model", "effort") if valid_token(provider.get(k))}
    sessions = {r.get("sessionId") for r in worker.get("residualResources") or []
                if isinstance(r, dict) and valid_token(r.get("sessionId"))}
    if may_read_session and len(sessions) == 1 and not job.get("parent") and (
            not effective or (job["who"] == "gemini" and "effort" not in effective)):
        record = conversation_model(sessions.pop(), job["who"], job.get("start_ms"), job)
        for k, value in record.items():
            require(k not in effective or same_choice(k, effective[k], value), "会话与任务的身份依据冲突。")
            effective[k] = value
    return effective


def window_info(owner, host, response=None):
    """Use current-session settings only. Never query a catalog to preview."""
    if not owner:
        return {}, "unknown"
    if response is None:
        import orca_transport
        response = orca_transport.inspect_local("agent", "show", "orca_session_id:" + owner)
    if response.get("orcaSessionId") != owner:
        return {}, "unknown"
    if not isinstance(response.get("places"), list):
        return {}, "unknown"
    entries = [p for p in response["places"] if isinstance(p, dict)
               and p.get("orcaSessionId") == owner and p.get("agent") == AGENTS[host]
               and "options" in p]
    if entries:
        opts = entries[0]["options"]
        if any(p["options"] != opts for p in entries):
            return {}, "conflict"
        source = "agent.show"
    else:
        opts = raw_session_model(owner, host, window=True)
        source = "sqlite"
    if not isinstance(opts, dict):
        return {}, "unknown"
    model, effort = opts.get("model"), opts.get("effort")
    if (not family(host, model) or model.lower() == host
            or (effort is not None and not valid_token(effort))):
        return {}, "unknown"
    # Keep the exact token for drift detection. Only the live catalog can split variants.
    return {"model": model, **({"effort": effort} if effort else {})}, source


def window_choice(owner, host, snapshot=None):
    return window_info(owner, host, snapshot)[0]
