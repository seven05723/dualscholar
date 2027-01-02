"""Optional local file delivery. One authorized coordinator, never a worker write command."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

from workflow import incomplete_required_stage, require, strings, text, unstructured_history_gaps


def digest(path):
    hasher = hashlib.sha256()
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def current(path, base):
    require(path.is_absolute() and path == path.resolve() and path.is_relative_to(base)
            and path.parent.is_dir() and not path.is_symlink(),
            "正式文件须位于当前工作区真实目录中，不接受路径跳转或软链接。")
    if not path.exists():
        return None
    require(path.is_file() and path.stat().st_nlink == 1, "只支持普通单一文件，不覆盖目录或硬链接。")
    return digest(path)


def conflicts_protected(target: Path, protected) -> bool:
    for item in protected:
        prot = Path(item).expanduser()
        if target == prot or target == prot.resolve():
            return True
        if target.exists() and prot.exists() and target.samefile(prot):
            return True
    return False


def reserve(brief, work, base, protected_files=()):
    targets = brief.get("targets", [])
    require(strings(targets) and len(targets) == len(set(targets)), "正式文件清单应为不重复的绝对路径。")
    forbidden = (*brief.get("files", []), *protected_files)
    allowed = {}
    for name in targets:
        p = Path(name)
        require(str(p) == name and not p.is_relative_to(work) and not conflicts_protected(p, forbidden),
                "正式文件不能覆盖原始材料或任务临时区。")
        allowed[name] = {"before": current(p, base)}
    return allowed


def deliver(root, state, target, source, confirm, replace=False):
    """Preview before a byte-for-byte local copy. Never run commands supplied by the worker."""
    require(not state.get("unverified_legacy_history"),
            "旧版跨阶段状态缺少初始授权上限记录，不可继续写入正式目录。")
    require(not state.get("final") and not state.get("interim") and not state["plan"]["blocked"]
            and all(j["status"] == "succeeded" for j in state["jobs"]), "任务尚未齐备，不能写入正式目录。")
    require(not incomplete_required_stage(state), "先前有必选阶段未完成。保留阶段成果，不写入正式目录。")
    require(not unstructured_history_gaps(state), "前序阶段存在未结构化的未决分歧，保留阶段成果，不写入正式目录。")
    item = state.get("delivery", {}).get(target)
    require(item is not None and "written" not in item, "文件未在本任务声明，或已经正式写入。")
    base = Path(state["cwd"])
    p, src = Path(target), Path(source)
    protected = (*state["brief"].get("files", []), *state.get("sources", []),
                 *state.get("ceiling", {}).get("files", []))
    require(not conflicts_protected(p, protected), "正式文件不能覆盖原始材料。")
    require(src.is_absolute() and src.is_file() and src == src.resolve() and src != p
            and (not p.exists() or not p.samefile(src))
            and src.is_relative_to(base) and src.stat().st_nlink == 1, "须使用工作区内已验收的独立成品。")
    require(current(p, base) == item["before"], "正式文件已有其他修改。停止合入，保留原样。")
    wanted = digest(src)
    approved = state.get("approved", {})
    reviewed = approved.get("reviewed_sha256") or next(
        (stage["reviewed_sha256"] for stage in reversed(state.get("history", []))
         if stage.get("reviewed_sha256")), None)
    if reviewed and wanted != reviewed:
        key = "candidate:" + wanted
        require(key in approved.get("verification", {}),
                f"成品与送审版本不同，需核对改动并在 verification 中登记 {key}。")
    # A content digest alone cannot bind an acceptance decision to a run and target.
    binding = [str(root), state["spent"], len(state.get("history", [])), str(src), wanted,
               target, item["before"], state.get("approved")]
    token = hashlib.sha256(json.dumps(binding, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if confirm is None:
        return {"target": target, "sha256": wanted, "confirm": token, "existing": item["before"] is not None,
                "authorizes": "仅协调者核准版本可写，写后须在最终目录复验"}
    require(confirm == token, "交付确认码与当前文件、路径或验收依据不符，请重新预览。")
    idx = list(state["delivery"]).index(target)
    if item["before"] is not None:
        require(replace, "已有文件需明确授权并指定 --replace。")
        backup = root / f"before-{idx}"
        if not backup.exists():
            with p.open("rb") as f, backup.open("xb") as out:
                shutil.copyfileobj(f, out)
        require(not backup.is_symlink() and digest(backup) == item["before"], "备份与原文件不一致。")
        item["backup"] = str(backup)
    with tempfile.NamedTemporaryFile(dir=p.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            with src.open("rb") as inp:
                shutil.copyfileobj(inp, f)
            f.flush()
            os.fsync(f.fileno())
            require(digest(temp) == wanted and current(p, base) == item["before"],
                    "落盘前文件有变化，停止交付。")
            if item["before"] is None:
                os.link(temp, p)
            else:
                temp.chmod(stat.S_IMODE(p.stat().st_mode) & 0o777)
                os.replace(temp, p)
        finally:
            temp.unlink(missing_ok=True)
    require(current(p, base) == wanted, "最终文件与核准版本不符。")
    item["written"] = wanted
    return {"target": target, **item, "next": "在最终路径重新打开或复测。finish 时逐文件登记 delivery_checks。"}


def verify(state, report):
    reserved = state.get("delivery", {})
    results = report.get("delivery_checks", {})
    require(isinstance(results, dict) and set(results) == set(reserved),
            "正式文件需要逐项提供最终路径上的检查结果。")
    for name, item in reserved.items():
        entry = results[name]
        require(isinstance(entry, dict) and entry.get("method") in ("open", "test", "render")
                and isinstance(entry.get("passed"), bool) and text(entry.get("evidence")),
                "请提供最终位置实际打开、测试或渲染的依据及通过状态 passed。")
        if entry["passed"]:
            require(text(item.get("written")) and current(Path(name), Path(state["cwd"])) == item["written"],
                    "缺少已核准的最终文件或写入后有改动，不能标为通过。")
    return results
