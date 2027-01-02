"""V1.4 explicit deliverables, dependencies and scoped worker briefs."""
import re
from workflow import AGENTS, guard_public, require, strings, text

FIELDS = {"objectives", "difficulty", "depth", "validation", "rationale", "actions", "strengths", "titles", "objective", "artifact_ref", "role_needs", "parts", "interface", "upstream", "purpose"}
LABELS = {"draft-review":"起草后复核", "review":"独立复核", "handoff":"分工接力", "dispute":"交叉质询",
          "independent-check":"独立验算", "alternatives":"独立提案", "split":"互补并行", "none":"单方"}


def objectives(s):
    extra = s.get("objectives", [])
    allowed = {"create","transform","review","compare","verify","dispute"}
    require(strings(extra) and len(set(extra)) == len(extra) and set(extra) <= allowed,
            "objectives 需为不重复的交付目标列表。")
    obj = s.get("objective")
    require(obj is None or isinstance(obj, str) and obj in allowed, "未知交付目标 objective。")
    return list(dict.fromkeys(([obj] if obj else []) + extra))


# Independent workers receive the neutral problem, not the paper under review.
INDEPENDENT_GOALS = {"dispute": "dispute", "independent-check": "verify", "alternatives": "compare"}


def blind_review(need, signals):
    return need in INDEPENDENT_GOALS and "review" in objectives(signals)


def local_draft_index(brief):
    """Zero-based local-only file, if this stage requires independent judgment."""
    s = brief.get("signals", {})
    ref = s.get("artifact_ref")
    if blind_review(brief.get("need"), s) and isinstance(ref, str) and re.fullmatch(r"file:[1-9][0-9]*", ref):
        return int(ref[5:]) - 1
    return None


def select(b, mode):
    s = b.get("signals", {})
    goals = objectives(s)
    obj, risk = (goals[0] if goals else None), s.get("risk")
    hint = b.get("need")
    creation = {"create", "transform"}.intersection(goals)
    require(len(creation) < 2, "新写和改写需分阶段指定交付物。")
    single = bool(creation) and not any(
        k in s for k in ("upstream", "purpose", "interface", "parts")) and not s.get("handoff")
    if mode == "relay" and single and hint is None:
        need, reason = "draft-review", "单一成稿，先写后审"
    elif mode != "auto":
        from workflow import DEFAULT_NEED
        need = hint or DEFAULT_NEED[mode]
        reason = "明确指定模式"
    elif "dispute" in goals or risk == "premise_disputed":
        need, reason = "dispute", "判断前提或因果争议"
    elif "verify" in goals or risk == "method_sensitive":
        need, reason = "independent-check", "同一结果需两条求解路径"
    elif "review" in goals and not creation and "compare" not in goals:
        need, reason = "review", "按已有版本查错"
    elif "compare" in goals or (not obj and s.get("kind") == "open_design"):
        need, reason = "alternatives", "比较可独立采用的完整方案"
    elif "parts" in s:
        need, reason = "split", "接口已定，两份成果可独立开工"
    elif single:
        need, reason = "draft-review", "无需前置交接，先起草再核对本轮版本"
    elif not obj and hint in ("alternatives", "independent-check", "dispute"):
        need, reason = hint, "按协作目的分工"
    else:
        need, reason = "handoff", "下游需要已核实的上游输入"
    require(mode != "auto" or not hint or hint == need, "指定 need 与任务目标或依赖冲突，无法改作复核。")
    if need in ("handoff", "split"):
        require("artifact_ref" not in s, "此阶段不接收待审原稿，请在复核阶段绑定。")
    if need in INDEPENDENT_GOALS and "artifact_ref" in s:
        require("review" in goals, "绑定待审版本时须保留 review 目标。")
    if blind_review(need, s):
        if "packet" in b or "artifact_ref" in s:
            require(not str(s.get("artifact_ref", "")).startswith("stage:"),
                    "独立判断不得沿用未重新核实的阶段稿，请单独绑定复核。")
            review_source(b, b.get("host","gpt"), b.get("host","gpt"), False)
        withheld = local_draft_index(dict(b, need=need))
        require(b.get("sources") or len(b.get("files", [])) > int(withheld is not None),
                "独立判断需提供原稿以外的中性 sources 或 files，待审稿留在主窗口。")
    if need == "draft-review":
        require(single and "artifact_ref" not in s and "packet" not in b,
                "起草后复核只接受本轮新稿；旧稿检查请绑定原稿。")
        require("transform" not in goals or b.get("sources") or b.get("files"),
                "改写需要已授权的原文 sources 或 files。")
    if need == "review":
        require(not creation and (not goals or "review" in goals), "创作或改写不可作为复核。")
        if mode == "auto":
            require("review" in goals, "复核须明确检查目标。")
    if need == "split":
        validate_parts(b)
    else:
        require("parts" not in s and "interface" not in s, "先确定首阶段目标，仅互补并行可携带分路材料。")
    if need == "handoff" and (mode == "auto" or "upstream" in s or "purpose" in s):
        if b.get("share", "local") != "local":
            require(text(s.get("upstream")) and text(s.get("purpose")),
                    "请明确上游输入 upstream 和下游用途 purpose，不能默认复核。")
            guard_public([s["upstream"], s["purpose"]])
            reason = f'先取得{s["upstream"]}，用于{s["purpose"]}'
    return need, reason


def review_source(b, lead, host, preview):
    s = b.get("signals", {})
    ref = s.get("artifact_ref")
    manual = b.get("mode") == "relay"
    if lead != host:
        require(manual and not ref and not objectives(s),
                "检查现有稿件需由主会话提供版本，对侧审查。")
        return False  # explicit remote author, coordinator checks their new draft
    if manual and ref is None:
        require(text(b.get("packet")) or b.get("share","local") == "local",
                "先提供实际待审稿 packet。")
        return True
    require(text(ref), "缺待审版本 artifact_ref，请先取得原件。")
    if re.fullmatch(r"file:[1-9][0-9]*", ref):
        require(int(ref[5:]) <= len(b.get("files", [])), "待审版本未获文件授权。")
        return False
    require(ref == "user:packet" or re.fullmatch(r"stage:[1-9][0-9]*-(gpt|gemini)", ref),
            "仅允许用户原文、授权文件或已登记阶段成果。")
    require(text(b.get("packet")), "缺少待审正文 packet。")
    return True


def validate_parts(b):
    s = b.get("signals", {})
    parts = s.get("parts")
    require(text(s.get("interface")), "接口未定，请先接力确定接口。")
    require(isinstance(parts, dict) and set(parts) == set(AGENTS), "互补并行须为两路分别声明子成果。")
    require(not b.get("sources"), "互补材料须按路声明 sources。")
    outputs, indices = set(), set()
    for who, part in parts.items():
        require(isinstance(part, dict) and set(part) <= {"output","criteria","files","sources","depends_on"},
                f"{who} 子任务含未知字段。")
        output = part.get("output")
        require(text(output) and strings(part.get("criteria")) and part["criteria"], f"{who} 缺产物或验收条件。")
        key = "".join(output.casefold().split())
        require(key not in outputs and not re.match(r"(仅?复核|仅?审查|review\b|检查另一方)", key),
                "子成果须各自独立，不能重复或仅复核另一方。")
        outputs.add(key)
        require(part.get("depends_on", []) == [], "存在依赖，先接力取得上游输入，禁止相互等待。")
        files = part.get("files", [])
        require(isinstance(files, list) and all(type(i) is int and 1 <= i <= len(b.get("files", []))
                for i in files) and len(set(files)) == len(files), f"{who} 文件序号越权或重复。")
        require(not indices.intersection(files), "分路副本禁止广播，共用约定请写入 interface。")
        indices.update(files)
        require(strings(part.get("sources", [])), "每路 sources 须为文字列表。")
        guard_public(s["interface"])
        guard_public(part, data_fields=("sources",))
    require(len(indices) == len(b.get("files", [])), "文件均须明确归属，勿传未分配材料。")


def scoped(b, who, role):
    s = b.get("signals", {})
    if b.get("need") == "split":
        part = s["parts"][who]
        if role != "part":
            return dict(b, sources=part.get("sources", []), terms=b.get("terms", []) + [s["interface"]])
        return dict(b, goal=b["goal"] + "\n本路仅交付 " + part["output"],
                    criteria=b["criteria"] + part["criteria"], sources=part.get("sources", []),
                    terms=b.get("terms", []) + [s["interface"]])
    if b.get("need") == "handoff" and s.get("upstream"):
        return dict(b, terms=b.get("terms", []) + [f'上游输入 {s["upstream"]}，下游用途 {s["purpose"]}'])
    return b


def short(value, length=28):
    value = " ".join(value.split()).strip("。！？ ")
    return value if len(value) <= length else value[:length-1] + "…"


def display_field(value, key, limit):
    require(text(value) and not re.search(r"[\x01-\x08\x0b\x0c\x0e-\x1f\x7f]", value),
            f"{key} 需为有效的展示文字。")
    guard_public(value)
    value = " ".join(value.split()).strip("。！？!? ")
    require(value, f"{key} 缺少有效内容。")
    if key == "titles":
        # Validate before shortening. Allow protocol terms and decorator names,
        # never paths, mail addresses or a bare @handle.
        safe = re.sub(r"(?<![\w./])(?:HTTP/\d+(?:\.\d+)?|I/O)(?![\w./])", "", value, flags=re.I)
        safe = re.sub(r"(?<!\S)@[A-Za-z_]\w*(?=\s*装饰器)", "", safe)
        require(not re.search(r"[/\\]|https?:|@", safe, re.I), "标题不得含路径、网址或账号。")
    return short(re.sub("[。！？]+", "，", value), limit)


def validate_display(s):
    from progress import ROLES
    generic = set(ROLES.values()) | {"主创交稿", "核验成品", "整理材料", "完成任务", "提供输入并核验成品"}
    result = dict(s)
    if "rationale" in s:
        result["rationale"] = display_field(s["rationale"], "rationale", 36)
    for key, limit in (("actions", 64), ("strengths", 22), ("titles", 22)):
        if key not in s:
            continue
        pair = s[key]
        require(isinstance(pair, dict) and set(pair) == set(AGENTS), f"{key} 须分别写明 GPT 与 Gemini 的分工。")
        result[key] = {who: display_field(v, key, limit) for who, v in pair.items()}
        require(all(v.removeprefix("负责").strip() not in generic for v in result[key].values()),
                f"{key} 需提供具体的任务短语。")
    if "strengths" in s or "titles" in s:
        require({"actions", "strengths", "titles"} <= s.keys(), "请同时列出各自的具体动作、优势与公开短标题。")
    return result


def title_task(b, who, role):
    """Titles may reach the worker. Never reuse private actions, notes or evidence."""
    from progress import ROLES
    s = b.get("signals", {})
    title = validate_display(s).get("titles", {}).get(who)
    if role in ("focus", "revise", "merge"):
        return ROLES[role] + (" · " + short(title, 14) if title else "")
    return short(title, 22) if title else ROLES[role]


def default_actions(b, p):
    """Compatibility for older briefs. Don't infer expertise or quote attachments."""
    s = b.get("signals", {})
    need, host, peer = p["need"], p["host"], p["partner"]
    goal = "「" + short(b["goal"]) + "」"
    if need == "split":
        result = {who:"交付" + short(part["output"]) for who, part in s["parts"].items()}
        result[p["lead"]] += "并合并两路成果"
        return result
    if need == "handoff":
        return {p["lead"]: "据此完成" + short(s.get("purpose", goal)),
                "gemini" if p["lead"] == "gpt" else "gpt": "整理" + short(s.get("upstream", goal + "所需资料"))}
    if need == "draft-review":
        return {p["lead"]: "起草" + goal + "并处理意见",
                (peer if p["lead"] == host else host): "对照材料复核本轮草稿"}
    if need == "review":
        if p["lead"] != host:
            return {peer:"撰写" + goal + "初稿", host:"对照验收条件核查初稿"}
        return {host:"提供" + goal + "原件并处理意见", peer:"核对" + short(b["criteria"][0]) + "并标明位置"}
    verbs = {"position":"独立判断", "test":"用边界或数值方法复算", "deduce":"从定义推导", "alternative":"独立提出方案"}
    return {who:verbs[role] + goal for who,role in p["jobs"].items()}


def opening(b, p):
    from progress import NAMES
    s = b.get("signals", {})
    s = validate_display(s)
    if p["blocked"]:
        return "共享受限，预计派发 0 次。"
    if not p["jobs"]:
        return f'单方处理，{short(b.get("solo_basis", p["routing_basis"]), 64)}，预计派发 0 次。'
    actions = s.get("actions") or default_actions(b, p)
    strengths = s.get("strengths", {})
    label = LABELS[p["need"]]
    if p["jobs"].get(p["partner"]) == "author" and p["need"] == "review":
        label = "主创交稿与本地复核"
    mode = ("Auto → " if b.get("mode", "auto") == "auto" else "") + p["route"].title()
    order = list(AGENTS)
    if p["route"] == "relay":
        first = p["lead"] if p["need"] in ("review","draft-review") else next(w for w in AGENTS if w != p["lead"])
        order.sort(key=lambda who:who != first)
    clauses = []
    for who in order:
        skill = f"侧重{strengths[who]}，" if strengths else ""
        clauses.append(NAMES[who] + " " + skill + actions[who].strip())
    return f'【{mode} · {label}】' + (s["rationale"] + "，" if s.get("rationale") else "") + "，".join(clauses) + f'（预计派发 {p["estimated_calls"]} 次）。'
