"""V1.1 integration tests. The only CLI available here is tests/orca_fixture.py."""
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import unittest

import test_cli as harness


def tools(*need):
    return {"need": list(need), "available": list(need), "allow": list(need),
            "scope": "仅核对两组公开数据", "basis": "模拟环境能力核查",
            "isolation": "独立临时目录，禁外部写入"}


class BothHosts(unittest.TestCase):
    setUp = harness.OfflineCLI.setUp
    call = harness.OfflineCLI.call
    prepare = harness.OfflineCLI.prepare
    dispatch = harness.OfflineCLI.dispatch
    record = harness.OfflineCLI.record
    finish = harness.OfflineCLI.finish

    def invalid(self, **kwargs):
        return self.call("prepare", "--brief", "-", body={**self.base, **kwargs}, code=2)

    def native(self, host="antigravity"):
        self.env.update(ORCA_AGENT_SESSION_ID="orca_session_id:primary", DS_HOST=host)

    def test_native_hosts_are_not_worktree_defaults(self):
        for agent, host, other in [("antigravity", "gemini", "gpt"), ("codex", "gpt", "gemini")]:
            self.native(agent)
            view = self.call("probe")
            self.assertEqual((view["host"], view["partner"], view["verified_session"]), (host, other, True))
            self.assertEqual(self.prepare(signals={"objective":"review","artifact_ref":"user:packet"}, packet="待审稿")["lead"], host)
            self.invalid(host=other)
        self.native("unsupported")
        self.call("probe", code=2)
        self.env.pop("ORCA_AGENT_SESSION_ID")
        self.env["ORCA_STRUCTURED_SESSION"] = "1"
        self.call("probe", code=2)
        self.assertFalse((self.cwd / "catalog-log").exists())

    def test_owner_and_missing_gpt_preflight(self):
        self.native()
        self.prepare(mode="parallel")
        self.env["ORCA_AGENT_SESSION_ID"] = "different-session"
        self.dispatch(code=2)
        self.native("codex")
        self.dispatch(code=2)
        self.native()
        self.env["DS_CASE"] = "no-gpt"
        self.dispatch(code=2)
        self.assertEqual(list(self.markers.iterdir()), [])

    def test_both_relay_directions_and_packet_boundaries(self):
        for host, other in [("gemini", "gpt"), ("gpt", "gemini")]:
            for need, lead, role, packet in [
                    ("review", host, "review", True), ("review", other, "author", False),
                    ("handoff", host, "evidence", False), ("handoff", other, "author", True)]:
                kw = dict(host=host, mode="relay", need=need, lead=lead, value="不公开的选择依据")
                self.invalid(**kw, **({} if packet else {"packet": "不允许"}))
                self.prepare(**kw, **({"packet": "待审材料"} if packet else {}))
                j, = self.call("status", self.run_dir, "--preview")["jobs"]
                self.assertEqual((j["who"], j["role"]), (other, role))
                self.assertEqual("待审材料" in j["spec"], packet)
                self.assertNotIn("不公开的选择依据", j["spec"])

    def test_native_reverse_close_requires_actual_pair(self):
        self.native()
        self.prepare(mode="relay", lead="gemini", packet="待核算例",
                     models={"gpt": "gpt-fixture"}, efforts={"gpt": "High"})
        result = self.dispatch()
        self.assertIn("Gemini → ", result["notice"])
        args = json.loads((self.markers / "1-gpt").read_text())
        self.assertEqual(args[args.index("--agent") + 1], "codex")
        self.call("record", self.run_dir, "1-gpt", "--dispatch-id", "sim-1-gpt",
                  "--report", "-", body="缺任务编号", code=2)
        self.record("1-gpt", extra=["--task-id", "other"], code=2)
        flags = ["--task-id", "task-1-gpt", "--native"]
        for case in ("not-done", "wrong-owner"):
            self.env["DS_CASE"] = case
            self.record("1-gpt", extra=flags, code=2)
        del self.env["DS_CASE"]
        view = self.record("1-gpt", extra=flags)
        self.assertIn("→ Gemini 核验", view["notice"])
        result = self.finish("gemini", decisions=["已核算分母"])["receipt"]
        self.assertEqual(result["host"], "gemini")
        self.assertEqual(result["outcome"], "complete")
        self.assertEqual(result["models"]["1-gpt"]["effort"], "high")

    def test_native_payload_refuses_different_id_family_or_settings(self):
        self.native()
        self.env["DS_IDENTITIES"] = "missing"
        self.prepare(mode="relay", lead="gpt", need="review")
        self.dispatch()
        payload = {"taskId": "task-1-gpt", "dispatchId": "sim-1-gpt", "outcome": "succeeded"}
        def ingest(p, code=2):
            f = self.cwd / "receipt.json"
            f.write_text(json.dumps(p))
            self.call("record", self.run_dir, "1-gpt", "--payload", f, "--report", "-",
                      body="真实回报的离线样例", code=code)
        runtime = {"model": "gpt-fixture", "effort": "high", "source": "admitted"}
        def with_runtime(**overrides):
            return dict(payload, workerSettings={"runtime": dict(runtime, **overrides)})
        for key in payload:
            ingest(dict(with_runtime(), **{key: "incorrect"}))
        ingest(with_runtime(source="requested"))
        ingest(with_runtime(model="gemini-fixture"))
        ingest(with_runtime(), 0)
        self.assertEqual(self.finish(decisions=["验算通过"])["receipt"]["outcome"], "complete")

    def test_gpt_catalog_choice_and_isolated_preferences(self):
        self.native()
        options = self.call("models")["models"]
        self.assertEqual([o["id"] for o in options], ["gpt-fixture", "gpt-other"])
        self.call("models", "--match", "gpt-fixture", "--effort", "xhigh", code=2)
        self.call("defaults", "set", "--model", "GPT Sample", "--effort", "HIGH")
        self.call("defaults", "set", "--for", "gemini", "--model", "gemini-fixture", "--effort", "low")
        jobs = {j["who"]: j for j in self.prepare(mode="parallel")["jobs"]}
        self.assertEqual(jobs["gemini"]["selection_source"], "window")
        self.assertEqual(jobs["gpt"]["requested_effort"], "high")
        override, = self.prepare(mode="relay", packet="检查", models={"gpt": "gpt-other"})["jobs"]
        self.assertNotIn("requested_effort", override)
        self.call("defaults", "clear")
        self.assertEqual(self.call("defaults", "show")["defaults"], {})
        self.assertEqual(self.call("defaults", "show", "--for", "gemini")["defaults"]["effort"], "low")

    def test_wrong_gpt_family_never_counts(self):
        self.env["DS_CASE"] = "bad-gpt-family"
        self.prepare(host="gemini", mode="relay", packet="样例")
        job, = self.dispatch(code=3)["jobs"]
        self.assertEqual(job["status"], "unknown")
        self.record("1-gpt", extra=["--recovery", "检查过"], code=2)
        self.record("1-gpt", extra=["--failed", "--recovery", "家族不符"])
        self.assertEqual(self.finish("gemini")["receipt"]["outcome"], "partial")

    def test_auto_and_blind_modes(self):
        self.assertEqual(self.prepare(host="gemini", solo_reason="user_solo", solo_basis="仅单方")["jobs"], [])
        self.invalid(host="gemini", focus="precision", need="none")
        single = self.prepare(host="gemini", focus="precision", signals={"upstream":"原文约束","purpose":"据实成文"}, packet="核准的接口", value="独立实现")
        self.assertEqual((single["lead"], single["jobs"][0]["role"]), ("gpt", "author"))
        self.invalid(need="alternatives", value="两条思路")
        self.invalid(mode="challenge", packet="不可透露答案")
        self.invalid(mode="parallel", deducer="gpt")
        for who in ("gemini", "gpt"):
            for other in ("gemini", "gpt"):
                jobs = self.prepare(host=who, need="independent-check", deducer=other,
                                    checks=["独立公式"], value="不同方法验算")["jobs"]
                self.assertEqual([j["who"] for j in jobs if j["role"] == "deduce"], [other])
                self.assertEqual(sum(j["role"] == "test" for j in jobs), 1)
            self.prepare(host=who, mode="challenge")
            jobs = self.call("status", self.run_dir, "--preview")["jobs"]
            self.assertEqual([j["role"] for j in jobs], ["position", "position"])
            self.assertEqual(jobs[0]["spec"], jobs[1]["spec"])

    def test_scoped_gemini_metadata(self):
        self.native("codex")
        self.env.update(DS_IDENTITIES="missing", DS_CASE="only-session", ORCA_USER_DATA_PATH=str(self.cwd))
        self.prepare(mode="relay", packet="算例")
        self.dispatch()
        db = sqlite3.connect(self.cwd / "agent-session-domain.db")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE agent_session_records(session_id TEXT PRIMARY KEY,record_json TEXT)")
        handle = {"agent": "antigravity", "resumeCursor": json.dumps({"model": "gemini-fixture-high"})}
        row = {"sessionId": "worker-1", "provider": "antigravity", "createdAt": int(time.time()*1000),
               "providerHandleChain": [{"origin": "created", "handle": handle}]}
        flags = ["--native", "--task-id", "task-1-gemini"]
        for obj in (dict(row, sessionId="other"), dict(row, createdAt=1),
                    dict(row, providerHandleChain=row["providerHandleChain"] * 2), row):
            db.execute("INSERT OR REPLACE INTO agent_session_records VALUES(?,?)", ("worker-1", json.dumps(obj)))
            db.commit()
            result = self.record("1-gemini", extra=flags, code=0 if obj == row else 2)
        self.assertEqual(result["jobs"][0]["effort"], "high")

    def stage(self, author="gpt", **opts):
        return self.call("finish", self.run_dir, "--result", "-", "--stage", body={
            "author": author, "impact": "核对了来源", "decisions": ["已复算"], **opts})

    def advance(self, stage, retry=False, code=0, **kw):
        cmd = ["advance", self.run_dir, "--brief", "-", "--reason", "下游需求不同"]
        if retry:
            cmd.append("--reassign")
        return self.call(*cmd, body=dict(self.base, stage=stage, **kw), code=code)

    def test_planned_stages_isolate_materials_keep_budget_and_ids(self):
        self.prepare(host="gemini", mode="relay", stage="提取", need="handoff", budget={"jobs": 2})
        self.dispatch()
        self.record("1-gpt", "上阶段绝密内容不得继承")
        self.assertIsNone(self.stage("gemini")["notice"])
        self.advance("提取", mode="relay", lead="gpt", code=2)
        self.advance("核算", mode="relay", lead="gpt", host="gpt", code=2)
        self.advance("核算", mode="relay", lead="gpt", budget={"jobs": 3}, code=2)
        next_step = self.advance("核算", mode="relay", lead="gpt")
        self.assertEqual(next_step["prior_stages"], 1)
        j, = self.call("status", self.run_dir, "--preview")["jobs"]
        self.assertNotIn("上阶段绝密", j["spec"])
        self.assertEqual((j["id"], j["role"]), ("2-gpt", "author"))
        self.dispatch(next_step)
        self.record("2-gpt")
        self.call("follow", self.run_dir, "focus", "--note", "-", body="复查分母", code=2)
        result = self.finish(decisions=["检查过"])["receipt"]
        self.assertEqual((result["outcome"], result["calls"]), ("complete", 2))
        self.assertEqual(result["stages"][0]["ids"], ["sim-1-gpt"])

    def test_no_reassign_loop_or_escalation(self):
        self.prepare(mode="relay", packet="算例", stage="写作")
        self.dispatch()
        self.record("1-gemini", extra=["--failed"])
        self.stage()
        self.advance("重试", mode="relay", lead="gemini", code=2)
        self.advance("重试", True, mode="auto", code=2)
        self.advance("重试", True, mode="relay", packet="算例", code=2)
        self.advance("重试", True, mode="relay", lead="gemini",
                     resources={"gemini": tools("compute")}, code=2)
        p = self.advance("重试", True, mode="relay", lead="gemini")
        self.dispatch(p)
        self.record("2-gemini")
        self.stage("gemini")
        self.advance("再试", True, mode="relay", packet="算例", code=2)
        result = self.call("seal", self.run_dir)["receipt"]
        self.assertEqual(result["outcome"], "partial")
        self.assertEqual(result["calls"], 2)
        self.call("seal", self.run_dir, code=2)

    def test_unlaunched_cancel_and_identity_lock(self):
        self.prepare(host="gemini", mode="relay", lead="gpt", locked_lead=True,
                     models={"gpt": "gpt-fixture"}, efforts={"gpt": "high"})
        self.env["DS_CASE"] = "unavailable"
        self.dispatch(code=2)
        view = self.call("cancel", self.run_dir, "--reason", "未安装所需型号")
        self.assertEqual(view["used"], 0)
        self.assertFalse(view["jobs"][0]["sent"])
        self.finish("gemini", code=2)
        self.stage("undecided", open=["主创型号不可用"])
        self.advance("补救", True, mode="parallel", lead="gemini", code=2)
        self.advance("补救", True, mode="parallel", lead="gpt", locked_lead=True, code=2)
        self.assertFalse(list(self.markers.iterdir()))
        self.assertEqual(self.call("seal", self.run_dir)["receipt"]["outcome"], "partial")

    def test_no_cancel_or_advance_during_unknown(self):
        self.env["DS_CASE"] = "unknown"
        self.prepare(mode="relay", packet="原文")
        self.dispatch(code=3)
        self.call("cancel", self.run_dir, "--reason", "网络慢", code=2)
        self.advance("下一轮", True, mode="parallel", code=2)
        self.dispatch(code=2)
        self.finish(code=2)

    def test_expiry_and_invalid_budgets(self):
        self.invalid(mode="parallel", budget={"jobs": 1})
        self.invalid(budget={"minutes": True})
        self.invalid(budget={"hours": 2})
        self.prepare(mode="relay", packet="原文", budget={"minutes": 1})
        f = Path(self.run_dir) / "state.json"
        state = json.loads(f.read_text())
        f.write_text(json.dumps(dict(state, started=time.time() - 65)))
        self.dispatch(code=2)
        self.call("cancel", self.run_dir, "--reason", "超过时限")
        self.assertEqual(self.finish()["receipt"]["outcome"], "partial")
        self.assertFalse(list(self.markers.iterdir()))

    def test_follow_filters_revision_and_follows_same_gpt(self):
        self.prepare(host="gemini", mode="relay", lead="gpt")
        self.dispatch()
        self.record("1-gpt")
        for flags in ([], ["--issue", "style"]):
            self.call("follow", self.run_dir, "revise", *flags, "--note", "-", body="个人偏好", code=2)
        next_step = self.call("follow", self.run_dir, "revise", "--issue", "fact",
                              "--note", "-", body="分母有误，见原始数据")
        self.dispatch(next_step)
        args = json.loads((self.markers / "2-gpt").read_text())
        self.assertIn("dispatch:sim-1-gpt", args)
        self.record("2-gpt")
        self.stage()
        next_step = self.advance("核对", mode="relay", lead="gpt")
        self.dispatch(next_step)
        self.record("3-gpt")
        self.call("follow", self.run_dir, "revise", "--issue", "test", "--note", "-",
                  body="不能再要求修改", code=2)

    def test_tools_and_scratch_are_minimal_and_per_worker(self):
        self.invalid(mode="parallel", resources={"gemini": tools("scratch"), "gpt": tools("scratch")})
        self.invalid(mode="relay", packet="稿件", resources={"gemini": tools("scratch")})
        for bad in (tools("skill:dualscholar"), tools("exec"), dict(tools("web"), allow=[]),
                    dict(tools("compute"), available=[]), dict(tools("scratch"), isolation="")):
            self.invalid(mode="parallel", resources={"gemini": bad})
        self.prepare(mode="parallel", resources={"gemini": tools("mcp:arxiv", "skill:pdf", "web"),
                                                  "gpt": tools("compute", "scratch")})
        gs = {j["who"]: j for j in self.call("status", self.run_dir, "--preview")["jobs"]}
        self.assertNotIn("scratch_directory", gs["gemini"]["spec"])
        self.assertNotIn("mcp:arxiv", gs["gpt"]["spec"])
        self.assertNotIn("模拟环境能力核查", gs["gemini"]["spec"])
        self.assertTrue((Path(self.run_dir) / "1-gpt/scratch").is_dir())
        self.dispatch()
        self.record("1-gpt", code=2)
        self.record("1-gpt", 'DS-ACK {"compute":"复算 10/12","scratch":"写出 result.csv"}\n结果 5/6')
        self.record("1-gemini", 'DS-ACK {"mcp:arxiv":"核对摘要 A","skill:pdf":"第 3 页","web":"来源 A"}')
        self.assertEqual(self.finish()["receipt"]["outcome"], "complete")

    def test_attachment_requires_access_and_original_unchanged(self):
        src = self.cwd.resolve() / "私有原名.txt"
        src.write_text("公开材料 第 4 行")
        self.prepare(mode="relay", packet="审查", share="files", files=[str(src)])
        spec = self.call("status", self.run_dir, "--preview")["jobs"][0]["spec"]
        self.assertNotIn(src.name, spec)
        src.write_text("改变了材料")
        self.dispatch(code=2)
        src.write_text("公开材料 第 4 行")
        self.dispatch()
        for ack in ("无", 'DS-ACK {"source-1.txt": "ok"}', 'DS-ACK {"wrong": "第 4 行"}'):
            self.record("1-gemini", ack, code=2)
        self.record("1-gemini", 'DS-ACK {"source-1.txt": "第 4 行公开材料"}\n意见')
        self.assertEqual(src.read_text(), "公开材料 第 4 行")

    def test_copy_changed_after_dispatch_cannot_pass(self):
        src = self.cwd.resolve() / "doc.txt"
        src.write_text("原始资料")
        self.prepare(mode="relay", packet="审查", share="files", files=[str(src)])
        self.dispatch()
        copy = Path(self.run_dir) / "1-gemini" / "source-1.txt"
        copy.chmod(0o600)
        copy.write_text("不匹配")
        self.record("1-gemini", 'DS-ACK {"source-1.txt": "自称已核实"}', code=2)
        self.record("1-gemini", "副本有变", extra=["--failed"])
        self.assertEqual(self.finish()["receipt"]["outcome"], "partial")
        self.assertEqual(src.read_text(), "原始资料")

    def delivery_paths(self, existing=True):
        self.target = self.cwd.resolve() / "成品.txt"
        if existing:
            self.target.write_text("保留既有更改")
        self.output = self.cwd.resolve() / "已验收候选稿.txt"
        self.output.write_text("核准稿")
        return [str(self.target)]

    def deliver(self, *args, code=0, body=None):
        return self.call("deliver", self.run_dir, "--target", self.target, "--input", self.output,
                         *args, code=code, body=body)

    def test_only_host_can_deliver_and_verify_final_directory(self):
        self.native()
        self.prepare(solo_reason="user_solo", solo_basis="单方落盘测试", targets=self.delivery_paths())
        preview = self.deliver()
        self.assertTrue(preview["existing"])
        args = ["--confirm", preview["confirm"]]
        self.deliver(*args, code=2)
        self.env["ORCA_AGENT_SESSION_ID"] = "different-session"
        self.deliver(*args, "--replace", code=2)
        self.native()
        self.output.write_text("变化后的待交付文件")
        self.deliver(*args, "--replace", code=2)
        self.output.write_text("核准稿")
        self.assertEqual(self.target.read_text(), "保留既有更改")
        result = self.deliver(*args, "--replace")
        self.assertEqual(Path(result["backup"]).read_text(), "保留既有更改")
        self.assertEqual(self.target.read_text(), "核准稿")
        self.deliver(*args, "--replace", code=2)
        self.finish("gemini", code=2)
        evidence = {str(self.target): {"method": "open", "passed": True, "evidence": "最终目录打开内容为核准稿"}}
        self.target.write_text("外部修改")
        self.finish("gemini", delivery_checks=evidence, code=2)
        self.target.write_text("核准稿")
        receipt = self.finish("gemini", delivery_checks=evidence)["receipt"]
        self.assertEqual((receipt["author"], receipt["outcome"]), ("gemini", "complete"))

    def test_no_delivery_when_target_changed_after_preview(self):
        self.prepare(solo_reason="user_solo", solo_basis="单方落盘测试", targets=self.delivery_paths())
        digest = self.deliver()["confirm"]
        self.target.write_text("用户后续新增内容")
        self.deliver("--confirm", digest, "--replace", code=2)
        self.assertEqual(self.target.read_text(), "用户后续新增内容")

    def test_delivery_rejects_symlinks_inputs_and_unfinished_work(self):
        targets = self.delivery_paths()
        link = self.cwd.resolve() / "软链接.txt"
        link.symlink_to(self.target)
        self.invalid(targets=[str(link)])
        self.invalid(targets=targets, share="files", files=targets)
        self.invalid(targets=[str(self.cwd.resolve().parent / "外部.txt")])
        self.invalid(targets=[str(self.cwd.resolve() / "work/dualscholar/混用.txt")])
        self.prepare(mode="relay", packet="初稿", targets=targets)
        self.deliver(code=2)
        self.dispatch()
        self.deliver(code=2)
        self.record("1-gemini", extra=["--failed"])
        self.deliver(code=2)
        self.assertEqual(self.finish()["receipt"]["outcome"], "partial")
        self.assertEqual(self.target.read_text(), "保留既有更改")

    def test_new_target_may_not_be_overwritten(self):
        self.prepare(solo_reason="user_solo", solo_basis="单方落盘测试", targets=self.delivery_paths(False))
        digest = self.deliver()["confirm"]
        self.target.write_text("已有的笔记")
        self.deliver("--confirm", digest, "--replace", code=2)
        self.assertEqual(self.target.read_text(), "已有的笔记")

    def test_new_target_delivered_byte_for_byte(self):
        self.prepare(solo_reason="user_solo", solo_basis="单方落盘测试", targets=self.delivery_paths(False))
        self.output.write_bytes(bytes(range(256)))
        digest = self.deliver()["confirm"]
        self.deliver("--confirm", digest)
        self.assertEqual(self.target.read_bytes(), self.output.read_bytes())
        evidence = {str(self.target): {"method": "test", "passed": True, "evidence": "逐字节比对"}}
        self.assertEqual(self.finish(delivery_checks=evidence)["receipt"]["outcome"], "complete")

    def test_terminal_preview_cannot_send_or_write(self):
        self.env.pop("ORCA_AGENT_SESSION_ID")
        self.assertFalse(self.call("probe")["verified_session"])
        self.prepare(host="gpt", mode="relay", packet="算例")
        self.dispatch(code=2)
        self.assertFalse(list(self.markers.iterdir()))
        self.prepare(host="gpt", solo_reason="user_solo", solo_basis="单方落盘测试", targets=self.delivery_paths())
        self.deliver(code=2)

    def test_non_gemini_model_rejected_even_on_antigravity(self):
        self.native()
        self.env["ORCA_USER_DATA_PATH"] = str(self.cwd)
        db = sqlite3.connect(self.cwd / "agent-session-domain.db")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE agent_session_records(session_id TEXT PRIMARY KEY,record_json TEXT)")
        handle = {"agent": "antigravity", "resumeCursor": json.dumps({"model": "different-model"})}
        row = {"sessionId": "primary", "provider": "antigravity",
               "providerHandleChain": [{"origin": "created", "handle": handle}]}
        db.execute("INSERT INTO agent_session_records VALUES(?,?)", ("primary", json.dumps(row)))
        db.commit()
        self.call("probe", code=2)
        self.invalid(mode="parallel")
        self.assertFalse(list(self.markers.iterdir()))

    def test_final_path_failed_test_is_not_complete(self):
        self.prepare(solo_reason="user_solo", solo_basis="单方落盘测试", targets=self.delivery_paths(False))
        self.deliver("--confirm", self.deliver()["confirm"])
        record = {"method": "test", "evidence": "测试未通过"}
        evidence = {str(self.target): record}
        self.finish(delivery_checks=evidence, code=2)
        record["passed"] = False
        outcome = self.finish(delivery_checks=evidence)["receipt"]
        self.assertEqual(outcome["outcome"], "open")
        self.assertIn("未通过", outcome["open"][0])

    def test_interrupted_report_only_accepts_identical_content(self):
        self.prepare(mode="relay", packet="核对")
        self.dispatch()
        dest = Path(self.run_dir) / "1-gemini/report.txt"
        dest.write_text("内容一致")
        self.record("1-gemini", "另一份内容", code=2)
        self.assertEqual(dest.read_text(), "内容一致")
        self.record("1-gemini", "内容一致")
        self.record("1-gemini", "内容一致", code=2)
        self.assertEqual(self.finish(decisions=["已核对"])["receipt"]["outcome"], "complete")

    def test_review_required_failed_stage_cannot_publish_after_reassignment(self):
        self.prepare(mode="relay", packet="原始初稿", stage="必选复核")
        self.dispatch()
        self.record("1-gemini", extra=["--failed"])
        self.stage()
        second = self.advance("替代稿", True, mode="relay", lead="gemini", targets=self.delivery_paths())
        self.dispatch(second)
        self.record("2-gemini")
        self.deliver("--confirm", hashlib.sha256(self.output.read_bytes()).hexdigest(),
                     "--replace", code=2)
        self.deliver(code=2)
        self.assertEqual(self.target.read_text(), "保留既有更改")
        outcome = self.finish("gemini", decisions=["替代稿已核对"])["receipt"]
        self.assertEqual(outcome["outcome"], "partial")
        self.assertIn("未正式交付文件。", outcome["open"])

    def test_review_dispatch_collision_can_reconcile_actual_task_pair(self):
        self.env["DS_CASE"] = "parallel-collision"
        self.prepare(mode="parallel")
        self.dispatch(code=3)
        for who in ("gpt", "gemini"):
            self.call("record", self.run_dir, "1-" + who, "--task-id", "actual-task-" + who,
                      "--dispatch-id", "actual-dispatch-" + who, "--verified-model", who + "-fixture",
                      "--recovery", "核实到与错误回执不同的真实任务和派发编号", "--report", "-", body="回报")
        result = self.finish()
        self.assertEqual(result["receipt"]["outcome"], "complete")
        for job in result["jobs"]:
            self.assertNotIn("runId", job)
            self.assertEqual(job["conflicting_task_id"], "task-" + job["id"])

    def test_review_withdraw_unlaunched_revision_keeps_successful_original(self):
        self.prepare(mode="parallel", targets=self.delivery_paths(False))
        self.dispatch()
        self.record("1-gpt")
        self.record("1-gemini")
        pending = self.call("follow", self.run_dir, "revise", "--to", "gemini", "--issue", "fact",
                            "--note", "-", body="重新核对引用")
        result = self.call("cancel", self.run_dir, "--reason", "已核对出处，无须修改")
        self.assertEqual(result["lead"], "open")
        self.assertEqual(len(result["jobs"]), 2)
        self.assertEqual(result["used"], 2)
        self.assertIsNone(result["notice"])
        self.dispatch(pending, code=2)
        self.deliver(code=2)
        core = dict(author="gpt", impact="核准原稿", partner_work={"1-gemini":"复核引用"})
        preview = self.deliver("--result", "-", body=core)
        self.deliver("--confirm", preview["confirm"], "--result", "-", body=core)
        self.assertEqual(self.target.read_text(), "核准稿")
        checks = {str(self.target): {"method":"open", "passed":True, "evidence":"实际已读回核准稿"}}
        final = self.call("finish", self.run_dir, "--result", "-", body=dict(core, delivery_checks=checks))["receipt"]
        self.assertEqual(final["outcome"], "complete")
        self.assertEqual(final["calls"], 2)
        self.assertEqual(final["withdrawn"][0]["role"], "revise")

    def test_review_withdraw_focus_does_not_consume_follow_or_block_stages(self):
        self.prepare(mode="relay", packet="原稿")
        self.dispatch()
        self.record("1-gemini")
        self.call("follow", self.run_dir, "focus", "--note", "-", body="疑点一")
        self.call("cancel", self.run_dir, "--reason", "已排除")
        focus = self.call("follow", self.run_dir, "focus", "--note", "-", body="疑点二")
        self.dispatch(focus)
        self.record("3-gemini")
        self.call("follow", self.run_dir, "focus", "--note", "-", body="已用完额度", code=2)
        self.stage()
        self.advance("交付", share="local", need="none")
        self.assertEqual(self.finish()["receipt"]["outcome"], "complete")

    def test_v111_locked_lead_persists_across_normal_stages(self):
        self.prepare(mode="relay", lead="gemini", locked_lead=True, stage="起草")
        self.dispatch()
        self.record("1-gemini", "第一阶段 Gemini 主创稿")
        self.stage("gemini", decisions=["首阶段复核通过"])
        self.advance("二阶段省略主创", mode="relay", packet="协调者试图代笔", code=2)
        self.advance("二阶段漏锁", mode="relay", lead="gemini", code=2)
        self.advance("二阶段解锁", mode="relay", lead="gemini", locked_lead=False, code=2)
        self.advance("二阶段换人", mode="relay", lead="gpt", locked_lead=True, packet="换主创", code=2)
        second = self.advance("二阶段续写", mode="relay", lead="gemini", locked_lead=True)
        self.dispatch(second)
        self.record("2-gemini", "第二阶段 Gemini 定稿")
        self.finish("gpt", decisions=["协调者不能接管"], code=2)
        receipt = self.finish("gemini", decisions=["维持锁定主创定稿"])["receipt"]
        self.assertEqual((receipt["author"], receipt["outcome"]), ("gemini", "complete"))

    def test_v111_normal_stage_cannot_escalate_share_files_or_tools(self):
        self.prepare(share="local", solo_reason="local_only", solo_basis="仅限本阶段本地", stage="仅本地整理")
        self.stage("gpt")
        self.advance("试图外发简报", share="brief", mode="relay", packet="私密摘要", code=2)
        self.advance("本地收尾", share="local", solo_reason="local_only", solo_basis="仅限本地")
        self.assertEqual(self.finish()["receipt"]["outcome"], "complete")

        f1 = self.cwd.resolve() / "授权表1.csv"
        f2 = self.cwd.resolve() / "授权表2.csv"
        f3 = self.cwd.resolve() / "未授权表3.csv"
        for p, body in ((f1, "M=0.8,CL=0.5"), (f2, "M=0.85,CL=0.52"), (f3, "内部未公开数据")):
            p.write_text(body)

        self.prepare(share="brief", stage="仅共享简报", mode="relay", packet="初稿")
        self.dispatch()
        self.record("1-gemini")
        self.stage("gpt", decisions=["首阶段通过"])
        self.advance("升格传文件", share="files", files=[str(f1)], mode="relay", packet="初稿", code=2)
        self.advance("升格开联网", share="brief", mode="relay", lead="gemini",
                     resources={"gemini": tools("web")}, code=2)

        (self.markers / "1-gemini").unlink()
        ceiling = {"share": "files", "files": [str(f1), str(f2)], "tools": {"gemini": ["compute"]}}
        self.prepare(share="local", solo_reason="local_only", solo_basis="仅限本阶段本地", stage="本地预筛", ceiling=ceiling)
        self.stage("gpt")
        self.advance("中途改上限", share="brief", ceiling={"share": "files", "files": [str(f3)]}, code=2)
        self.advance("传未授权文件", share="files", files=[str(f3)], mode="relay", lead="gemini", code=2)
        self.advance("用未授权工具", share="brief", mode="relay", lead="gemini",
                     resources={"gemini": tools("web")}, code=2)
        self.advance("覆盖原始输入", share="brief", targets=[str(f1)], code=2)
        step2 = self.advance("按上限最小授权派发", share="files", files=[str(f2)],
                             mode="relay", lead="gemini", resources={"gemini": tools("compute")})
        self.dispatch(step2)
        self.record("1-gemini", 'DS-ACK {"source-1.csv":"M=0.85,CL=0.52","compute":"复算一致"}\n定稿')
        self.assertEqual(self.finish("gemini", decisions=["按授权上限完成"])["receipt"]["outcome"], "complete")

    def test_v111_challenge_and_independent_check_require_verification_evidence(self):
        self.prepare(mode="challenge")
        self.dispatch()
        self.record("1-gpt", "需核查等升力前提")
        self.record("1-gemini", "未控制等升力条件")
        self.finish("gpt", code=2)
        self.finish("gpt", decisions=["采纳等升力前提核查"], code=2)
        self.finish("gpt", verification={"等升力条件": {"method": "calculation", "evidence": "CL=0.52"}}, code=2)
        unresolved = self.finish("gpt", decisions=["算术无误但缺迎角控制记录"], verification={
            "等升力条件": {"method": "unresolved", "evidence": "原表未控制等升力"}})["receipt"]
        self.assertEqual(unresolved["outcome"], "open")

        for f in self.markers.iterdir():
            f.unlink()
        self.prepare(mode="parallel", need="independent-check")
        self.dispatch()
        self.record("1-gpt", "解析积分 12.5")
        self.record("1-gemini", "离散求和 12.5")
        self.finish("gpt", code=2)
        settled = self.finish("gpt", decisions=["两种独立方法在容差内一致"], verification={
            "累计体积": {"method": "calculation", "evidence": "分段积分与梯形法均为 12.5 m^3"}})["receipt"]
        self.assertEqual(settled["outcome"], "complete")

    def test_v111_unresolved_checks_carry_across_stages_and_110_resumes(self):
        self.prepare(solo_reason="user_solo", solo_basis="本阶段单方", stage="初查", checks=["等升力条件"])
        first = self.stage("gpt", verification={
            "等升力条件": {"method": "unresolved", "evidence": "待二阶段脚本补算"}})
        self.assertEqual(first["stage_receipt"]["outcome"], "open")
        second = self.advance("补查", True, mode="relay", packet="候选算例")
        self.dispatch(second)
        self.record("1-gemini", "复核意见")
        still_open = self.finish("gpt", decisions=["仅核对排版，未补算等升力"])["receipt"]
        self.assertEqual(still_open["outcome"], "open")
        self.assertTrue(any("等升力条件" in item for item in still_open["open"]))

        # Unstructured open dispute in Auto cannot be laundered into complete via reassign
        for f in self.markers.iterdir():
            f.unlink()
        self.prepare(need="dispute", value="核查归因分歧", stage="首轮争议")
        self.dispatch()
        self.record("1-gpt", "立场一")
        self.record("1-gemini", "立场二")
        self.stage("undecided", open=["自由文本未决争议"])
        step2 = self.advance("改走接力", True, mode="relay", packet="定稿", targets=self.delivery_paths(False))
        self.dispatch(step2)
        self.record("2-gemini", "复核")
        self.deliver(code=2)
        laundered = self.finish("gpt", decisions=["试图洗白未结构化争议"])["receipt"]
        self.assertEqual(laundered["outcome"], "open")
        self.assertIn("自由文本未决争议", laundered["open"])

        # Required stage with verified collaboration + structured unresolved check CAN publish once resolved
        for f in self.markers.iterdir():
            f.unlink()
        self.prepare(mode="challenge", stage="必选质询", checks=["等升力条件"])
        self.dispatch()
        self.record("1-gpt", "需补迎角表")
        self.record("1-gemini", "缺迎角控制")
        self.stage("gpt", decisions=["确认缺迎角记录"], verification={
            "等升力条件": {"method": "unresolved", "evidence": "首阶段缺迎角表"}})
        step2 = self.advance("补证定稿", True, mode="relay", packet="补证稿", targets=self.delivery_paths(False))
        self.dispatch(step2)
        self.record("2-gemini", "复核补证稿通过")
        core = dict(author="gpt", impact="补证完成", partner_work={"2-gemini":"复核补证稿通过"},
                    decisions=["已按补充迎角数据复算等升力条件"],
                    verification={"等升力条件":{"method":"calculation", "evidence":"CL=0.520"}})
        self.deliver("--result", "-", body=dict(core, verification={}), code=2)
        self.assertFalse(self.target.exists())
        digest = self.deliver("--result", "-", body=core)["confirm"]
        self.deliver("--confirm", digest, "--result", "-", body=core)
        dchecks = {str(self.target): {"method": "open", "passed": True, "evidence": "已核对落盘成品"}}
        self.call("finish", self.run_dir, "--result", "-", code=2, body={
            "author": "gpt", "impact": "补证完成", "decisions": [],
            "verification": {"等升力条件": {"method": "calculation", "evidence": "CL=0.520"}},
            "delivery_checks": dchecks})
        resolved = self.call("finish", self.run_dir, "--result", "-",
                             body=dict(core, delivery_checks=dchecks))["receipt"]
        self.assertEqual(resolved["outcome"], "complete")

    def test_v111_model_ceiling_file_identity_and_legacy_migration(self):
        # 1. Default locks Stage 1 explicit model/effort across normal stages; ceiling.models={} opts out
        self.prepare(mode="relay", packet="首稿", stage="阶段一",
                     models={"gemini": "gemini-fixture"}, efforts={"gemini": "high"})
        self.dispatch()
        self.record("1-gemini")
        self.stage("gpt", decisions=["首轮通过"])
        self.advance("漏型号", mode="relay", packet="次稿", code=2)
        self.advance("换型号", mode="relay", packet="次稿", models={"gemini": "gemini-other"}, code=2)
        kept = self.advance("保型号", mode="relay", packet="次稿",
                            models={"gemini": "gemini-fixture"}, efforts={"gemini": "high"})
        self.dispatch(kept)
        self.record("2-gemini")
        self.assertEqual(self.finish("gpt", decisions=["保持指定型号完成"])["receipt"]["outcome"], "complete")

        for f in self.markers.iterdir():
            f.unlink()
        self.prepare(mode="relay", packet="首稿", stage="阶段一可换型",
                     models={"gemini": "gemini-fixture"}, efforts={"gemini": "high"},
                     ceiling={"share": "brief", "models": {}})
        self.dispatch()
        self.record("1-gemini")
        self.stage("gpt", decisions=["首轮通过"])
        switched = self.advance("换型号许可", mode="relay", packet="次稿", models={"gemini": "gemini-other"})
        self.dispatch(switched)
        self.record("2-gemini", extra=["--verified-model", "gemini-other", "--recovery", "原生核对换型"])
        self.assertEqual(self.finish("gpt", decisions=["阶段级型号切换完成"])["receipt"]["outcome"], "complete")

        # 2. Protected input file identity (including case-variant / legacy reservation check at deliver)
        for f in self.markers.iterdir():
            f.unlink()
        src = self.cwd.resolve() / "InputCase.txt"
        src.write_text("原始输入不可覆盖")
        cand = self.cwd.resolve() / "candidate.txt"
        cand.write_text("新内容")
        alias = self.cwd.resolve() / "inputcase.txt"
        if alias.exists() and alias.samefile(src):
            self.invalid(share="files", files=[str(src)], targets=[str(alias)])

        # 3. Genuine 1.1.0 single-stage migration (missing ceiling & locked_lead keys) vs unverifiable multi-stage
        self.prepare(mode="relay", lead="gemini", locked_lead=True, share="files", files=[str(src)], stage="旧版单阶段")
        state_file = Path(self.run_dir) / "state.json"
        saved = json.loads(state_file.read_text())
        saved["version"] = "1.1.0"
        saved.pop("ceiling", None)
        saved.pop("locked_lead", None)
        state_file.write_text(json.dumps(saved))
        self.dispatch()
        self.record("1-gemini", "缺少 DS-ACK 应被拦下", code=2)
        self.record("1-gemini", 'DS-ACK {"source-1.txt":"原始输入不可覆盖"}\n初稿')
        self.call("follow", self.run_dir, "revise", "--note", "-", body="无修订分类应被拦下", code=2)
        self.stage("gemini", decisions=["旧版单阶段迁移通过"])
        self.advance("越权换主创", mode="relay", packet="代写", share="files", files=[str(src)], code=2)
        self.assertEqual(self.call("seal", self.run_dir)["receipt"]["outcome"], "complete")

        # Multi-stage legacy snapshot lacking ceiling refuses unsafe continuation
        self.prepare(stage="旧跨阶段", solo_reason="user_solo", solo_basis="单方")
        saved = json.loads((Path(self.run_dir) / "state.json").read_text())
        saved["version"] = "1.1.0"
        saved.pop("ceiling", None)
        saved["history"] = [{"stage": "未知首阶段", "outcome": "complete", "required": False,
                             "ids": [], "followed": [], "verification": {}, "open": []}]
        (Path(self.run_dir) / "state.json").write_text(json.dumps(saved))
        self.assertEqual(self.call("status", self.run_dir)["prior_stages"], 1)
        self.finish(code=2)
