"""A draft belongs to a run and stage. Its reviewed bytes remain separate from edits."""
import hashlib
from pathlib import Path
import secrets

from delivery import digest
from workflow import require, text


def start(root, state):
    state["draft"] = {"path": str(root / ("draft-" + secrets.token_hex(8) + ".md"))}
    Path(state["draft"]["path"]).touch(mode=0o600, exist_ok=False)


def read(path):
    require(not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1,
            "本轮草稿须为独立普通文件。")
    content = path.read_bytes()
    require(text(content.decode("utf-8")), "请先在本轮 draft_path 写入非空 UTF-8 草稿。")
    return content, hashlib.sha256(content).hexdigest()


def bind(root, state):
    draft = state.get("draft", {})
    require(state["plan"].get("awaiting_draft") and not state["jobs"] and "sha256" not in draft
            and not state.get("final") and not state.get("interim"), "本阶段没有待绑定的新稿。")
    path = Path(draft["path"])
    require(path.parent == root, "只能绑定本轮草稿。")
    content, draft["sha256"] = read(path)
    state["brief"]["packet"] = content.decode("utf-8")
    state["plan"]["awaiting_draft"] = False
    verify(state)


def verify(state):
    if state["plan"]["need"] != "draft-review":
        return
    require(len(state["sources"]) == len(state.get("file_hashes", [])), "材料清单与摘要不符。")
    for name, expected in zip(state["sources"], state["file_hashes"]):
        p = Path(name)
        require(not p.is_symlink() and p.is_file() and digest(p) == expected,
                "改写或核对依据已变化，请重新核实材料。")
    draft = state.get("draft", {})
    for job in state["jobs"]:
        folder = Path(state["root"]) / job["id"]
        spec = folder / "spec.md"
        require(not folder.is_symlink() and not spec.is_symlink() and digest(spec) == job["spec_hash"]
                and [digest(Path(c)) for c in job["copies"] if not Path(c).is_symlink()] == job["copy_hashes"],
                "送审简报或材料副本已变化，不能沿用复核结论。")
    if not draft.get("sha256"):
        require(not any(j["status"] == "succeeded" for j in state["jobs"]), "缺少本轮草稿绑定。")
        return
    path = Path(draft["path"])
    require(not path.parent.is_symlink() and path.resolve().is_relative_to(Path(state["root"]))
            and read(path)[1] == draft["sha256"], "草稿与本轮绑定版本不一致，不能沿用复核结论。")
    for job in state["jobs"]:
        if job["status"] == "succeeded":
            report = Path(job["report"])
            require(not report.is_symlink() and report.is_file() and digest(report) == job["report_digest"],
                    "已登记回报与留存版本不符，不能采信。")


def review(state, report, failed):
    require(not state["plan"].get("awaiting_draft"), "尚未提交本轮草稿。")
    if failed:
        require(report["author"] == "undecided" and report.get("open"), "复核未完成，须保留未决项。")
        return None
    verify(state)
    version = state.get("draft", {}).get("sha256")
    require(version and report.get("reviewed_sha256") == version, "请核对实际审阅版本并填写 reviewed_sha256。")
    require(report.get("decisions") and report.get("verification") and text(report.get("host_work")),
            "起草后复核须列明主会话工作、核验项和处理依据。")
    return version
