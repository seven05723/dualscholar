"""Read-only diagnostics, one-shot recovery and scoped cleanup of generated inputs."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys

from delivery import digest
import identity
import orca_transport as orca
import session
from workflow import AGENTS, VERSION, require, valid_token


def doctor():
    """No model listings, no inbox, no workers, no preference or session writes."""
    result = {"version": VERSION, "python": sys.version.split()[0], "dispatches": 0,
              "host": None, "installed": [], "window_source": "unknown", "issues": [],
              "sqlite_enabled": os.getenv("DUALSCHOLAR_DISABLE_SQLITE") != "1"}
    expected = Path(__file__).resolve().parents[1]
    result["entries"] = {who: (Path.home() / suffix / "dualscholar").resolve() == expected
                         for who, suffix in (("gpt", ".codex/skills"), ("gemini", ".gemini/config/skills"))}
    if not all(result["entries"].values()):
        result["issues"].append("ENTRY_PATH · 请检查两个技能入口是否都指向当前版本。")
    try:
        result["installed"] = orca.installed()
        if set(result["installed"]) != set(AGENTS):
            result["issues"].append("AGENT_MISSING · 请在 Orca 配置缺少的助手。")
    except ValueError:
        result["issues"].append("CLI_UNAVAILABLE · 请核对本机 Orca CLI 与 agent installed。")
    try:
        snapshot = {}
        host, owner = orca.coordinator(snapshot=snapshot)
        result["host"] = host
        if owner:
            opts, source = identity.window_info(owner, host, snapshot)
            result.update(window_source=source, window_selection=opts)
            if not opts:
                result["issues"].append("WINDOW_UNKNOWN · 并行或质询需先明确指定同侧助手型号。")
        else:
            result["issues"].append("OFFLINE · 在 Orca 主会话中运行才能派发。")
    except ValueError:
        result["issues"].append("HOST_UNKNOWN · 无法核实原生会话，请检查 Orca 会话与助手。")
    result["notice"] = "只检查本地接入信息，未探测模型、额度或实际派发能力。"
    return result


def worker(job):
    """Bind to a single dispatch/task. Never infer availability from a missing worker."""
    number, task = job.get("dispatchId"), job.get("taskId")
    require(valid_token(number) and valid_token(task), "缺少有效派发或任务编号。")
    data = orca.inspect_local("orchestration", "worker-show", "--dispatch", number, "--full")
    proj = data.get("projection")
    raw = data.get("worker") or {}
    require(isinstance(proj, dict) and isinstance(raw, dict) and proj.get("dispatchId") == number
            and proj.get("taskId") == task and raw.get("dispatchId", number) == number
            and (not job.get("runId") or not proj.get("runId") or proj["runId"] == job["runId"]),
            "无法匹配原派发和任务编号。")
    provider = proj.get("provider") or {}
    require(isinstance(provider, dict) and provider.get("id", AGENTS[job["who"]]) == AGENTS[job["who"]],
            "原派发助手不匹配。")
    resource = proj.get("resource") or {}
    terminal = data.get("terminalResource") or {}
    require(isinstance(resource, dict) and isinstance(terminal, dict), "资源状态不可识别。")
    released = (resource.get("ownerDispatchId") == number and resource.get("releaseState") == "released"
                and not data.get("handedOnTo") and not data.get("keepOpen")
                and resource.get("state", "released") == "released"
                and all(r.get("ownerDispatchId", number) == number and not r.get("retainedReason")
                        and not r.get("keepOpen") and r.get("releaseState", "released") == "released"
                        and r.get("ownershipState", "released") == "released"
                        for r in (terminal, resource, raw)))
    return proj.get("outcome"), released


def job_folder(root, job):
    name = job["id"]
    require(re.fullmatch(r"[1-9]\d*-(?:gpt|gemini)", name) and name.endswith("-" + job["who"]),
            "任务子目录名异常。")
    directory = root / name
    require(not directory.is_symlink() and directory.is_dir() and directory.stat().st_uid == os.getuid(),
            "任务子目录无效。")
    return directory


def recover(root, state):
    """Suggest the next action without advancing the ledger or trusting report contents."""
    session.verify_host(state)
    if not state.get("final"):
        session.drafts.verify(state)
    if state["plan"].get("awaiting_draft"):
        return {"jobs":[], "action":"bind-draft", "dispatches":0, "draft_path":state["draft"]["path"]}
    rows = []
    for job in state["jobs"]:
        row = {"job": job["id"], "status": job["status"]}
        rows.append(row)
        if job["status"] == "prepared":
            row.update(action="preview", hint="尚未派发，可核对预览或 cancel。")
            continue
        if job.get("sent") is False:
            row.update(action="withdrawn")
            continue
        try:
            bound = job.copy()
            if not bound.get("dispatchId") or not bound.get("taskId"):
                journal = job_folder(root, job) / "orca.json"
                require(not journal.is_symlink() and journal.is_file(), "未找到完整启动记录。")
                saved = orca.receipt(0, journal.read_bytes())
                for k in ("dispatchId", "taskId"):
                    require(not bound.get(k) or bound[k] == saved.get(k), "本地回执冲突。")
                    bound[k] = saved.get(k)
                require(not saved.get("mismatch") and bound["dispatchId"] not in session.previous_ids(state)
                        and all(j is job or j.get("dispatchId") != bound["dispatchId"] for j in state["jobs"]),
                        "回执编号或启动信息冲突。")
                row["journal_candidate"] = True
            outcome, released = worker(bound)
            row.update(dispatchId=bound["dispatchId"], taskId=bound["taskId"],
                       outcome=outcome, released=released)
            if job["status"] in ("succeeded", "failed"):
                row.update(action="recorded", hint="已登记，勿重复提交。")
            elif job.get("mismatch"):
                row.update(action="verify", hint="启动信息冲突，请核实并按失败处理。")
            elif outcome == "succeeded":
                row.update(action="record", hint="核对原 worker_done，用 record 登记原文和编号。"
                           "状态不明或来自启动日志时还需 --recovery 和独立依据。")
            elif outcome in ("failed", "canceled", "cancelled"):
                row.update(action="failure", hint="核对失败原因后用 record --failed --recovery 登记。")
            else:
                row.update(action="wait", hint="等待原生回报，不重复派发。")
        except (ValueError, OSError) as exc:
            row.update(action="verify", hint=f"{exc} 请在 Orca 核对原派发，保留目录，勿重发。")
    return {"jobs": rows, "final": bool(state.get("final")), "dispatches": 0}


def eligible(root, job):
    """Only paths in the controller's allowlist. Never collect by walking the workspace."""
    folder = job_folder(root, job)
    copies, hashes = job["copies"], job["copy_hashes"]
    require(len(copies) == len(hashes), "副本摘要数量不一致。")
    files = [(folder / "spec.md", job["spec_hash"])]
    for i, (name, expected) in enumerate(zip(copies, hashes), 1):
        path = Path(name)
        require(path.parent == folder and path.name == f"source-{i}" + path.suffix,
                "副本路径与任务不匹配。")
        files.append((path, expected))
    found = []
    for path, expected in files:
        require(not path.is_symlink(), "不清理软链接。")
        if not path.exists():
            continue
        info = path.stat()
        require(path.is_file() and info.st_nlink == 1 and info.st_uid == os.getuid()
                and info.st_mode & 0o777 == 0o400 and digest(path) == expected,
                "文件归属、权限或摘要已变化，停止清理。")
        found.append((str(path.relative_to(root)), expected, info.st_size, info.st_dev, info.st_ino))
    return found


def clean(root, state, confirm=None):
    """Recheck original owner, finality, release and preview at execution. No recursive deletes."""
    require(state.get("final") and not state.get("interim"), "任务未结束。请先 recover，保留快照。")
    jobs = state.get("past_jobs", []) + state["jobs"]
    require(set(session.previous_ids(state)) <= {j.get("dispatchId") for j in state.get("past_jobs", [])},
            "旧阶段缺少资源记录，保留全部副本。")
    require(all(j["status"] in ("succeeded", "failed") for j in jobs), "仍有未确认任务，禁止清理。")
    require(not state["final"].get("open") or all(j.get("sent") is False for j in jobs),
            "仍有未决事项，请保留快照与恢复依据。")
    if any(j.get("sent") is not False for j in jobs):
        session.verify_host(state)
    files = []
    for job in jobs:
        require(not job.get("keep_open") or job.get("sent") is False, "用户要求保留助手，保留快照。")
        if job.get("sent") is not False:
            outcome, released = worker(job)
            require(released and outcome in ("succeeded", "failed", "cancelled", "canceled"),
                    "助手仍在使用、已保留或无法确认释放，请保留快照。")
        files.extend(eligible(root, job))
    token = hashlib.sha256(json.dumps([str(root), files]).encode()).hexdigest()
    if confirm is not None:
        require(files and confirm == token, "清单已变化或确认码错误，请重新预览。")
        for name, _, _, dev, ino in files:
            path = root / name
            info = path.lstat()
            require(not path.parent.is_symlink() and (info.st_dev, info.st_ino) == (dev, ino),
                    "文件发生变化，已停止。")
            path.unlink()
    return {"files": [f[0] for f in files], "bytes": sum(f[2] for f in files),
            "removed": len(files) if confirm is not None else 0,
            "confirm": token if files and confirm is None else None,
            "notice": "保留状态、原回执、报告、临时工作成果及 Orca 历史。"}
