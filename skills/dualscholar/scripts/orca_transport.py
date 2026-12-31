"""One-shot Orca CLI adapter. Never poll, retry, launch an app or read a mailbox."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from identity import raw_session_model
import progress
import selection
from workflow import AGENTS, family, require, same_choice, text, valid_token


def executable():
    if os.environ.get("ORCA_CLI_COMMAND"):
        return os.environ["ORCA_CLI_COMMAND"]
    if os.environ.get("ORCA_DEV_REPO_ROOT"):
        return "orca-dev"
    return "orca-ide" if sys.platform.startswith("linux") else "orca"


def inspect_local(*args):
    """Local read-only Orca request. Never forward environment/session credentials."""
    try:
        out = subprocess.run([executable(), *args, "--environment", "local", "--json"],
                             stdin=subprocess.DEVNULL, capture_output=True, timeout=25, check=False)
        data = json.loads(out.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise ValueError("无法核对本机 Orca 会话，请检查本机会话状态。") from exc
    require(out.returncode == 0 and isinstance(data, dict) and data.get("ok") is True
            and isinstance(data.get("result"), dict), "Orca 未返回可核验的本机会话信息。")
    return data["result"]


def coordinator(explicit=None, *, snapshot=None):
    """Detect a native chat by its own session ID, never the active tab or CLI default."""
    require(explicit is None or explicit in AGENTS, "未知协调者。")
    owner = os.environ.get("ORCA_AGENT_SESSION_ID", "").removeprefix("orca_session_id:")
    if not owner:
        # An offline preview has no implicit provider.
        require(not os.environ.get("ORCA_STRUCTURED_SESSION"), "主会话 ID 缺失，不能猜测协调者。")
        return explicit, None
    require(valid_token(owner), "会话 ID 无效。")
    response = inspect_local("agent", "show", "orca_session_id:" + owner)
    require(isinstance(response.get("places"), list), "Orca 未提供可核对的主会话位置。")
    ids = {p.get("agent") for p in response.get("places", [])
           if isinstance(p, dict) and p.get("orcaSessionId", owner) == owner
           and isinstance(p.get("agent"), str)}
    require(response.get("orcaSessionId") == owner and len(ids) == 1, "无法确认唯一的主会话。")
    host = next((who for who, agent in AGENTS.items() if agent in ids), None)
    require(host is not None and explicit in (None, host), "主会话与指定协调者不符，停止交接。")
    # A provider may offer other model families, especially Antigravity.
    concrete = raw_session_model(owner, host)
    require(not concrete or family(host, concrete), "实际主会话模型不属于所需家族。请核实当前型号。")
    if snapshot is not None:
        snapshot.update(response)
    return host, owner


def installed():
    data = inspect_local("agent", "installed")
    require(isinstance(data.get("agents"), list), "Orca 未提供助手清单。")
    return [who for who, provider in AGENTS.items() if any(
        isinstance(o, dict) and o.get("id") == provider for o in data.get("agents", []))]


def models(who="gemini"):
    """Only for an explicit catalog lookup, saved choice, or confirmed named launch."""
    try:
        query = subprocess.run([executable(), "agent", "models", "--agent", AGENTS[who],
                                "--environment", "local", "--json"], stdin=subprocess.DEVNULL,
                               capture_output=True, check=False, timeout=60)
        require(query.returncode == 0, "Orca 型号查询失败。未派发，也未切换账号或型号。")
        data = json.loads(query.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError("无法读取搭档型号目录，未派发。") from exc
    return selection.catalog(data, who)


def preflight(jobs):
    """Refuse an unavailable choice before either branch of a parallel launch starts."""
    if os.environ.get("ORCA_AGENT_SESSION_ID"):
        present = installed()
        require(all(j["who"] in present for j in jobs), "本次所需助手未完整安装。整批未派发。")
    for job in jobs:
        if job.get("requested_model") and not job.get("parent"):
            model = job["requested_model"]
            options = models(job["who"])
            if job["who"] == "gemini" and job.get("selection_source") == "window":
                resolved = selection.window_variant(options, model, job.get("requested_effort"))
                job["requested_model"] = resolved["model"]
            else:
                resolved = selection.resolve(options, model, job.get("requested_effort"))
                require(resolved["model"] == model, "请使用目录中的准确型号 ID 重新准备。")
            job["requested_effort"] = resolved.get("effort")


def command(job, spec_path):
    """Use argument arrays. No user instructions, file contents or shell syntax in argv."""
    base = [executable(), "orchestration"]
    if job.get("parent"):
        return base + ["send", "--environment", "local", "--to", "dispatch:" + job["parent"],
                       "--type", "handoff", "--subject", progress.title(job),
                       "--body-file", str(spec_path), "--full", "--json"]
    args = base + ["worker-start", "--environment", "local", "--worktree", "current",
                   "--agent", AGENTS[job["who"]], "--spec-file", str(spec_path),
                   "--task-title", progress.title(job), "--full", "--json"]
    if job.get("keep_open"):
        args.append("--keep-open")
    if job.get("requested_model"):
        args += ["--model", job["requested_model"]]
        if job.get("requested_effort"):
            args += ["--effort", job["requested_effort"]]
    return args


def receipt(returncode, raw):
    """Only a later worker_done (or a confirmed failure) settles a dispatched job."""
    unknown = {"status": "unknown", "reason": "回执不完整。核对本次派发，禁止自动重发。"}
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeError):
        return unknown
    if not isinstance(payload, dict):
        return unknown
    data = payload.get("result")
    if not isinstance(data, dict):
        return unknown
    result = {k: data[k] for k in ("state", "next", "failedStage", "delivery",
                                  "warning", "nextCommands") if data.get(k)}
    for identifier in ("dispatchId", "taskId", "runId"):
        if text(data.get(identifier)):
            result[identifier] = data[identifier]
    # Never promote launch.requested (the user's wish) to a confirmed execution.
    launch = data.get("launch")
    observed = launch.get("effective") if isinstance(launch, dict) else None
    if not isinstance(observed, dict):
        observed = {}
    for key in ("agent", "model", "effort"):
        outer = data.get(key)
        effective = observed.get(key)
        if outer and effective and not same_choice(key, outer, effective):
            result["mismatch"] = "回执与实际启动信息冲突。请核对原生会话。"
        # When --full provides a launch record, absent effective settings are unknown.
        value = effective or (outer if key == "agent" or not isinstance(launch, dict) else None)
        if value:
            if valid_token(value):
                result[key] = value
            else:
                result["mismatch"] = "回执中的助手、型号或档位格式无效。"
    if "model" in result:
        result["model_source"] = "launch.effective" if observed.get("model") else "receipt"
    if "effort" in result:
        result["effort_source"] = "launch.effective" if observed.get("effort") else "receipt"
    if not result.get("runId") and isinstance(data.get("run"), dict) and text(data["run"].get("id")):
        result["runId"] = data["run"]["id"]
    state = result.get("state")
    if state == "outcome_unknown":
        result.update(status="unknown", reason="Orca 尚未确认实际启动情况，不能按已退出处理。")
    elif data.get("failedStage") or state == "failed":
        result.update(status="failed", reason="Orca 报告启动失败。按原回执处理，不自动重试。")
    elif (returncode == 0 and payload.get("ok") is True and text(result.get("dispatchId"))
          and state in ("ready", "starting")):
        result["status"] = "waiting"
    else:
        result.update(unknown)
    return result


def start_one(job, directory):
    """Keep separate, private receipts even if only one of two processes succeeds."""
    output = directory / "orca.json"
    error = directory / "orca.stderr"
    args = command(job, directory / "spec.md")
    try:
        with output.open("xb") as out, error.open("xb") as err:
            try:
                child = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                       check=False, timeout=180)
            except (FileNotFoundError, PermissionError) as exc:
                return {"status": "failed", "reason": "未能执行 Orca CLI：" + str(exc)}
    except (OSError, subprocess.TimeoutExpired) as exc:
        # A CLI timeout is not proof of a worker exit. Do not retry or cancel.
        return {"status": "unknown", "reason": f"{type(exc).__name__}，核对回执及 worker-list，勿重发。"}
    value = receipt(child.returncode, output.read_bytes())
    value["returncode"] = child.returncode
    actual = value.get("model")
    requested = job.get("requested_model")
    if value["status"] != "failed":
        if value.get("agent", AGENTS[job["who"]]) != AGENTS[job["who"]]:
            value["mismatch"] = "回执中的助手与目标不一致。"
        elif requested and actual and actual != requested:
            value["mismatch"] = "回执型号与用户指定不符。"
        elif actual and not family(job["who"], actual):
            value["mismatch"] = "回执型号与目标模型家族不符。"
        elif (job.get("requested_effort") and value.get("effort")
              and not same_choice("effort", value["effort"], job["requested_effort"])):
            value["mismatch"] = "回执推理档位与指定值不符。"
        if "mismatch" in value:
            value.update(status="unknown", reason=value["mismatch"])
        elif not actual or actual.lower() == job["who"] or (job.get("requested_effort") and not value.get("effort")):
            value["model_notice"] = "型号或指定档位待核实。按本次原生会话补充核对依据，不猜测。"
    return value


def launch(root: Path, jobs):
    """Both independent workers receive their own prebuilt spec before any result is read."""
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        handles = [(j, pool.submit(start_one, j, root / j["id"])) for j in jobs]
        for job, future in handles:
            try:
                job.update(future.result())
            except Exception as exc:  # keep the other receipt even on an unexpected host error
                job.update(status="unknown", reason=type(exc).__name__ + "，需核对原回执。")
