"""Local coordination policy. No provider calls, no execution of evidence text."""
from decimal import Decimal
from math import isfinite

from workflow import require, strings, text

GUIDANCE = {
    "light": "只检查指定要点，列出实质错误和依据。",
    "standard": "逐项对照交付标准，标明依据和缺口。",
    "deep": "独立检查关键假设、适用范围和反例，给出可复核的步骤。",
    "strict": "逐项提供可复查的定位、复算或实测记录，缺证据的结论保留未决。"
}
TYPES = {"number":"calculation", "units":"calculation", "source":"source", "test":"test"}


def depth(s):
    difficulty = s.get("difficulty", "normal")
    require(difficulty in ("simple", "normal", "complex"), "未知 difficulty。")
    if s.get("risk") == "critical":
        minimum = "strict"
    elif (difficulty == "complex" or s.get("complexity") == "multi_stage"
          or s.get("risk") in ("method_sensitive", "premise_disputed")
          or {"verify", "dispute"}.intersection(s.get("objectives", []))
          or s.get("objective") in ("verify", "dispute")):
        minimum = "deep"
    elif difficulty == "simple" and s.get("risk", "normal") == "normal":
        minimum = "light"
    else:
        minimum = "standard"
    level = s.get("depth", minimum)
    require(isinstance(level, str) and level in GUIDANCE, "未知 depth。")
    require(list(GUIDANCE).index(level) >= list(GUIDANCE).index(minimum),
            "协作深度低于当前难度或风险要求，请核对简报。")
    return level


def required_objectives(plan, goals):
    from division import INDEPENDENT_GOALS
    # A risk-driven detour can settle a premise without producing the requested output.
    primary = INDEPENDENT_GOALS.get(plan["need"])
    if (len(goals) > 1 or (primary and primary not in goals)
            or ("review" in goals and plan["need"] != "review")):
        return ["objective:" + g for g in goals]
    return []


def describe(b, plan, candidates):
    from division import objectives
    from abilities import prefer_local
    s = b.get("signals", {})
    goals = objectives(s)
    level = depth(s)
    checks = set(b.get("checks", []))
    rules = s.get("validation", {})
    require(isinstance(rules, dict) and set(rules) <= checks
            and all(isinstance(v, str) and v in TYPES for v in rules.values()),
            "validation 须为 checks 中的项目指定 number、units、source 或 test。")
    if level == "strict":
        require(checks and set(rules) == checks, "严格核验须为每项 checks 明确 validation。")
    if plan["need"] == "split" and s.get("kind") == "code":
        require(rules.get("integration", "test") == "test", "代码集成须使用 test 核验。")
        # Persist the built-in requirement with explicit rules, including across stages.
        rules = dict(rules, integration="test")
    selected = candidates or {w:{"requested_model":m,
                                 "requested_effort":b.get("efforts", {}).get(w),
                                 "selection_source":"request"} for w,m in b.get("models", {}).items()}
    hints = plan["ability_hints"]
    if b.get("lead", "auto") != "auto":
        basis = "用户指定主创"
    elif s.get("author_tools"):
        basis = "已按所需工具和授权筛选主创"
    elif (plan["need"] == "draft-review" and plan["lead"] == plan["host"]
          and prefer_local(b, plan["host"], hints)):
        basis = "在预算偏好下由主窗口起草"
    elif plan["lead"] == "open":
        basis = "独立交付后按证据裁决，暂不指定主创"
    elif plan["need"] in ("review", "split"):
        basis = "主会话负责原稿或合并"
    else:
        basis = "按角色能力匹配" if hints else "按任务类型与默认规则分工"
    if plan["lead"] != "open":
        basis += "，主创为 " + plan["lead"]
    if plan["need"] == "independent-check" and plan["jobs"]:
        deducer = next(w for w,role in plan["jobs"].items() if role == "deduce")
        basis += "，" + ("用户指定" if "deducer" in b else "建议") + deducer + " 推导"
    measured = sum(h["basis"] == "measured" for h in hints)
    if hints:
        basis += f"，{len(hints)} 项能力中有 {measured} 项纳入配对评测，其余使用经验档案"
    return {"depth":level, "objectives":goals, "validation":rules,
            "objective_checks":required_objectives(plan, goals),
            "decision":{"reason":plan["routing_basis"], "roles":basis, "guidance":GUIDANCE[level],
                        "candidates":selected, "snapshot":"resolved" if candidates else "explicit_only",
                        "deducer_locked":"deducer" in b}}


def numeric(value):
    return type(value) in (float, int) and abs(value) <= 1e308 and isfinite(value)


def dimension(d):
    return (isinstance(d, dict) and set(d) <= {"M","L","T","I","Theta","N","J"}
            and all(type(v) is int and v != 0 for v in d.values()))


def validate(claim, entry, kind):
    if entry["method"] == "unresolved":
        return
    require(entry.get("passed", True) is True, f"「{claim}」未通过，请标 unresolved。")
    if not kind:
        return
    require(entry["method"] == TYPES[kind], f"「{claim}」核验方法不符。")
    if kind == "number":
        a, b, tol = (entry.get(k) for k in ("observed", "reference", "atol"))
        ok = (all(numeric(x) for x in (a,b,tol)) and tol >= 0 and abs(Decimal(str(a))-Decimal(str(b))) <= Decimal(str(tol))
              and text(entry.get("unit")))
    elif kind == "units":
        a, b = entry.get("actual_dim"), entry.get("expected_dim")
        ok = dimension(a) and dimension(b) and a == b
    elif kind == "source":
        ok = all(text(entry.get(k)) for k in ("locator", "excerpt"))
    else:
        ok = entry.get("passed") is True and text(entry.get("command")) and text(entry.get("result"))
    require(ok, f"「{claim}」{kind} 记录不完整或未通过，请补证或标 unresolved。")


def review_key(state, receipt):
    """Identify one exact stage. Never substitute this key for a review receipt."""
    import hashlib
    import json
    payload = [state["root"], len(state.get("history", [])), state["brief"],
               state.get("file_hashes", []), state.get("draft", {}).get("sha256"),
               receipt.get("artifacts"), receipt["verification"]]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def validation_rules(stages):
    rules = {}
    for stage in stages:
        for claim, kind in stage.get("validation", {}).items():
            require(rules.setdefault(claim, kind) == kind,
                    f"跨阶段核验项「{claim}」须沿用 {rules[claim]}，不同项目请另取名称。")
    return rules


def review_binding(state):
    """Identify the reviewed text without forwarding it to a later stage."""
    plan, b = state["plan"], state["brief"]
    if plan["need"] == "draft-review":
        return state.get("draft", {}).get("sha256")
    from division import blind_review
    local = plan["need"] == "none" and "review" in plan.get("objectives", [])
    if not local and plan["need"] != "review" and not blind_review(plan["need"], b.get("signals", {})):
        return None
    ref = b.get("signals", {}).get("artifact_ref", "")
    if isinstance(ref, str) and ref.startswith("file:"):
        index = ref[5:]
        hashes = state.get("file_hashes", [])
        require(index.isdecimal() and 1 <= int(index) <= len(hashes), "待审版本未获文件授权。")
        return hashes[int(index)-1]
    if b.get("packet"):
        import hashlib
        return hashlib.sha256(b["packet"].encode()).hexdigest()
    return None


def objective_checks(state, checks):
    """Missing deliverables remain structured gaps, resolvable in a subsequent stage."""
    plan = state["plan"]
    goals = plan.get("objectives", [])
    result = dict(checks)
    for key in required_objectives(plan, goals):
        result.setdefault(key, {"method":"unresolved", "evidence":"缺少该交付目标的单独验收记录"})
    review = result.get("objective:review")
    if isinstance(review, dict) and review.get("method") != "unresolved" and not review_binding(state):
        require("resolves_stage" not in review, "补审须先绑定原稿。")
        result["objective:review"] = {"method":"unresolved","evidence":"须绑定并核对原待审稿"}
    return result


def stage_scope(state):
    plan, brief = state["plan"], state["brief"]
    ref = brief.get("signals", {}).get("artifact_ref", "")
    return {"need": plan["need"], "review_binding": review_binding(state),
            "objectives": list(plan.get("objectives", [])),
            "required": bool(plan.get("required")),
            "stage_draft": str(ref).startswith("stage:"),
            "declared_checks": [*brief.get("checks", []), *plan.get("objective_checks", [])]}


def pending_checks(state, result=None):
    """Replay earlier stages and, when provided, the current receipt."""
    pending, drafts = {}, set()
    stages = list(state.get("history", []))
    current = None
    if result is not None:
        current = dict(result, **stage_scope(state))
        stages.append(current)
    for number, item in enumerate(stages, 1):
        binding = item.get("review_binding")
        generated = item.get("need") == "draft-review" or item.get("stage_draft") or binding in drafts
        # A prior worker report is still generated text if resubmitted as a file or packet.
        drafts.update(item.get("artifacts", {}).values())
        drafts.update(item.get("generated_hashes", ()))
        if binding and generated:
            drafts.add(binding)
        if item.get("reviewed_sha256"):
            drafts.add(item["reviewed_sha256"])
        incomplete = (item.get("outcome") == "partial"
                      or (item.get("required") and not item.get("collab_complete")))
        for name, entry in item.get("verification", {}).items():
            explicit = "resolves_stage" in entry
            target = entry.get("resolves_stage")
            if entry["method"] == "unresolved":
                require(not explicit, "未决记录不能同时补证。")
                gap = dict(stage=number, claim=name, evidence=entry["evidence"])
                if name == "objective:review" or binding:
                    gap["review_binding"] = binding
                pending[number, name] = gap
                continue
            if incomplete:
                require(not explicit or item is not current,
                        "当前阶段协作未完成或身份未核实，不能消解前序阶段的未决核验项。")
                continue
            eligible = [key for key in pending if key[1] == name]
            if name == "objective:review":
                matches = [key for key in eligible if binding and pending[key].get("review_binding") == binding]
                # A newly required review has its own paper. Only a supplement can
                # supply an original that was missing from the earlier stage.
                supplement = explicit or name not in item.get("declared_checks", [])
                if not matches and binding and not generated and supplement:
                    matches = [key for key in eligible if not pending[key].get("review_binding")]
                eligible = matches
            elif name == "integration" and item.get("need") == "split":
                eligible = []  # The new module must pass its own integration test.
            else:
                if not explicit and name in item.get("declared_checks", []):
                    eligible = []
                elif not explicit and binding and "review" in item.get("objectives", []):
                    eligible = [key for key in eligible
                                if pending[key].get("review_binding") in (None, binding)]
            if explicit:
                require(type(target) is int and (target, name) in eligible,
                        f"「{name}」的 resolves_stage 须对应尚未解决的同项记录及原稿版本。")
                eligible = [(target, name)]
            if len(eligible) != 1:
                continue
            if not item.get("decisions"):
                require(item is not current, "消解前序阶段的未决核验项须在 decisions 记录补证依据与适用范围。")
                continue  # Legacy receipts without a resolution basis cannot clear a gap.
            del pending[eligible[0]]
    return list(pending.values())


def verify_inputs(state):
    """Recheck local evidence before any decision that relies on it, including seal."""
    from pathlib import Path
    from delivery import digest
    import drafts
    receipt = state.get("interim")
    if receipt and receipt.get("review_key"):
        require(receipt["review_key"] == review_key(state, receipt), "阶段版本与回执不符。")
    drafts.verify(state)
    sources = state.get("sources", [])
    hashes = state.get("file_hashes", [])
    require(len(sources) == len(hashes) == len(state["brief"].get("files", [])),
            "原件清单与已记录版本不匹配，请重新准备任务。")
    from division import local_draft_index
    withheld = local_draft_index(state["brief"])
    if withheld is not None:
        require(hashes.count(hashes[withheld]) == 1 and all(
            hashes[withheld] not in j.get("copy_hashes", []) for j in state["jobs"]),
            "独立判断材料包含原稿副本，请重新准备任务。")
    inputs = list(zip(sources, hashes))
    draft = state.get("draft", {})
    if draft.get("sha256"):
        inputs.append((draft["path"], draft["sha256"]))
    for job in state["jobs"]:
        if job["status"] != "succeeded":
            continue  # Failed work is never credited. Allow partial closure.
        copies = job.get("copies", [])
        expected = job.get("copy_hashes", hashes)
        require(len(copies) == len(expected), "副本清单不匹配。")
        inputs.extend(zip(copies, expected))
        if job.get("report_digest"):
            inputs.append((job["report"], job["report_digest"]))
        if job.get("spec_hash"):
            inputs.append((str(Path(state["root"]) / job["id"] / "spec.md"), job["spec_hash"]))
    bindings = dict(state.get("prior_inputs", {}))
    for name, expected in inputs:
        require(bindings.setdefault(name,expected) == expected, "同一材料存在不同版本，须重新核验。")
    for name, expected in bindings.items():
        path = Path(name)
        require(path.is_file() and not path.is_symlink() and path.resolve() == path
                and digest(path) == expected, "材料、简报或回报已改变，需重新核验。")
    return bindings


def review_scope(state, feedback):
    receipt = state.get("interim")
    require(receipt and receipt.get("collab_complete") and receipt.get("review_key")
            and feedback.get("review_key") == receipt["review_key"],
            "缺少当前阶段有效回执，不能沿用旧结论。")
    verify_inputs(state)
    checks = receipt["verification"]
    changed, deps = feedback.get("changed"), feedback.get("dependencies")
    require(strings(changed) and set(changed) <= checks.keys() and isinstance(deps, dict)
            and deps.keys() == checks.keys() and all(strings(v) and set(v) <= checks.keys()
                                                     for v in deps.values()),
            "须逐项声明核验依赖和本次变化，不能推测缺失的依赖。")
    prior_open = {g["claim"] for g in receipt.get("pending_checks", []) if g["claim"] in checks}
    dirty = set(changed) | {k for k,v in checks.items() if v["method"] == "unresolved"} | prior_open
    while True:
        expanded = dirty | {k for k,items in deps.items() if dirty.intersection(items)}
        if expanded == dirty:
            break
        dirty = expanded
    return {"recheck":sorted(dirty), "reference_only":sorted(checks.keys() - dirty)}


def assess(root, state, feedback):
    """Recommend a validated transition without mutating the run or starting a worker."""
    import time
    import session
    require(isinstance(feedback, dict) and set(feedback) <= {
        "event", "expected", "target", "issue", "next_brief", "review_key", "changed", "dependencies"
    }, "反馈字段无效。")
    event = feedback.get("event")
    require(event in ("sufficient", "missing_data", "conflict", "correction", "method_failed",
                      "review_scope"), "未知阶段反馈。")
    plan, jobs = state["plan"], state["jobs"]

    def result(action, reason, **details):
        return dict(action=action, reason=reason, dispatches=0, spent=state["spent"], **details)

    if state.get("final"):
        return result("stop", "已结束，保留原回执。")
    if any(j["status"] not in session.DONE for j in jobs):
        if any(j["status"] not in (*session.DONE, "prepared") for j in jobs):
            return result("recover", "先核实原派发，禁止重复启动。")
        return result("pending", "已有未发送批次，先核对预览或撤回。")
    if plan.get("awaiting_draft"):
        return result("bind_draft", "需要本轮草稿和版本绑定。")
    if plan.get("blocked") or plan.get("cancelled") or any(j["status"] == "failed" for j in jobs):
        return result("unresolved", "存在阻断、撤回或失败回报，保留缺口。")
    if event == "review_scope":
        return result("review_scope", "仅提示复查范围，正式验收仍需证据。", **review_scope(state, feedback))
    try:
        verify_inputs(state)
    except (ValueError, OSError) as error:
        return result("unresolved", str(error))
    if event == "missing_data":
        return result("unresolved", "缺原始材料，记录未决项并停止追加。")
    expected = feedback.get("expected")
    merge = plan.get("merge_required") and not any(j["role"] == "merge" for j in jobs)
    if state.get("interim") and merge:
        return result("unresolved", "已登记的阶段缺少合并回报，不能直接继续。")
    if not merge and event == "sufficient":
        receipt = state.get("interim")
        if receipt:
            pending = pending_checks(state, receipt)
            if pending or receipt["outcome"] != "complete":
                return result("unresolved", "阶段仍有缺口。可补证后继续，或保留未决项封存。",
                              pending_checks=pending, open=receipt["open"])
            return result("seal", "阶段已验收，可封存现有结果。")
        return result("verify", "先按原核验要求检查证据，未决项不得消除。")
    if not merge and not text(expected):
        return result("unresolved", "未说明能取得什么新增证据，停止追加。")
    budget = state["budget"]
    if "minutes" in budget and time.time() >= state["started"] + budget["minutes"] * 60:
        return result("unresolved", "已达到时间上限。")
    try:
        if merge:
            role, who, expected = "merge", plan["lead"], "按约定先完成必要合并"
        elif event == "method_failed":
            require(not any(stage["reassign"] for stage in state["history"]), "已用完一次计划外重分工。")
            require(state["spent"] < budget["jobs"], "总预算已耗尽。")
            if not state.get("interim"):
                require(not state.get("delivery"), "正式写入只在最终阶段进行。")
                return result("finish_stage", "先登记失败方法和未决项，下一阶段须重新核对权限和预算。")
            fresh = session.advance(root, state, feedback.get("next_brief"), expected, True, preview=True)
            require(not fresh["blocked"] and fresh["jobs"], "下一阶段缺少可执行分工或授权。")
            return result("reassign", expected, proposed=fresh)
        else:
            role = "focus" if event == "conflict" else "revise"
            who = feedback.get("target")
            require(who in ("gpt","gemini"), "必须指定实际参与的助手。")
        issue = feedback.get("issue") if role == "revise" else None
        session.check_follow(state, who, role, expected, issue)
        return result(role, expected, target=who, additional_calls=1)
    except (ValueError, OSError) as error:
        return result("unresolved", str(error))
