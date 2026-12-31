"""Read-only diagnostics, variant resolution and safe recovery against fake Orca."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_v13 as base
import identity
import permissions
import selection
import workflow


class Compatibility(unittest.TestCase):
    def test_dynamic_efforts_and_exact_ids(self):
        rows = [{"id":"gemini-demo", "efforts":["ultra", "high"]},
                {"id":"gemini-demo-high", "efforts":[]}]
        opts = selection.catalog({"ok":True, "result":{"models":rows}})
        self.assertEqual(selection.window_variant(opts, "gemini-demo-ultra", None),
                         {"model":"gemini-demo", "effort":"ultra"})
        self.assertEqual(selection.window_variant(opts, "gemini-demo-high", None),
                         {"model":"gemini-demo-high"})
        for name, level in (("gemini-demo-other", None), ("gemini-demo-ultra","high"),
                            ("gemini-demo-high","high")):
            with self.assertRaises(ValueError):
                selection.window_variant(opts, name, level)
        with patch("identity.raw_session_model", return_value="gemini-demo-ultra"):
            self.assertEqual(identity.conversation_model("sid", "gemini", expected={
                "requested_model":"gemini-demo", "requested_effort":"ultra"})["effort"], "ultra")

    def test_unknown_efforts_never_guessed(self):
        opts = selection.catalog({"ok":True, "result":{"models":[
            {"id":"gemini-test","efforts":["high"],"effortsKnown":False}]}})
        self.assertEqual(selection.window_variant(opts,"gemini-test",None), {"model":"gemini-test"})
        with self.assertRaises(ValueError):
            selection.window_variant(opts,"gemini-test","high")

    def test_unrelated_and_conflicting_window_settings(self):
        entry = dict(orcaSessionId="a", agent="codex", options={"model":"gpt-a"})
        view = dict(orcaSessionId="a",places=[entry,dict(entry, options={"model":"gpt-b"})])
        self.assertEqual(identity.window_info("a","gpt",view), ({}, "conflict"))
        self.assertEqual(identity.window_info("b","gpt",view), ({}, "unknown"))

    def test_compute_shortcut(self):
        entry = dict(approved_compute=True,scope="仅复算",basis="已验证可用且获准")
        def task(item):
            return base.task(mode="relay", packet="公开数值", resources={"gemini": item})
        self.assertEqual(permissions.expand(task(entry))["resources"]["gemini"]["allow"], ["compute"])
        self.assertEqual(workflow.plan(task(entry))["jobs"], {"gemini":"review"})
        for item in (dict(entry, approved_compute=False), dict(entry, basis=""),dict(entry, allow=["scratch"])):
            with self.assertRaises(ValueError):
                workflow.plan(task(item))


class Maintenance(unittest.TestCase):
    setUp = base.Run.setUp
    call = base.Run.call
    prepare = base.Run.prepare
    dispatch = base.Run.dispatch
    record = base.Run.record
    finish = base.Run.finish
    stage = base.Run.stage
    advance = base.Run.advance

    def test_doctor_no_models_or_workers(self):
        self.assertEqual(self.call("doctor")["window_source"],"sqlite")
        self.env["DUALSCHOLAR_DISABLE_SQLITE"] = "1"
        self.assertEqual(self.call("doctor")["window_source"],"unknown")
        self.env["DS_CASE"] = "public"
        self.assertEqual(self.call("doctor")["window_source"],"agent.show")
        self.env.pop("ORCA_AGENT_SESSION_ID")
        self.env["ORCA_CLI_COMMAND"] = "missing"
        result = self.call("doctor")
        self.assertIsNone(result["host"])
        self.assertTrue(any(i.startswith("CLI_UNAVAILABLE") for i in result["issues"]))
        self.assertEqual(list(self.markers.iterdir()),[])
        self.assertFalse(Path(self.env["DS_CATALOG_LOG"]).exists())

    def test_public_window_without_private_db(self):
        self.env.update(DUALSCHOLAR_DISABLE_SQLITE="1", DS_CASE="public")
        self.assertEqual(self.prepare(mode="parallel")["jobs"][0]["requested_model"], "gpt-fixture")
        self.dispatch()

    def test_no_sqlite_parallel(self):
        self.env["DUALSCHOLAR_DISABLE_SQLITE"] = "1"
        self.prepare(mode="parallel")
        self.dispatch(code=2)
        self.assertFalse(list(self.markers.iterdir()))
        self.prepare(mode="parallel", models={"gpt":"gpt-fixture"})
        self.dispatch()

    def test_recover_after_interruption_is_idempotent(self):
        self.prepare(mode="relay",packet="稿")
        self.dispatch()
        statefile = Path(self.run_dir)/"state.json"
        state = json.loads(statefile.read_text())
        job = state["jobs"][0]
        job.update(status="sending")
        for key in ("dispatchId","taskId"):
            del job[key]
        statefile.write_text(json.dumps(state))
        before = statefile.read_bytes()
        for case, action in (("not-done","wait"),("wrong-owner","verify"),("gone","record"),("gone","record")):
            self.env["DS_CASE"] = case
            row = self.call("recover",self.run_dir)["jobs"][0]
            self.assertEqual(row["action"],action,row)
            if action == "record":
                self.assertTrue(row["journal_candidate"])
                self.assertEqual(row["dispatchId"],"sim-1-gemini")
        self.call("clean",self.run_dir,code=2)
        self.dispatch(code=2)
        self.assertEqual(before,statefile.read_bytes())
        self.assertEqual(len(list(self.markers.iterdir())),1)
        self.record("1-gemini",extra=["--recovery","已核对原回报与任务编号"])
        self.finish(decisions=["采纳校验"])

    def test_recover_unknown_no_journal(self):
        self.env["DS_CASE"] = "unknown"
        self.prepare(mode="relay",packet="原稿")
        self.dispatch(code=3)
        job = self.call("recover",self.run_dir)["jobs"][0]
        self.assertEqual(job["action"], "verify")
        self.call("clean",self.run_dir,code=2)
        self.assertEqual(len(list(self.markers.iterdir())),1)

    def completed(self):
        original = self.cwd.resolve()/"paper.md"
        original.write_text("原件")
        self.prepare(share="files", files=[str(original)],
                     signals={"objective":"review","artifact_ref":"file:1"})
        self.dispatch()
        self.record("1-gemini",content='DS-ACK {"source-1.md":"第一行原件"}\n核实完成')
        self.finish(decisions=["采纳校验"])
        self.env["DS_CASE"] = "gone"
        return Path(self.run_dir)/"1-gemini"

    def test_clean_requires_release_and_fresh_preview(self):
        folder = self.completed()
        extra = folder/"extra.txt"
        extra.write_text("保留")
        before = {p:p.read_bytes() for p in folder.iterdir() if p.is_file()}
        view = self.call("clean", self.run_dir)
        self.assertEqual(view["removed"],0)
        self.assertEqual(len(view["files"]),2)
        self.call("clean", self.run_dir, "--confirm","wrong",code=2)
        for case in ("retained","not-done","wrong-owner","reused"):
            self.env["DS_CASE"] = case
            self.call("clean",self.run_dir,"--confirm",view["confirm"],code=2)
        self.assertTrue(all(p.read_bytes() == data for p,data in before.items()))
        self.env["DS_CASE"] = "gone"
        self.assertEqual(self.call("clean",self.run_dir,"--confirm",view["confirm"])["removed"],2)
        self.assertTrue((self.cwd/"paper.md").is_file())
        self.assertTrue(all(p.read_bytes() == data for p,data in before.items()
                            if p.name not in ("spec.md","source-1.md")))
        self.assertIsNone(self.call("clean",self.run_dir)["confirm"])
        self.assertTrue(self.call("status",self.run_dir)["receipt"]["collab_complete"])

    def test_clean_protects_modified_and_linked_files(self):
        folder = self.completed()
        file = folder/"source-1.md"
        code = self.call("clean",self.run_dir)["confirm"]
        file.chmod(0o600)
        file.write_text("修改")
        file.chmod(0o400)
        self.call("clean",self.run_dir,"--confirm",code,code=2)
        file.unlink()
        file.symlink_to(self.cwd/"paper.md")
        self.call("clean",self.run_dir,"--confirm",code,code=2)
        self.assertTrue((folder/"spec.md").exists())
        self.assertEqual(file.read_text(),"原件")

    def test_keep_open_requires_explicit_boolean(self):
        self.call("prepare", "--brief", "-", body=dict(self.base,mode="relay",packet="稿",keep_open="false"),code=2)
        self.prepare(mode="relay",packet="稿",keep_open=True)
        self.dispatch()
        self.assertIn("--keep-open",json.loads((self.markers/"1-gemini").read_text()))
        self.record("1-gemini")
        self.finish(decisions=["核实"])
        self.env["DS_CASE"] = "released"
        self.call("clean", self.run_dir, code=2)

    def test_default_release_and_unresolved_report(self):
        self.prepare(mode="relay",packet="稿")
        self.dispatch()
        self.assertNotIn("--keep-open",json.loads((self.markers/"1-gemini").read_text()))
        self.record("1-gemini")
        self.finish(decisions=["核实"],open=["仍需核对来源"])
        self.env["DS_CASE"] = "released"
        self.call("clean",self.run_dir,code=2)

    def test_withdrawn_before_launch(self):
        self.prepare(mode="relay",packet="原稿")
        self.call("cancel", self.run_dir, "--reason","额度不足")
        self.finish()
        preview = self.call("clean", self.run_dir)
        self.assertEqual(preview["files"], ["1-gemini/spec.md"])
        self.assertFalse(list(self.markers.iterdir()))

    def test_clean_multiple_stages(self):
        self.prepare(mode="relay",packet="稿")
        self.dispatch()
        self.record("1-gemini")
        self.stage()
        self.advance("第二轮",mode="relay",packet="稿")
        self.dispatch(batch=self.call("status",self.run_dir))
        self.record("2-gemini")
        self.finish(decisions=["核查"])
        self.env["DS_CASE"] = "released"
        self.assertEqual(len(self.call("clean",self.run_dir)["files"]),2)
