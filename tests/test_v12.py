"""V1.2 routing, selection and closing contracts. No live services."""
import json
from pathlib import Path
import sys
import unittest

import test_v11 as old
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "dualscholar" / "scripts"))
import advisor
import workflow


def task(**options):
    return dict({"invocation": "/dualscholar", "host": "gpt", "goal": "核对方案",
                 "criteria": ["可复核"], "share": "brief"}, **options)


class Routing(unittest.TestCase):
    def test_exact_prefixes(self):
        for mark in workflow.TRIGGERS:
            self.assertTrue(workflow.plan(task(invocation=mark, signals={"objective":"review","artifact_ref":"user:packet"}, packet="草稿"))["required"])
            for value in ("", None, "引用 " + mark, mark + " 任务"):
                with self.assertRaises(ValueError):
                    workflow.plan(task(invocation=value, signals={"objective":"review","artifact_ref":"user:packet"}, packet="草稿"))

    def test_trigger_does_not_reach_either_worker(self):
        for mark in workflow.TRIGGERS:
            for field in workflow.PUBLIC:
                with self.assertRaises(ValueError):
                    workflow.plan(task(mode="parallel", **{field: mark if field == "goal" else [mark]}))
            for role in ("alternative", "position", "focus", "author"):
                with self.assertRaises(ValueError):
                    workflow.spec(task(), role, [], note=mark)

    def test_no_signal_bypass(self):
        for extra in ({"need":"none"}, {"solo_basis":"省事"}, {"solo_reason":"advice_only"},
                      {"solo_reason":"trivial_edit", "solo_basis":"容易", "signals":{"kind":"code"}}, {}):
            with self.assertRaises(ValueError):
                workflow.plan(task(**extra))
        self.assertTrue(workflow.plan(task(share="local"))["blocked"])

    def test_exemptions(self):
        for reason in ("local_only", "user_solo", "trivial_edit"):
            p = workflow.plan(task(solo_reason=reason, solo_basis="用户明确范围", share="local",
                                   signals={"kind":"trivial_edit"}))
            self.assertEqual((p["jobs"], p["route"]), ({}, "solo"))
        p = workflow.plan(task(both=True, share="local", solo_reason="local_only", solo_basis="不共享"))
        self.assertTrue(p["required"] and p["blocked"])
        with self.assertRaises(ValueError):
            workflow.plan(task(solo_reason="local_only", solo_basis="无"))

    def test_auto_selection_for_both_hosts(self):
        for host in workflow.AGENTS:
            for signals, need in [
                ({"risk":"premise_disputed", "kind":"open_design"}, "dispute"),
                ({"risk":"method_sensitive"}, "independent-check"),
                ({"kind":"open_design"}, "alternatives"),
                ({"material":"long_doc", "kind":"code","upstream":"参数表","purpose":"复算"}, "handoff"),
                ({"kind":"planning","upstream":"约束表","purpose":"拟稿"}, "handoff")]:
                b = task(host=host, signals=signals, checks=["边界"])
                a = advisor.advise(b)
                if a["needs_packet"]:
                    b["packet"] = "已核实的条件"
                p = workflow.plan(b)
                self.assertEqual((p["need"],p["jobs"]), (need,a["jobs"]))
                self.assertTrue(p["required"])

    def test_auto_methods_and_manual_override(self):
        p = workflow.plan(task(signals={"risk":"method_sensitive"}, checks=["量纲"]))
        self.assertEqual(p["jobs"], {"gpt":"test","gemini":"deduce"})
        self.assertEqual(workflow.plan(task(mode="parallel", signals={"risk":"premise_disputed"}))
                         ["need"], "alternatives")
        self.assertTrue(advisor.advise(task(signals={"kind":"open_design"}))["infeasible_reason"])

    def test_cross_author(self):
        for kind, host in (("code", "gemini"), ("long_writing", "gpt")):
            p = workflow.plan(task(host=host, signals={"kind":kind,"upstream":"约束","purpose":"实现"}, packet="已核实条件"))
            self.assertEqual(p["jobs"], {workflow.partner(host): "author"})

    def test_resources_before_preferences(self):
        s = {"kind":"long_writing","objective":"review","artifact_ref":"user:packet", "author_tools":["compute"], "capabilities":{
            "gpt":{"available":["compute"], "allow":["compute"], "basis":"本地可算"}}}
        self.assertEqual(workflow.plan(task(signals=s, packet="稿"))["lead"], "gpt")
        self.assertTrue(advisor.advise(task(signals=s, lead="gemini"))["infeasible_reason"])
        s["capabilities"]["gpt"]["allow"] = []
        self.assertTrue(advisor.advise(task(signals=s))["infeasible_reason"])

    def test_playbooks_both_hosts(self):
        for host in workflow.AGENTS:
            for signals, counts in [
                ({"material":"long_doc", "kind":"code","upstream":"参数表","purpose":"复算"}, (1, 1)),
                ({"risk":"method_sensitive"}, (2,3)),
                ({"risk":"premise_disputed","kind":"synthesis"}, (3,3) if host=="gpt" else (2,2))]:
                output = advisor.advise(task(host=host, signals=dict(signals, complexity="multi_stage"),
                                             checks=["口径"]))
                self.assertEqual((output["estimated_calls"],output["planned_max_calls"]), counts)
                # Include explicitly requested follow-ups beyond playbook suggestions.
                maximum = (3 if host == "gemini" else 2) if "upstream" in signals else counts[0]+2
                self.assertEqual(output["max_calls"], maximum)
                for stage in output["stages"]:
                    if "brief" in stage:
                        b = stage["brief"]
                        self.assertEqual("ceiling" in b, stage["action"]=="prepare")
                        if stage["needs_packet"]:
                            b["packet"] = "已核实的数据"
                        self.assertEqual(workflow.plan(b)["jobs"], stage["jobs"])

    def test_budget_and_no_implied_authorization(self):
        options = task(signals={"risk":"method_sensitive","complexity":"multi_stage"},
                       budget={"jobs":2}, checks=["量纲"])
        self.assertEqual(advisor.advise(options)["max_calls"], 2)
        options.pop("share")
        self.assertTrue(advisor.advise(options)["infeasible_reason"])


class Integration(unittest.TestCase):
    setUp = old.BothHosts.setUp
    call = old.BothHosts.call
    prepare = old.BothHosts.prepare
    dispatch = old.BothHosts.dispatch
    record = old.BothHosts.record
    stage = old.BothHosts.stage
    advance = old.BothHosts.advance
    finish = old.BothHosts.finish

    def test_advice_reads_no_session_or_catalog(self):
        self.env["ORCA_CLI_COMMAND"] = "missing"
        before = list(self.cwd.iterdir())
        a = self.call("advise", "--task", "-", body=task(signals={"objective":"review","artifact_ref":"user:packet"}, packet="实际待审稿"))
        self.assertEqual(a["need"], "review")
        self.assertFalse(a["needs_packet"])
        self.assertEqual(list(self.cwd.iterdir()), before)

    def test_same_side_ignores_saved_model(self):
        self.env["DS_LEVEL"] = "high"
        self.call("defaults", "set", "--for", "gpt", "--model", "gpt-other", "--effort", "medium")
        self.call("defaults", "set", "--for", "gemini", "--model", "gemini-other")
        p = self.prepare(invocation="/dualscholar", mode="parallel")
        g, m = p["jobs"]
        self.assertEqual((g["selection_source"], g["requested_model"],g["requested_effort"]),
                         ("window", "gpt-fixture","high"))
        self.assertEqual((m["selection_source"],m["requested_model"]),("personal","gemini-other"))
        self.dispatch()
        args = json.loads((self.markers / "1-gpt").read_text())
        self.assertEqual(args[args.index("--model")+1], "gpt-fixture")

    def test_gemini_variant(self):
        self.env["DS_WINDOW"] = "gemini-fixture-high"
        p = self.prepare(host="gemini", mode="challenge")
        self.assertEqual(p["jobs"][1]["requested_model"], "gemini-fixture-high")
        self.assertEqual(self.dispatch()["jobs"][1]["requested_effort"], "high")

    def test_explicit_no_effort_inheritance(self):
        self.env["DS_LEVEL"] = "high"
        g = self.prepare(mode="parallel",models={"gpt":"gpt-other"})["jobs"][0]
        self.assertEqual(g["selection_source"],"request")
        self.assertNotIn("requested_effort",g)
        self.dispatch()

    def test_drift_stops_both(self):
        self.prepare(mode="parallel")
        self.env["DS_WINDOW"] = "gpt-other"
        self.dispatch(code=2)
        self.env.update(DS_WINDOW="gpt-fixture", DS_LEVEL="low")
        self.dispatch(code=2)
        self.assertFalse(list(self.markers.iterdir()))

    def test_unknown_window(self):
        self.env["DS_WINDOW"] = "gemini-wrong"
        self.assertEqual(self.prepare(mode="parallel")["jobs"][0]["selection_source"],"window_unknown")
        self.dispatch(code=2)
        self.assertFalse(list(self.markers.iterdir()))

    def test_auto_review_requires_report_summary(self):
        self.prepare(signals={"objective":"review","artifact_ref":"user:packet"}, packet="待审稿")
        self.assertTrue(self.initial["required"])
        self.dispatch()
        self.record("1-gemini")
        for invalid in ({}, {"1-gpt":"虚构"}, {"1-gemini": "多行\n内容"}):
            self.finish(partner_work=invalid, decisions=["已检查"],code=2)
        r = self.finish(partner_work={"1-gemini":"指出分母错误"},decisions=["已修正"])["receipt"]
        self.assertIn("指出分母错误", r["closing_line"])
        self.assertEqual(r["partner_work"][0]["role"], "review")

    def test_failure_not_counted(self):
        self.prepare(signals={"objective":"review","artifact_ref":"user:packet"}, packet="草稿")
        self.call("cancel", self.run_dir, "--reason", "未启动")
        self.finish(partner_work={"1-gemini":"成功"}, code=2)
        r = self.finish()["receipt"]
        self.assertEqual(r["outcome"], "partial")
        self.assertIn("未启动",r["closing_line"])

    def test_no_fictitious_participation(self):
        self.prepare(solo_reason="user_solo",solo_basis="仅单方")
        first = self.stage()["stage_receipt"]
        self.assertFalse(first["collab_complete"])
        self.advance("定稿",share="local",need="none",code=2)

    def test_structured_handoff_and_seal(self):
        self.prepare(mode="challenge")
        self.dispatch()
        self.record("1-gpt")
        self.record("1-gemini")
        self.stage(verification={"条件":{"method":"unresolved","evidence":"缺表格"}},
                   partner_work={"1-gemini":"发现未控制变量"})
        self.advance("成文",share="local",need="none")
        self.stage()
        r = self.call("seal",self.run_dir)["receipt"]
        self.assertEqual(r["outcome"],"open")
        self.assertIn("发现未控制变量",r["closing_line"])
        self.assertNotIn("gpt-fixture",r["closing_line"])

    def test_free_gap_with_same_text(self):
        self.prepare(signals={"objective":"review","artifact_ref":"user:packet"}, packet="待审稿")
        self.dispatch()
        self.record("1-gemini")
        self.stage(verification={"x":{"method":"unresolved","evidence":"y"}},open=["x — y"])
        self.advance("成文",share="local",need="none",code=2)

    def test_interim_resolution_requires_decisions(self):
        self.prepare(signals={"objective":"review","artifact_ref":"user:packet"}, packet="待审稿")
        self.dispatch()
        self.record("1-gemini")
        self.stage(verification={"x":{"method":"unresolved","evidence":"y"}})
        self.advance("补证",share="local",need="none")
        self.call("finish", self.run_dir, "--result", "-", "--stage", code=2, body={
            "author":"gpt", "impact":"检查", "verification":{"x":{"method":"source","evidence":"z"}}})
        r = self.finish(decisions=["已核实"],verification={"x":{"method":"source","evidence":"z"}})
        self.assertEqual(r["receipt"]["outcome"],"complete")
        self.assertIn("gemini-fixture",r["closing_line"])

    def test_legacy_policy_persists(self):
        self.prepare(solo_reason="user_solo",solo_basis="本地")
        statefile = Path(self.run_dir) / "state.json"
        state = json.loads(statefile.read_text())
        state.pop("policy_version")
        state["version"] = "1.1.1"
        statefile.write_text(json.dumps(state))
        self.stage()
        for name in ("旧任务中间", "旧任务收尾"):
            self.assertEqual(self.advance(name)["route"],"solo")
            self.stage()
        self.assertEqual(json.loads(statefile.read_text())["policy_version"],"1.1.1")

    def test_local_gap_cannot_advance_normally(self):
        self.prepare(solo_reason="user_solo",solo_basis="仅本阶段单方")
        self.stage(verification={"x":{"method":"unresolved","evidence":"y"}})
        self.advance("试图绕过", mode="relay", packet="原稿", code=2)

    def test_reassign_cannot_downgrade_required(self):
        self.prepare(signals={"objective":"review","artifact_ref":"user:packet"}, packet="待审稿")
        self.call("cancel", self.run_dir, "--reason", "助手未启动")
        self.stage()
        self.advance("放弃", True, solo_reason="user_solo", solo_basis="未经确认", code=2)

    def test_missing_window_never_uses_preference(self):
        self.env["DS_WINDOW"] = ""
        p = self.prepare(mode="challenge")
        self.assertEqual(p["jobs"][0]["selection_source"], "window_unknown")
        self.dispatch(code=2)
        self.assertFalse(list(self.markers.iterdir()))

    def test_no_task_closing(self):
        for command in (("probe",), ("models",), ("defaults","show")):
            self.assertIn("未启动",self.call(*command)["closing_line"])
        self.assertFalse(list(self.markers.iterdir()))
