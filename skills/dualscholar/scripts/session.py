"""Task-scoped state. Preparing a job snapshots defaults without probing providers."""
from __future__ import annotations

import hashlib
import fcntl
import time
import json
import os
from pathlib import Path
import secrets
import shutil
import tempfile
from contextlib import contextmanager

import adaptive
import division
import drafts
from abilities import assign_parts
import delivery
from delivery import digest
import orca_transport
import permissions
import progress
import minutes
import selection
from identity import window_choice
from workflow import (AGENTS, AUTHOR_ROLES, PUBLIC, max_calls, VERSION, V14, V13, V12_PLUS, check_close, family, incomplete_required_stage, plan, require,
                      same_choice, spec, text, unstructured_history_gaps, valid_token)

DONE = ("succeeded", "failed")


def save(root, state):
    # Private atomic checkpoint so an interrupted dispatch cannot be mistaken for a new one.
    with tempfile.NamedTemporaryFile(mode="w", dir=root, encoding="utf-8", delete=False) as tmp:
        json.dump(state, tmp, ensure_ascii=False, indent=2)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, root / "state.json")


@contextmanager
def locked(folder):
    root = Path(folder).resolve(strict=True)
    require(root.is_dir() and root.stat().st_uid == os.getuid() and not root.stat().st_mode & 0o077,
            "任务目录需归当前用户所有，且只允许当前用户访问。")
    with (root / ".lock").open("r+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        state = json.loads((root / "state.json").read_text(encoding="utf-8"))
        require(state.get("version") in (*V12_PLUS, "1.1.1", "1.1.0", "1.0.1", "1.0.0") and state["root"] == str(root),
                "任务版本或位置不匹配。")
        state.setdefault("policy_version", state["version"])
        # Resume a 1.0.0 job with its original choices, never today's personal defaults.
        if state["version"] == "1.0.0":
            state["selections"] = {j["who"]: {"requested_model": j.get("requested_model")}
                                   for j in state["jobs"]}
        state["plan"].setdefault("host", "gpt")
        state.setdefault("budget", permissions.limits(state["brief"]))
        state.setdefault("history", [])
        state.setdefault("spent", sum(j["status"] != "prepared" for j in state["jobs"]))
        if "ceiling" not in state:
            if state.get("history"):
                state["unverified_legacy_history"] = True
            known_files = state.get("sources") or [str(Path(f).expanduser().resolve())
                                                   for f in state["brief"].get("files", [])]
            state["ceiling"] = permissions.derive_ceiling(state["brief"], known_files, file_sources)
        if "locked_lead" not in state:
            hist_locked = next((h["author"] for h in state.get("history", [])
                                if h.get("locked_lead") and h.get("author") in AGENTS), None)
            state["locked_lead"] = (state["brief"]["lead"] if state["brief"].get("locked_lead")
                                    else hist_locked)
        yield root, state


def file_sources(brief):
    sources = []
    for filename in brief.get("files", []):
        src = Path(filename).expanduser()
        require(src.is_absolute() and not src.is_symlink() and src.is_file(),
                "只允许清单明确列出的普通文件绝对路径，不接受目录或软链接。")
        src = src.resolve(strict=True)
        require(str(src) not in sources, "请去除清单中的重复文件。")
        sources.append(str(src))
    return sources


def snapshot(jobdir, paths, expected=None):
    copies, hashes = [], []
    for n, name in enumerate(paths, 1):
        src = Path(name)
        require(not src.is_symlink() and src.is_file(), "原件已改变，需重新确认。")
        dest = jobdir / (f"source-{n}" + src.suffix)
        with src.open("rb") as fin, dest.open("xb") as fout:
            shutil.copyfileobj(fin, fout)
        dest.chmod(0o400)
        copies.append(str(dest))
        hashes.append(digest(dest))
    require(expected is None or hashes == expected, "材料版本发生变化，请重新核实，不混用不同版本。")
    return copies, hashes


def review_versions(state):
    versions = {stage.get(key) for stage in state.get("history", [])
                for key in ("review_binding", "reviewed_sha256")}
    versions.add(adaptive.review_binding(state))
    return versions - {None}


def check_blind_inputs(versions, values, hashes=()):
    if not versions:
        return
    shared = set(hashes)
    for value in values:
        shared.update(hashlib.sha256(s.encode()).hexdigest() for s in (value, value.strip()))
    require(not versions.intersection(shared), "待审稿不能同时作为独立判断材料或追问内容。")


def blind_fields(data):
    values = [data["goal"]]
    for key in PUBLIC[1:]:
        values.extend(data.get(key, []))
    return values


def check_artifact(brief, sources, hashes, prior=None, versions=()):
    need = brief["need"]
    signals = brief.get("signals", {})
    blind = need in division.INDEPENDENT_GOALS
    local = need == "none" and "review" in division.objectives(signals)
    if not blind and not local and need != "review":
        return
    ref = signals.get("artifact_ref", "")
    require(isinstance(ref, str), "待审版本引用须为字符串。")
    if ref.startswith("file:"):
        path = Path(sources[int(ref[5:])-1])
        require(path.stat().st_size > 0, "原稿为空，不能派发复核。")
    if blind:
        withheld = division.local_draft_index(brief)
        protected = set(versions)
        if withheld is not None:
            protected.add(hashes[withheld])
        elif brief.get("packet"):
            protected.add(hashlib.sha256(brief["packet"].encode()).hexdigest())
        values = blind_fields(brief)
        values.extend(division.validate_display(signals).get("titles", {}).values())
        check_blind_inputs(protected, values, (v for i, v in enumerate(hashes) if i != withheld))
    if ref.startswith("stage:"):
        key = ref[6:]
        require(prior and key in prior.get("artifacts", {}), "缺少登记过的前序成果。")
        require(hashlib.sha256(brief["packet"].encode()).hexdigest() == prior["artifacts"][key],
                "待审稿与前序登记版本不一致。")


def usage(state):
    jobs = state.get("past_jobs", []) + state["jobs"]
    used = permissions.counts(j["who"] for j in jobs
                              if j["status"] != "prepared" and j.get("sent") is not False)
    if sum(used.values()) != state["spent"]:
        require(not state["budget"].get("by_family") and state.get("policy_version") not in V14,
                "派发次数与历史记录不一致，请核实原任务。")
        return None  # A legacy run may lack individual jobs for earlier stages.
    return used


def reserve_batch(state, assignments):
    p = state["plan"]
    actors = list(assignments)
    if p.get("merge_required") and "merge" not in assignments.values() and not any(
            j["role"] == "merge" for j in state["jobs"]):
        actors.append(p["lead"])
    require(state["spent"] + len(actors) <= state["budget"]["jobs"],
            "累计调用及必要合并超出任务预算，未派发。")
    permissions.check_budget(state["budget"], permissions.counts(actors), usage(state))


def start_stage(root, state):
    p = state["plan"]
    if not p["jobs"]:
        return
    reserve_batch(state, p["jobs"])
    if p.get("awaiting_draft"):
        permissions.constrain_sources(state)
        drafts.start(root, state)
    else:
        add_batch(root, state, p["jobs"])


def bind_draft(root, state):
    drafts.bind(root, state)
    add_batch(root, state, state["plan"]["jobs"])
    save(root, state)
    return summary(root, state)


def add_batch(root, state, assignments, parent=None, note=None):
    require(assignments, "当前没有待派发任务。")
    reserve_batch(state, assignments)
    p = state["plan"]
    if "file_hashes" not in state:
        state["file_hashes"] = [digest(Path(f)) for f in state["sources"]]
    permissions.constrain_sources(state)
    index = state["batch"] + 1
    created = []
    try:
        for who, role in assignments.items():
            name = f"{index}-{who}"
            jobdir = root / name
            jobdir.mkdir(mode=0o700)
            created.append(jobdir)
            indices = permissions.source_indices(state["brief"], who)
            files, hashes = snapshot(jobdir, [state["sources"][i] for i in indices],
                                     [state["file_hashes"][i] for i in indices])
            resources = permissions.granted(state["brief"], who, role)
            tools = resources["tools"] if resources else []
            sandbox = jobdir / "scratch" if "scratch" in tools else None
            if sandbox:
                sandbox.mkdir(mode=0o700)
            request = spec(division.scoped(state["brief"], who, role), role, files, note, resources=resources,
                           sandbox=str(sandbox) if sandbox else None, budget=state["budget"])
            path = jobdir / "spec.md"
            path.write_text(request, encoding="utf-8")
            path.chmod(0o400)
            state["jobs"].append({
                "id": name, "who": who, "role": role, "status": "prepared",
                "route": p["route"], "title_task": division.title_task(state["brief"], who, role),
                "copy_hashes": hashes, **state["selections"][who],
                **({"output": state["brief"]["signals"]["parts"][who]["output"]} if role == "part" else {}),
                "keep_open": state["brief"].get("keep_open", False),
                "parent": parent, "spec_hash": digest(path), "copies": files, "tools": tools,
            })
    except BaseException:
        for directory in created:
            shutil.rmtree(directory)
        raise
    state.update(batch=index, confirm=secrets.token_hex(8))


def resolve_roles(brief, owner, snapshot=None, *, legacy=False):
    from workflow import validate_models
    signals = brief.get("signals")
    candidates = None
    if not legacy and isinstance(signals, dict) and signals.get("role_needs"):
        validate_models(brief.get("models", {}), brief.get("efforts", {}))
        candidates = selection.choices(brief, AGENTS, owner, snapshot=snapshot)
    return assign_parts(brief, candidates), candidates


def selections_for(brief, jobs, candidates, owner, **options):
    if candidates is not None:
        return {who:dict(candidates[who]) for who in jobs}
    return selection.choices(brief, jobs, owner, **options)


def prepare(brief, work, owner=None, *, snapshot=None, preview_only=False, preview_id=None):
    brief, candidates = resolve_roles(permissions.expand(brief), owner, snapshot)
    p = plan(brief, candidates=candidates)
    if not p["blocked"] and (preview_only or preview_id is not None
                             or brief.get("signals", {}).get("complexity") == "multi_stage"):
        from advisor import advise
        estimate = advise(dict(brief, host=p["host"]), candidates=candidates)
        require(not estimate["infeasible_reason"], estimate["infeasible_reason"])
        p["planned_calls"] = estimate["estimated_calls"]
        p["planned_by_family"] = estimate["estimated_by_family"]
        p["planned_max_calls"] = estimate["planned_max_calls"]
        p["max_calls"] = estimate["max_calls"]
    brief = dict(brief, need=p["need"])
    sources = file_sources(brief)
    ceiling = permissions.derive_ceiling(brief, sources, file_sources)
    permissions.check_ceiling(ceiling, brief, sources, p)
    hashes = [digest(Path(name)) for name in sources]
    check_artifact(brief, sources, hashes)
    target = Path(work).resolve()
    selections = selections_for(brief, p["jobs"], candidates, owner, snapshot=snapshot)
    targets = delivery.reserve(brief, target, Path.cwd().resolve(), ceiling["files"])
    if preview_only or preview_id is not None:
        window = window_choice(owner, p["host"], snapshot) if owner else None
        snapshot_data = [VERSION, owner, str(Path.cwd().resolve()), str(target), brief, p,
                         window, selections, sources, hashes, targets, ceiling]
        key = hashlib.sha256(json.dumps(snapshot_data, sort_keys=True).encode()).hexdigest()
        if preview_only:
            return {**p, "preview_id":key, "dispatches":0, "selections":selections,
                    "materials":sources, "budget":permissions.limits(brief), "window":window,
                    "shared_materials":{w:[sources[i] for i in permissions.source_indices(brief, w)]
                                        for w in p["jobs"]}}
        require(preview_id == key, "预览后输入、权限、版本、窗口或选型改变，请重新预览。")
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="ds-", dir=target))
    try:
        (root / ".lock").touch(mode=0o600)
        state = {"version": VERSION, "policy_version": VERSION, "root": str(root), "brief": brief, "plan": p,
                 "owner": owner, "budget": permissions.limits(brief), "ceiling": ceiling,
                 "locked_lead": brief["lead"] if brief.get("locked_lead") else None,
                 "started": time.time(), "history": [], "spent": 0,
                 "delivery": targets, "selections":selections, "file_hashes":hashes,
                 "sources": sources, "batch": 0, "jobs": [], "cwd": str(Path.cwd().resolve())}
        start_stage(root, state)
        save(root, state)
    except BaseException:
        shutil.rmtree(root)
        raise
    return summary(root, state)


def summary(root, state, preview=False):
    result = {"run": str(root), "route": state["plan"]["route"], "lead": state["plan"]["lead"],
              "host": state["plan"].get("host", "gpt"), "reason": state["plan"].get("reason"),
              "budget": state.get("budget"), "used": state.get("spent"),
              "stage": state["brief"].get("stage"), "prior_stages": len(state.get("history", [])),
              "need": state["plan"]["need"], "jobs": [], "notice": progress.notice(state)}
    result["used_by_family"] = usage(state)
    for key in ("estimated_by_family", "ability_hints", "awaiting_draft", "depth", "objectives", "objective_checks", "decision", "validation", "max_calls"):
        result[key] = state["plan"].get(key)
    if state.get("draft"):
        result["draft_path"] = state["draft"]["path"]
        result["draft_sha256"] = state["draft"].get("sha256")
    if state["plan"].get("cancelled"):
        result["notice"] = "本轮起草已撤回，未派发。"
    if result["awaiting_draft"]:
        result["notice"] = "将本轮获准草稿写入 draft_path，再执行 bind-draft。尚未派发。"
    result["routing_basis"] = state["plan"].get("routing_basis")
    result["required"] = state["plan"]["required"]
    result["opening_line"] = state["plan"].get("opening_line")
    result["display_ready"] = state["plan"].get("display_ready")
    if state.get("history"):
        last = state["history"][-1]
        result["transition"] = {"reason":last.get("reason"), "retained":last.get("retained", []),
                                "additional_calls":state["plan"].get("estimated_calls"),
                                "pending_checks":adaptive.pending_checks(state)}
    result["closing_line"] = "待起草，未送审。" if result["awaiting_draft"] else progress.closing_line(state)
    if state.get("final"):
        result["receipt"] = state["final"]
    elif state.get("interim"):
        result["stage_receipt"] = state["interim"]
    elif state["plan"]["blocked"]:
        result["blocked"] = "本次只允许本地处理，未派发。说明缺失的协作。"
    if state.get("withdrawn"):
        result["withdrawn"] = state["withdrawn"]
    if state.get("delivery"):
        result["delivery"] = state["delivery"]
    if state.get("confirm"):
        result["confirm"] = state["confirm"]
    for job in state["jobs"]:
        info = {k: v for k, v in job.items() if k not in ("copies", "spec_hash", "copy_hashes", "report_digest") and v is not None}
        if job.get("copies"):
            info["materials"] = [Path(c).name for c in job["copies"]]
        info["task_title"] = progress.title(job)
        if preview and job["status"] == "prepared":
            info["spec"] = (root / job["id"] / "spec.md").read_text(encoding="utf-8")
        result["jobs"].append(info)
    return result


def find_job(state, name):
    require(not state.get("final") and not state.get("interim"), "当前阶段已经结束。")
    for j in state["jobs"]:
        if j["id"] == name:
            return j
    raise ValueError("任务编号不属于当前会话。")


def ensure_owner(state):
    if state.get("owner"):
        actual = os.environ.get("ORCA_AGENT_SESSION_ID", "").removeprefix("orca_session_id:")
        require(state["owner"] == actual, "当前主会话不拥有此任务，不可代为操作。")
    require(str(Path.cwd().resolve()) == state["cwd"], "请回到原任务工作区。")


def verify_host(state, *, snapshot=None):
    ensure_owner(state)
    require(state.get("owner"), "缺少原生主会话。离线预览不能直接派发助手或写入正式文件。")
    host, owner = orca_transport.coordinator(state["plan"]["host"], snapshot=snapshot)
    require(host == state["plan"]["host"] and owner == state["owner"], "主会话已改变。")


def dispatch(root, state, confirm):
    if confirm is None:
        return summary(root, state, preview=True)
    jobs = [j for j in state["jobs"] if j["status"] == "prepared"]
    require(not state.get("final") and jobs and confirm == state.get("confirm"),
            "未获得当前批次确认或已经派发。禁止重发。")
    require(str(Path.cwd().resolve()) == state["cwd"], "工作目录已改变。回到创建任务时的工作区再派发。")
    require(state["brief"]["share"] in ("brief", "files"), "没有跨模型授权。")
    blind = state["plan"]["need"] in division.INDEPENDENT_GOALS
    protected = review_versions(state) if blind else set()
    for job in jobs:
        folder = root / job["id"]
        require(not folder.is_symlink() and (root / job["id"]).resolve().parent == root,
                "派发路径异常。")
        packet = folder / "spec.md"
        require(not packet.is_symlink() and digest(packet) == job["spec_hash"], "简报在预览后发生变化。")
        paths = [Path(c) for c in job["copies"]]
        require(all(c.parent == folder and not c.is_symlink() for c in paths)
                and [digest(c) for c in paths] == job.get("copy_hashes", state["file_hashes"]), "材料副本在预览后发生变化。")
        if protected:
            # Resumed previews may predate the current checks. Inspect the actual outbound payload.
            _, marker, payload = packet.read_text(encoding="utf-8").rpartition("\n{")
            require(marker, "无法核实原有独立任务简报，请重新预览。")
            data = json.loads("{" + payload)
            values = blind_fields(data) + [data.get("question_or_changes", ""), job.get("title_task") or ""]
            check_blind_inputs(protected, values, job.get("copy_hashes", state["file_hashes"]))
    snapshot = {}
    verify_host(state, snapshot=snapshot)
    # Relay may rank the local author without creating a same-family worker.
    p = state["plan"]
    local = p.get("decision", {}).get("candidates", {}).get(p["host"], {})
    if (p["route"] == "relay" and local.get("selection_source") == "window"
            and any(not j.get("parent") for j in jobs)):
        current = window_choice(state["owner"], p["host"], snapshot)
        require(current and current.get("model") == local["requested_model"]
                and same_choice("effort", current.get("effort"), local["requested_effort"]),
                "参与分工的主窗口型号或档位已改变，请重新预览。")
    for job in jobs:
        if job.get("parent") or job.get("selection_source") not in ("window", "window_unknown"):
            continue
        current = window_choice(state["owner"], state["plan"]["host"], snapshot)
        require(current and current.get("model") and current["model"] == job.get("requested_model")
                and same_choice("effort", current.get("effort"), job.get("requested_effort")),
                "主窗口型号或档位未知或已改变，整批未启动。请核实后重新准备或明确指定同侧助手。")
    if "minutes" in state["budget"]:
        require(time.time() < state["started"] + state["budget"]["minutes"] * 60, "已到时间上限，禁止新派发。")
    reserve_batch(state, {j["who"]:j["role"] for j in jobs})
    adaptive.verify_inputs(state)
    orca_transport.preflight(jobs)
    state["spent"] += len(jobs)
    for job in jobs:
        state["selections"][job["who"]].update(requested_model=job.get("requested_model"),
                                              requested_effort=job.get("requested_effort"))
        job["start_ms"] = int(time.time() * 1000)
        job["status"] = "sending"
    del state["confirm"]
    save(root, state)
    orca_transport.launch(root, jobs)
    # Do not bind an ambiguous number to a second job. In a parallel collision,
    # neither new receipt is authoritative until independently reconciled.
    ids = [j.get("dispatchId") for j in state["jobs"]] + previous_ids(state)
    for job in jobs:
        number = job.get("dispatchId")
        if number and ids.count(number) > 1:
            for key, audit in (("dispatchId", "conflicting_dispatch_id"),
                               ("taskId", "conflicting_task_id"), ("runId", "conflicting_run_id")):
                if key in job:
                    job[audit] = job.pop(key)
            for field in ("agent", "model", "effort", "model_source", "effort_source", "mismatch",
                          "model_notice", "next", "nextCommands"):
                job.pop(field, None)
            job.update(status="unknown", reason="回执编号重复。核实独立派发与身份后登记，禁止重发。")
    save(root, state)
    return summary(root, state)


def identity(job, recovery, verified_model, verified_effort):
    """A missing field can be supplied from the matching native session, never by guessing."""
    result = {}
    for key, supplied in (("model", verified_model), ("effort", verified_effort)):
        actual = job.get(key)
        requested = job.get("requested_" + key)
        if supplied is not None:
            require(valid_token(supplied) and text(recovery), "人工核对型号或档位需同时提供 --recovery 依据。")
            refine = (key == "model" and text(actual) and actual.lower() == job["who"]
                      and family(job["who"], supplied) and supplied.lower() != job["who"])
            require(not actual or same_choice(key, actual, supplied) or refine, "人工核实信息与回执不符。")
            if not actual or refine:
                result[key] = supplied
                result[key + "_source"] = "native_check"
                actual = supplied
        if key == "model":
            require(family(job["who"], actual) and actual.lower() != job["who"],
                    "请用实际型号 ID 补证，单独家族名不可核实型号。需 --verified-model 和 --recovery。")
        if requested:
            require(same_choice(key, actual, requested), "尚未核实指定型号或档位，请对照原生会话补充实际值与 --recovery。")
    return result


def identify(root, state, name, dispatch_id, recovery, verified_model, verified_effort=None):
    job = find_job(state, name)
    require(job["status"] == "waiting" and text(dispatch_id) and dispatch_id == job.get("dispatchId")
            and not job.get("mismatch"), "只能核对本次已派发、尚未登记回报的对应助手。")
    require(not any(j is not job and j.get("dispatchId") == dispatch_id for j in state["jobs"]),
            "派发编号与另一任务重复，不能登记身份。")
    fields = identity(job, recovery, verified_model, verified_effort)
    require(fields, "当前回执已有相同的身份信息。")
    job.update(fields, identity_evidence=recovery)
    job.pop("model_notice", None)
    save(root, state)
    return summary(root, state)


def save_report(folder, content):
    """After an interruption, accept only the exact previously stored report."""
    require(not folder.is_symlink() and folder.is_dir(), "回报目录异常。")
    dest = folder / "report.txt"
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(content.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
            try:
                os.link(temp, dest)
            except FileExistsError:
                require(not dest.is_symlink() and dest.is_file() and dest.stat().st_nlink == 1
                        and dest.read_bytes() == content.encode("utf-8"),
                        "发现冲突的待登记回报。请核对原件，不可覆盖。")
        finally:
            temp.unlink(missing_ok=True)
    return dest


def record(root, state, name, dispatch_id, report, failed=False, recovery=None,
           verified_model=None, verified_effort=None, task_id=None, access=None):
    job = find_job(state, name)
    require(text(report), "需记录实际回报或已确认的失败原因。")
    require(job["status"] in ("waiting", "unknown", "sending"), "当前状态不接受结果或重复回报。")
    if job["status"] != "waiting":
        require(text(recovery), "派发状态不明。请查验 Orca 任务编号和回执并注明核实依据。")
    expected = job.get("dispatchId")
    if task_id is not None or (state.get("owner") and dispatch_id is not None):
        require(text(task_id) and (not job.get("taskId") or job["taskId"] == task_id),
                "需同时核对 worker_done 的任务编号和派发编号。")
    if dispatch_id is None:
        require(failed and not expected and job["status"] in ("unknown", "sending") and text(recovery),
                "仅在已核实未创建派发、无已知编号并提供 --failed 和 --recovery 时可省略编号。")
    else:
        require(text(dispatch_id) and (not expected or dispatch_id == expected), "派发编号不匹配。")
        require(dispatch_id not in previous_ids(state)
                and not any(j.get("dispatchId") == dispatch_id and j is not job for j in state["jobs"]),
                "该回报已经归属于其他任务。")
    require(not job.get("mismatch") or failed, "助手或型号不符，不可作为成功结果。")
    require(not failed or (verified_model is None and verified_effort is None),
            "失败登记不应标为已核实型号。")
    verified = {} if failed else identity(job, recovery, verified_model, verified_effort)
    if not failed and state["version"] not in ("1.0.0", "1.0.1"):
        require([digest(Path(c)) for c in job["copies"] if not Path(c).is_symlink()]
                == job.get("copy_hashes", state.get("file_hashes", [])), "回报前副本发生变化，不能采信。")
        job["access"] = permissions.check_access(job, report, access)
    if task_id:
        job["taskId"] = task_id
    if not failed:
        drafts.verify(state)
    dest = save_report(root / name, report)
    job.update(status="failed" if failed else "succeeded", report=str(dest), report_digest=digest(dest), **verified)
    if not failed and state["plan"]["need"] == "draft-review" and job["role"] in ("author","revise"):
        state["draft"] = {"path":str(dest), "sha256":job["report_digest"]}
    if dispatch_id is not None:
        job["dispatchId"] = dispatch_id
    if failed or job.get("model"):
        job.pop("model_notice", None)
    if recovery:
        job["recovery"] = recovery
    save(root, state)
    return summary(root, state)


def cancel(root, state, reason):
    """Only cancel a never-sent batch. Interrupted sends must be reconciled."""
    jobs = [j for j in state["jobs"] if j["status"] == "prepared"]
    if state["plan"].get("awaiting_draft") and text(reason):
        require(not state.get("final") and not state.get("interim") and not state["jobs"], "任务已结束。")
        state["plan"].update(awaiting_draft=False, cancelled=True)
        state["draft"]["cancelled"] = reason
        save(root, state)
        return summary(root, state)
    require(not state.get("final") and not state.get("interim") and jobs and state.get("confirm")
            and text(reason), "只可撤回确定尚未发出的批次，并注明原因。")
    for job in jobs:
        if job.get("parent") and job["role"] in ("focus", "revise", "merge"):
            # Retain the preview on disk and its audit entry, never count it as work.
            state.setdefault("withdrawn", []).append({
                "id": job["id"], "who": job["who"], "role": job["role"],
                "reason": reason, "sent": False, "stage": state["brief"].get("stage")})
            if "prior_lead" in job:
                state["plan"]["lead"] = job["prior_lead"]
            state["jobs"].remove(job)
        else:
            job.update(status="failed", reason=reason, sent=False)
    del state["confirm"]
    save(root, state)
    return summary(root, state)


def check_follow(state, who, role, note, issue=None):
    jobs = state["jobs"]
    require(not state.get("final") and not state.get("interim") and jobs
            and not any("written" in v for v in state.get("delivery", {}).values())
            and all(j["status"] in DONE for j in jobs),
            "需先收齐首轮回报，本地任务或已关闭的任务不可追问。")
    require(all(j["status"] == "succeeded" for j in jobs), "存在失败回报，保留缺口，勿自动启动更多任务。")
    require(role in ("focus", "revise", "merge") and text(note), "提供关键分歧或有依据的修订意见。")
    if state["plan"]["need"] in division.INDEPENDENT_GOALS:
        check_blind_inputs(review_versions(state), [note])
    require(state["plan"]["route"] != "solo" or role == "revise",
            "单方主创只接受一次必要的修订，不追加双边质询。")
    require(not any(j["role"] == role or j["role"] == "revise" for j in jobs)
            and (role == "merge" or all(role not in item["followed"] for item in state.get("history", []))),
            "每项任务最多一次聚焦质询、一次必要的主创修订。")
    target = [j for j in jobs if j["who"] == who]
    require(target, "只可继续本次实际参与的助手。")
    if role != "merge" and any(j["role"] == "merge" for j in jobs):
        require(role == "revise", "已交主创合并，不能再次质询。")
    require(not issue or role == "revise", "质询无需修订类型。")
    if role == "merge":
        require(state["plan"].get("merge_required") and state["plan"]["lead"] == who,
                "仅可将两路成果交给指定的对侧合并主创。")
    if role == "revise":
        require(not state["plan"].get("merge_required") or any(j["role"] == "merge" for j in jobs),
                "先按约定合并，不能用修订替代合并。")
        locked = state.get("locked_lead") or (state["brief"].get("lead") if state["brief"].get("locked_lead") else None)
        require(not locked or who == locked, "已锁定主创，不能由另一方修订定稿。")
        require(state["version"] in ("1.0.0", "1.0.1") or issue in ("fact", "logic", "test", "requirement"),
                "仅有事实、推导、测试或明确要求方面的实质问题可发起修订，请用 --issue 说明。")
        require(target[0]["role"] in AUTHOR_ROLES and state["plan"]["lead"] in ("open", who),
                "审查者或材料整理者不能接管定稿。")
    adaptive.verify_inputs(state)
    reserve_batch(state, {who:role})
    return target[-1]["dispatchId"]


def follow(root, state, who, role, note, issue=None):
    parent = check_follow(state, who, role, note, issue)
    add_batch(root, state, {who: role}, parent=parent, note=note)
    if role == "revise":
        state["jobs"][-1]["prior_lead"] = state["plan"]["lead"]
        state["plan"]["lead"] = who
        state["jobs"][-1]["issue"] = issue
    save(root, state)
    return summary(root, state)


def previous_ids(state):
    return [n for stage in state.get("history", []) for n in stage["ids"]]


def overall(state, result):
    result["pending_checks"] = adaptive.pending_checks(state, result)
    for gap in result["pending_checks"]:
        if gap["stage"] > len(state.get("history", [])):
            continue  # check_close already reports this stage's unresolved items.
        note = f'第 {gap["stage"]} 阶段 · {gap["claim"]} — {gap["evidence"]}'
        if note not in result["open"]:
            result["open"].append(note)
        if result["outcome"] == "complete":
            result["outcome"] = "open"
    for gap in unstructured_history_gaps(state):
        if gap not in result["open"]:
            result["open"].append(gap)
        if result["outcome"] == "complete":
            result["outcome"] = "open"
    if incomplete_required_stage(state):
        result["outcome"] = "partial"
        for stage in state.get("history", []):
            for part in stage.get("outputs", []):
                if part["status"] == "failed":
                    result["open"].append(f'{stage["stage"]}的{part["output"]}未交付，补做内容单列。')
        result["open"].append("先前明确要求的协作有缺失，未计作完整完成。")


def finalize(state, result):
    result["stages"] = state.get("history", [])
    if state.get("withdrawn"):
        result["withdrawn"] = state["withdrawn"]
    result["closing_line"] = progress.closing_line(state, result)
    result["minutes"] = minutes.render(state, result)
    state["final"] = result


def seal(root, state):
    require(state.get("interim") and not state.get("final"), "只有已登记的阶段可直接结束。")
    require(not state.get("unverified_legacy_history"),
            "旧版跨阶段状态缺少初始授权上限与主创锁记录，请检查历史记录。")
    adaptive.verify_inputs(state)
    result = state.pop("interim")
    if "stage_outcome" in result:
        result["outcome"] = result.pop("stage_outcome")
        result["open"] = result.pop("stage_open")
    locked = state.get("locked_lead") or (state["brief"].get("lead") if state["brief"].get("locked_lead") else None)
    if locked:
        require(result.get("author") in (locked, "undecided"), "不可替换用户锁定的主创。")
    overall(state, result)
    finalize(state, result)
    save(root, state)
    return summary(root, state)


def finish(root, state, report, interim=False):
    require(not state.get("final") and not state.get("interim"), "任务已结束，请查看原有回执。")
    require(not state.get("unverified_legacy_history"),
            "旧版跨阶段状态缺少初始授权上限与主创锁记录，请检查历史记录。")
    require(isinstance(report, dict), "需要结构化交付依据。")
    core = {k: v for k, v in report.items() if k != "delivery_checks"}
    require("approved" not in state or core == state["approved"], "交付依据与写入前核准记录不符。")
    adaptive.verify_inputs(state)
    result = check_close(state, core)
    result["artifacts"] = {j["id"]:j["report_digest"] for j in state["jobs"]
                           if j.get("report_digest") and j["id"] in result["models"]}
    result["generated_hashes"] = sorted({j["report_digest"] for j in state["jobs"] if j.get("report_digest")})
    result["outputs"] = [{"job":j["id"], "output":j["output"], "status":j["status"]}
                         for j in state["jobs"] if j.get("output")]
    signals = state["brief"].get("signals", {})
    if state["plan"]["need"] == "handoff" and signals.get("upstream"):
        result["outputs"].extend({"job":j["id"], "output":signals["upstream"], "status":j["status"]}
                                 for j in state["jobs"] if j["role"] == "evidence")
    if interim:
        # Normal transitions depend on this stage alone. The receipt shows all outstanding work.
        result["stage_outcome"] = result["outcome"]
        result["stage_open"] = list(result["open"])
    overall(state, result)
    if (state.get("delivery") and result["outcome"] != "complete"
            and not any("written" in v for v in state["delivery"].values())
            and not report.get("delivery_checks")):
        result["open"].append("未正式交付文件。")
    else:
        checked = delivery.verify(state, report)
        if checked:
            result["delivery_checks"] = checked
            for name, proof in checked.items():
                if not proof["passed"]:
                    result["open"].append(f'{name} 未通过最终核验。{proof["evidence"]}')
                    if result["outcome"] == "complete":
                        result["outcome"] = "open"
    result["calls"] = state["spent"]
    result["used_by_family"] = usage(state)
    if interim:
        require(not state.get("delivery"), "正式写入只在最终阶段进行。")
        result["minutes"] = minutes.render(state, result)
        result["review_key"] = adaptive.review_key(state, result)
        state["interim"] = result
    else:
        finalize(state, result)
    save(root, state)
    return summary(root, state)


def advance(root, state, brief, reason, reassign=False, *, preview=False):
    """Same owner, ledger and time budget. A stage sees only a fresh public allowlist."""
    require(not state.get("unverified_legacy_history"),
            "旧版跨阶段状态缺少初始授权上限与主创锁记录，不可继续推进阶段。")
    bindings = adaptive.verify_inputs(state)
    prior = state.get("interim")
    require(prior and not state.get("final") and text(reason), "请先 finish --stage，再说明阶段交接理由。")
    require(isinstance(brief, dict) and text(brief.get("stage")), "请指明新阶段名称。")
    brief = permissions.expand(brief)
    require("ceiling" not in brief, "任务级授权上限只能在 prepare 时设定，阶段切换不能修改。")
    old = state["brief"]
    host = state["plan"]["host"]
    require(brief.get("host", host) == host, "任务中途不能更换协调者。")
    require("budget" not in brief or brief["budget"] == state["budget"], "交接不能重置调用预算。")
    locked = state.get("locked_lead") or (old.get("lead") if old.get("locked_lead") else None)
    if locked:
        require(brief.get("lead") == locked and brief.get("locked_lead") is True,
                "已锁定主创，后续阶段须保持同一 lead 且维持 locked_lead。")
    policy = state.get("policy_version", state["version"])
    legacy = policy not in V12_PLUS
    solo_supplement = False
    if reassign:
        require(not any(item["reassign"] for item in state["history"]), "已用完一次计划外重分工。")
        require(not legacy or not state["plan"]["required"] or (brief.get("mode", "auto") != "auto"
                                                or brief.get("both")), "不能自动取消明确要求的协作。")
    else:
        known = {old.get("stage", "起始阶段")} | {s["stage"] for s in state["history"]}
        outcome = prior.get("stage_outcome", prior["outcome"])
        gaps = prior.get("stage_open", prior["open"])
        previous = state["plan"]
        solo_supplement = (outcome == "open" and previous["need"] == "none" and not state["jobs"]
                           and not previous["required"] and not previous["blocked"]
                           and not previous.get("cancelled"))
        structured = (not legacy and outcome == "open" and (prior.get("collab_complete") or solo_supplement)
                      and prior.get("free_open") == [] and gaps and
                      all(any(v["method"] == "unresolved" and gap == k + " — " + v["evidence"]
                              for k, v in prior["verification"].items()) for gap in gaps))
        require((outcome == "complete" or structured) and brief["stage"] not in known,
                "常规交接要求前一阶段完整完成，且使用新阶段名称。")
    brief = dict(brief, host=host, budget=state["budget"])
    reviewed = any(item.get("collab_complete") and any(
        w["status"] == "succeeded" for w in item.get("partner_work", []))
        for item in state["history"] + [prior])
    brief, candidates = resolve_roles(brief, state.get("owner"), legacy=legacy)
    fresh = plan(brief, candidates=candidates, legacy=legacy, v12=policy == "1.2.0", reviewed=reviewed and not reassign)
    if solo_supplement:
        require(fresh["need"] == "none", "单方未决项仅可在本地补证，不能借补证发起协作。")
    adaptive.validation_rules([*state["history"], state["plan"], fresh])
    if not legacy and reassign and state["plan"]["required"]:
        require(fresh["required"] and fresh["jobs"], "不能取消必需协作。")
    brief["need"] = fresh["need"]
    stage_sources = file_sources(brief)
    permissions.check_ceiling(state["ceiling"], brief, stage_sources, fresh)
    stage_hashes = [digest(Path(f)) for f in stage_sources]
    if policy in V13:
        check_artifact(brief, stage_sources, stage_hashes, prior, review_versions(state))
        completed = [o["output"] for stage in state["history"] + [prior]
                     for o in stage.get("outputs", []) if o["status"] == "succeeded"]
        requested = [v["output"] for v in brief.get("signals", {}).get("parts", {}).values()]
        if fresh["need"] == "handoff" and fresh["lead"] == host:
            requested.append(brief.get("signals", {}).get("upstream"))
        require(not set(completed).intersection(requested), "不可重复派发已交付的子成果。")
    if reassign:
        old_files = state.get("sources") or [str(Path(f).expanduser().resolve()) for f in old.get("files", [])]
        permissions.check_reassignment(old, brief, fresh, old_files, stage_sources)
        require((fresh["route"], fresh["lead"], fresh["jobs"]) !=
                (state["plan"]["route"], state["plan"]["lead"], state["plan"]["jobs"]),
                "请调整实际分工，不能借此重发同一任务。")
    if fresh["jobs"]:
        require(state["spent"] + fresh["estimated_calls"] <= state["budget"]["jobs"],
                "剩余预算不足以完成下一阶段。")
        used = usage(state)
        permissions.check_budget(state["budget"], fresh["estimated_by_family"], used)
        followed = {role for item in state["history"] for role in item["followed"]}
        followed.update(j["role"] for j in state["jobs"])
        fresh["max_calls"] = max_calls(state["budget"], fresh["estimated_by_family"],
                                       [fresh], used, followed)
    # Check the same paths, budgets and disclosure constraints before either branch.
    targets = delivery.reserve(brief, root.parent, Path(state["cwd"]), state["ceiling"]["files"])
    permissions.constrain_sources(dict(brief=brief, plan=fresh, sources=stage_sources,
                                       file_owners=dict(state.get("file_owners", {}))))
    selections = selections_for(brief, fresh["jobs"], candidates, state.get("owner"), legacy=legacy)
    if preview:
        return fresh
    state["prior_inputs"] = bindings
    if brief.get("locked_lead"):
        state["locked_lead"] = brief["lead"]
    jobs = state["jobs"]
    state.setdefault("past_jobs", []).extend({k: j[k] for k in (
        "id", "who", "status", "sent", "keep_open", "dispatchId", "taskId", "runId", "copies", "copy_hashes", "spec_hash"
    ) if k in j} for j in jobs)
    state["history"].append({
        "stage": old.get("stage", "起始阶段"), "host": host,
        **adaptive.stage_scope(state), "outputs":prior.get("outputs", []),
        "validation":state["plan"].get("validation", {}),
        "reviewed_sha256":prior.get("reviewed_sha256"),
        "artifacts":prior.get("artifacts", {}),
        "generated_hashes":prior.get("generated_hashes", []),
        "contributions":prior.get("contributions"),
        "retained":[j.get("output",j["id"]) for j in jobs if j["id"] in prior["models"]],
        "route": prior["route"], "outcome": prior.get("stage_outcome", prior["outcome"]),
        "collab_complete": prior.get("collab_complete", prior["outcome"] == "complete"),
        "author": prior["author"], "partner_work": prior.get("partner_work", []),
        "routing_basis": prior.get("routing_basis"),
        **({"free_open": prior["free_open"]} if "free_open" in prior else {}),
        "required": state["plan"]["required"], "locked_lead": bool(locked or old.get("locked_lead")),
        "open": prior.get("stage_open", prior["open"]), "impact": prior["impact"],
        "models": prior["models"], "verification": prior["verification"], "decisions": prior["decisions"],
        "reason": reason, "reassign": reassign,
        "ids": [j["dispatchId"] for j in jobs if j.get("dispatchId")],
        "followed": [j["role"] for j in jobs if j["role"] in ("focus", "revise", "merge")]})
    state["file_hashes"] = stage_hashes
    state.pop("interim")
    state.update(brief=brief, plan=fresh, jobs=[], selections=selections,
                 delivery=targets,
                 sources=stage_sources, version=VERSION)
    state.pop("draft", None)
    start_stage(root, state)
    save(root, state)
    return summary(root, state)
