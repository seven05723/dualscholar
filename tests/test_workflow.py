"""Policy and data-flow tests. No accounts, sockets or real agent processes."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / "skills" / "dualscholar" / "scripts"
sys.path.insert(0, str(SRC))
import orca_transport
import selection
import session
import workflow


def brief(**opts):
    return {"invocation": "$dualscholar", "goal": "核对本月耗时变化。",
            "criteria": ["分母正确，注明基准"], **opts}


class RouteTests(unittest.TestCase):
    def test_direct_and_implicit_request(self):
        with self.assertRaises(ValueError):
            workflow.plan(brief(invocation="分析这项研究"))
        self.assertEqual(workflow.plan(brief())["jobs"], {})
        with self.assertRaises(ValueError):
            workflow.plan(brief(history=["不要携带的无关信息"]))

    def test_automatic_selects_value_not_length(self):
        self.assertEqual(workflow.plan(brief(goal="长资料" * 50000))["jobs"], {})
        p = workflow.plan(brief(signals={"upstream":"原文约束","purpose":"据实成文"}, packet="已核实条件", focus="materials", value="跨页核查", share="brief"))
        self.assertEqual((p["route"], p["lead"], p["jobs"]), ("relay", "gemini", {"gemini": "author"}))
        self.assertEqual(workflow.plan(brief(need="dispute", value="补查前提", share="brief"))["route"],
                         "challenge")
        with self.assertRaises(ValueError):
            workflow.plan(brief(need="alternatives", share="brief"))

    def test_explicit_both_cannot_disappear(self):
        p = workflow.plan(brief(signals={"objective":"review","artifact_ref":"user:packet"}, both=True, share="brief", packet="单项稿件"))
        self.assertTrue(p["required"])
        self.assertEqual(p["jobs"], {"gemini": "review"})
        self.assertTrue(workflow.plan(brief(mode="parallel"))["blocked"])

    def test_mode_and_role_overrides(self):
        for lead, role, need, packet in [
            ("gpt", "review", "review", True), ("gemini", "author", "review", False),
            ("gpt", "evidence", "handoff", False), ("gemini", "author", "handoff", True)
        ]:
            fields = {"packet": "已核实的输入"} if packet else {}
            b = brief(mode="relay", lead=lead, need=need, focus="visual", share="brief", **fields)
            p = workflow.plan(b)
            self.assertEqual(p["lead"], lead)
            self.assertEqual(p["jobs"], {"gemini": role})
            out = workflow.spec(b, role, [])
            self.assertEqual("已核实的输入" in out, packet)

    def test_no_response_leakage_to_independent_worker(self):
        b = brief(mode="parallel", share="brief", value="私有判断不应传递", models={"gemini": "gemini-fixture"})
        p = workflow.plan(b)
        prompts = [workflow.spec(b, role, []) for role in p["jobs"].values()]
        self.assertEqual(prompts[0], prompts[1])
        for key in ("私有判断", "gemini-fixture", "$dualscholar"):
            self.assertNotIn(key, prompts[0])
        with self.assertRaises(ValueError):
            workflow.plan({**b, "packet": "另一个模型的答案"})

    def test_two_verification_methods(self):
        p = workflow.plan(brief(mode="parallel", need="independent-check", share="brief"))
        self.assertEqual(p["jobs"], {"gpt": "deduce", "gemini": "test"})
        self.assertEqual(p["lead"], "open")

    def test_reject_bad_contracts(self):
        for options in [
            {"files": ["/tmp/private"]}, {"share": "files"}, {"mode": "relay", "need": "dispute"},
            {"mode": "relay", "share": "brief"}, {"mode": "parallel", "packet": "draft"},
            {"need": "handoff", "lead": "gemini", "share": "brief", "value": "需要核对"},
            {"checks": ["同名", "同名"]}, {"lead": "unknown"}, {"goal": ""},
            {"criteria": "not a list"}, {"both": "no"}, {"share": "all"},
            {"models": {"gpt": "--some-flag"}}, {"models": {"other": "model"}},
            {"mode": "parallel", "models": {"gemini": "not-gemini"}},
            {"mode": "parallel", "efforts": {"gemini": "high"}},
            {"mode": "parallel", "efforts": {"gemini": "--effort"}, "models": {"gemini": "gemini-demo"}},
            {"models": {"gpt": "gpt-demo"}}
        ]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                workflow.plan(brief(**options))


class StateTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict("os.environ", {}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.folder = tempfile.TemporaryDirectory(prefix="ds-local-")
        isolated = patch.dict("os.environ", {"HOME": self.folder.name})
        isolated.start()
        self.addCleanup(isolated.stop)
        self.addCleanup(self.folder.cleanup)
        self.work = Path(self.folder.name)

    def test_no_send_on_local_or_omitted_confirm(self):
        for sharing in ("local", "brief"):
            p = session.prepare(brief(mode="parallel", share=sharing), self.work)
            with session.locked(p["run"]) as (root, state), patch("orca_transport.launch") as launch:
                self.assertEqual(root.stat().st_mode & 0o777, 0o700)
                session.dispatch(root, state, None)
                with self.assertRaises(ValueError):
                    session.dispatch(root, state, "not-this-batch")
                launch.assert_not_called()
                if sharing == "local":
                    self.assertNotIn("confirm", p)
                    s = session.finish(root, state, {"author": "gpt", "impact": "仅本地完成"})
                    self.assertEqual(s["receipt"]["outcome"], "partial")

    def test_only_listed_files_are_staged_and_detects_changes(self):
        origin = self.work / "原始记录 with spaces.txt"
        origin.write_text("10, 8", encoding="utf-8")
        (self.work / "unrelated.txt").write_text("不允许", encoding="utf-8")
        p = session.prepare(brief(mode="parallel", share="files", files=[str(origin)]), self.work)
        with session.locked(p["run"]) as (root, state):
            a, b = (Path(j["copies"][0]) for j in state["jobs"])
            self.assertFalse(a.samefile(b))
            self.assertFalse(a.samefile(origin))
            self.assertEqual(a.stat().st_mode & 0o777, 0o400)
            view = session.summary(root, state, True)["jobs"]
            self.assertNotIn(str(origin), view[0]["spec"])
            self.assertNotIn("unrelated", view[0]["spec"])
            self.assertNotIn(str(b), view[0]["spec"])
            self.assertEqual(b.read_text(), origin.read_text())
            a.chmod(0o600)
            a.write_text("改动副本", encoding="utf-8")
            with patch("orca_transport.launch") as launch, self.assertRaises(ValueError):
                session.dispatch(root, state, p["confirm"])
            launch.assert_not_called()
            self.assertEqual(origin.read_text(), "10, 8")

    def test_refuse_folder_symlink_and_modified_spec(self):
        f = self.work / "x"
        f.write_text("ok")
        link = self.work / "link"
        link.symlink_to(f)
        for invalid in (self.work, link, self.work / "missing"):
            with self.assertRaises(ValueError):
                session.prepare(brief(mode="parallel", share="files", files=[str(invalid)]), self.work)
        p = session.prepare(brief(mode="challenge", share="brief"), self.work)
        with session.locked(p["run"]) as (root, state), patch("orca_transport.launch") as launch:
            f = root / "1-gemini" / "spec.md"
            f.chmod(0o600)
            f.write_text("unapproved content")
            with self.assertRaises(ValueError):
                session.dispatch(root, state, p["confirm"])
            launch.assert_not_called()

    def test_unknown_is_not_failure_or_success(self):
        p = session.prepare(brief(mode="relay", lead="gemini", share="brief"), self.work)
        with session.locked(p["run"]) as (root, state):
            j = state["jobs"][0]
            # dispatch() charges the batch before any call, including interrupted launches.
            state["spent"] = 1
            j.update(status="unknown", dispatchId="id1")
            with self.assertRaises(ValueError):
                session.record(root, state, j["id"], "id1", "未经核实")
            with self.assertRaises(ValueError):
                session.finish(root, state, {"author": "gpt", "impact": "未回复"})
            session.record(root, state, j["id"], "id1", "实际回报", recovery="核对同一派发和会话",
                           verified_model="gemini-fixture")
            self.assertEqual(j["status"], "succeeded")

    def test_missing_evidence_is_never_verified(self):
        p = session.prepare(brief(solo_reason="user_solo", solo_basis="仅单方核查", checks=["日期"]), self.work)
        with session.locked(p["run"]) as (root, state):
            check = {"author": "gpt", "impact": "标注待核"}
            for item in [{}, {"日期": {"method": "agreed", "evidence": "双方一致"}},
                         {"日期": {"method": "source", "evidence": ""}}]:
                with self.assertRaises(ValueError):
                    session.finish(root, state, {**check, "verification": item})
            s = session.finish(root, state, {**check, "verification": {
                "日期": {"method": "unresolved", "evidence": "原表缺失"}}})
            self.assertEqual(s["receipt"]["outcome"], "open")
            self.assertTrue(s["receipt"]["open"])

    def test_resume_after_interruption_prevents_replay(self):
        p = session.prepare(brief(mode="challenge", share="brief", models={"gpt":"gpt-fixture"}), self.work, owner="main")
        with session.locked(p["run"]) as (root, state), patch.dict("os.environ", {"ORCA_AGENT_SESSION_ID": "main"}), \
                patch("orca_transport.coordinator", return_value=("gpt", "main")), \
                patch("orca_transport.installed", return_value=["gpt", "gemini"]):
            with patch("orca_transport.preflight"), patch("orca_transport.launch", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                session.dispatch(root, state, p["confirm"])
        with session.locked(p["run"]) as (root, state):
            self.assertTrue(all(j["status"] == "sending" for j in state["jobs"]))
            with self.assertRaises(ValueError):
                session.dispatch(root, state, p["confirm"])


class TransportTests(unittest.TestCase):
    def test_catalog_only_advertises_launchable_choices(self):
        options = selection.catalog({"ok": True, "result": {"models": [
            {"id": "gemini-visible", "efforts": [{"value": "high"}], "effortsKnown": False},
            {"id": "gemini-variant", "levelVariants": True, "efforts": ["high"]},
            {"id": "gemini-hidden", "hidden": True},
            {"id": "gemini-running", "runningOnly": True},
            {"id": "abc/gemini"},
        ]}})
        self.assertEqual([x["id"] for x in options], ["gemini-visible", "gemini-variant"])
        self.assertTrue(all(not x["efforts"] for x in options))

    def test_requested_launch_fields_cannot_replace_missing_effective_model(self):
        data = {"state": "ready", "dispatchId": "d", "model": "gemini-echo",
                "launch": {"requested": {"model": "gemini-echo"}, "effective": None}}
        result = orca_transport.receipt(0, json.dumps({"ok": True, "result": data}))
        self.assertNotIn("model", result)
        data["launch"]["effective"] = {"model": "gemini-changed"}
        self.assertIn("mismatch", orca_transport.receipt(0, json.dumps({"ok": True, "result": data})))

    def test_malformed_or_unknown_receipts_never_trigger_retries(self):
        for body in [b"", b"not JSON", b"null", b'{"ok": true, "result": {}}',
                     b'{"ok":false,"error":{"message":"timeout"}}']:
            self.assertEqual(orca_transport.receipt(1, body)["status"], "unknown")
        for raw, status in [("starting", "waiting"), ("ready", "waiting"),
                            ("outcome_unknown", "unknown"), ("failed", "failed")]:
            got = orca_transport.receipt(0, json.dumps({"ok": True, "result": {
                "state": raw, "dispatchId": "d-1", "next": "test"}}))
            self.assertEqual(got["status"], status)
            self.assertEqual(got["next"], "test")

    def test_invalid_number_cannot_block_reconciliation(self):
        for number in ("  ", True, 123, {"invalid": True}):
            result = orca_transport.receipt(0, json.dumps({"ok": True, "result": {
                "dispatchId": number, "state": "ready"}}))
            self.assertEqual(result["status"], "unknown")
            self.assertNotIn("dispatchId", result)

    def test_native_failure_without_token_leak(self):
        got = orca_transport.receipt(1, json.dumps({"ok": False, "result": {
            "failedStage": "agent_readiness", "capability": "private",
            "state": "failed", "dispatchId": "id"}}))
        self.assertEqual(got["status"], "failed")
        self.assertNotIn("private", str(got))

    def test_unconfirmed_turn_is_not_an_exit(self):
        result = {"state": "outcome_unknown", "failedStage": "turn_start_unobserved", "dispatchId": "id"}
        got = orca_transport.receipt(0, json.dumps({"ok": True, "result": result}))
        self.assertEqual(got["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
