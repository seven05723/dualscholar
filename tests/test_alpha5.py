"""Alpha.5. Exercise annotated research requests on both hosts and isolated CLI runs."""
from pathlib import Path
import unittest

import test_alpha4
from test_v141 import advisor, task, workflow


class Routes(unittest.TestCase):
    def test_explicit_review_cannot_become_remote_authorship(self):
        for host in workflow.AGENTS:
            peer = workflow.partner(host)
            for goals in ({"objective": "review"}, {"objectives": ["review"]}):
                with self.subTest(host=host, goals=goals):
                    b = task(host=host, mode="relay", lead=peer, signals=goals)
                    self.assertIsNotNone(advisor.advise(b)["infeasible_reason"])
                    self.assertEqual(advisor.advise(dict(b, signals={}))["jobs"], {peer: "author"})

    def test_relay_with_an_original_always_assigns_a_reviewer(self):
        for host in workflow.AGENTS:
            for kind in ("code", "long_writing"):
                b = task(host=host, mode="relay", packet="论文原文",
                         signals={"kind":kind, "objectives":["review"], "artifact_ref":"user:packet"})
                self.assertEqual(workflow.plan(b)["jobs"], {workflow.partner(host): "review"})

    def test_manual_nonreview_modes_keep_review_obligation(self):
        for host in workflow.AGENTS:
            for mode, need, signals in (
                    ("parallel", "split", test_alpha4.split(objective="review")),
                    ("parallel", "alternatives", {"objective":"review"}),
                    ("relay", "handoff", {"objective":"review","upstream":"证据","purpose":"核对"})):
                with self.subTest(host=host, need=need):
                    b = task(host=host, mode=mode, need=need, signals=signals, checks=["完整性"])
                    if need == "alternatives":
                        b["sources"] = ["中性材料"]
                    self.assertEqual(workflow.plan(b)["objective_checks"], ["objective:review"])
                    if need != "alternatives":
                        b["signals"]["artifact_ref"] = "file:1"
                        b["files"], b["share"] = ["original.txt"], "files"
                        with self.assertRaisesRegex(ValueError, "不接收待审原稿"):
                            workflow.plan(b)

    def test_risk_first_plans_preserve_original_deliverable(self):
        for host in workflow.AGENTS:
            for objective, risk, need in (
                    ("create", "premise_disputed", "dispute"),
                    ("transform", "method_sensitive", "independent-check"),
                    ("compare", "premise_disputed", "dispute"),
                    ("verify", "premise_disputed", "dispute")):
                with self.subTest(host=host, objective=objective, risk=risk):
                    p = advisor.advise(task(host=host, signals=dict(objective=objective, risk=risk),
                                            sources=["抽样数据"], checks=["组间差异"]))
                    self.assertEqual(p["need"], need)
                    self.assertEqual(p["objective_checks"], ["objective:" + objective])
                    self.assertEqual(p["estimated_calls"], 2)


class Lifecycle(unittest.TestCase):
    helpers = test_alpha4.Alpha4
    setUp, call, prepare = helpers.setUp, helpers.call, helpers.prepare
    dispatch, record, finish = helpers.dispatch, helpers.record, helpers.finish
    stage, file, advance, assess = helpers.stage, helpers.file, helpers.advance, helpers.assess

    def collect(self):
        self.dispatch()
        for who in ("gpt", "gemini"):
            self.record("1-" + who)

    def test_dispute_result_does_not_prove_paper_written(self):
        self.prepare(signals={"objective":"create", "risk":"premise_disputed"},
                     goal="查清组间差异能否归因于处理方法，再写论文讨论段")
        self.collect()
        r = self.finish(host_work="对照样本", same_side_work={"1-gpt":"比较分组"},
                        decisions=["暂不归因"], verification={"分组":test_alpha4.source("缺对照")})["receipt"]
        self.assertEqual(r["outcome"], "open")
        self.assertEqual([v["claim"] for v in r["pending_checks"]], ["objective:create"])

    def test_independent_proposals_do_not_receive_paper(self):
        draft = self.file("paper.txt", "论文原稿")
        b = dict(share="files", files=[str(draft)], checks=["样本量"],
                 signals={"objectives":["review","compare"], "artifact_ref":"file:1"},
                 sources=["两组各十人"])
        preview = self.call("prepare","--brief","-","--preview-only",body=dict(self.base, **b))
        self.assertEqual(preview["shared_materials"], {"gpt":[], "gemini":[]})
        p = self.prepare(**b)
        self.assertEqual(p["need"], "alternatives")
        self.collect()
        for who in ("gpt","gemini"):
            self.assertFalse(list((Path(self.run_dir)/("1-"+who)).glob("source-*")))
        self.call("follow",self.run_dir,"focus","--to","gemini","--note","-",body="论文原稿",code=2)
        proof = {key:test_alpha4.source("已对照样本表与原稿第 2 段")
                 for key in ("样本量","objective:review","objective:compare")}
        result = self.finish(host_work="比较方案并核对原稿",same_side_work={"1-gpt":"抽样方案"},
                             decisions=["采用分层抽样"],verification=proof)
        self.assertEqual(result["receipt"]["outcome"], "complete")

    def test_review_plus_comparison_accepts_local_text(self):
        b = dict(signals={"objectives":["compare","review"], "artifact_ref":"user:packet"},
                 checks=["可行性"], sources=["抽样条件"], packet="尚未公布的原稿")
        self.prepare(**b)
        for who in workflow.AGENTS:
            spec = (Path(self.run_dir)/("1-"+who)/"spec.md").read_text()
            self.assertNotIn(b["packet"], spec)
            self.assertIn("抽样条件", spec)

    def test_advance_and_assess_surface_unfinished_paper(self):
        self.prepare(signals={"objective":"create", "risk":"premise_disputed"},
                     goal="查清归因，再写讨论")
        self.collect()
        first = self.stage(host_work="核对证据", same_side_work={"1-gpt":"原始分组"},
                           verification={"分组":test_alpha4.source("缺少对照")})["stage_receipt"]
        self.assertEqual(first["outcome"], "open")
        advice = self.assess("sufficient")
        self.assertEqual(advice["action"], "unresolved")
        self.assertEqual(advice["pending_checks"], first["pending_checks"])
        local = self.advance("补写讨论", need="none", share="local")
        self.assertEqual(local["transition"]["pending_checks"], first["pending_checks"])
        self.assertEqual(len(list(self.markers.iterdir())), 2)
        proof = {"objective:create":dict(test_alpha4.source("成稿第 3 段已注明缺少对照"), resolves_stage=1)}
        r = self.stage(verification=proof)["stage_receipt"]
        self.assertEqual(r["outcome"], "complete")
        self.assertEqual(self.assess("sufficient")["action"], "seal")
        final = self.call("seal", self.run_dir)["receipt"]
        self.assertEqual(final["pending_checks"], [])
        self.assertEqual(final["calls"], 2)

    def test_repeated_original_cannot_return_in_proposal(self):
        self.prepare(mode="relay", packet="原稿版本")
        self.dispatch()
        self.record("1-gemini")
        self.stage()
        self.advance("另提方案", signals={"objective":"compare"}, checks=["抽样"],
                     sources=["原稿版本"], code=2)
        self.assertEqual(len(list(self.markers.iterdir())), 1)

    def test_proposal_report_cannot_replace_missing_original(self):
        self.prepare(mode="parallel", signals={"objectives":["compare","review"]},
                     sources=["抽样表"], checks=["可行性"])
        self.dispatch()
        self.record("1-gpt", content="阶段生成的方案")
        self.record("1-gemini", content="另一份方案")
        proof = test_alpha4.source("对照两份抽样方案")
        first = self.stage(host_work="比较方案", same_side_work={"1-gpt":"抽样方案"},
                           verification={"objective:compare":proof, "可行性":proof})["stage_receipt"]
        self.assertEqual(first["outcome"], "open")
        self.dispatch(self.advance("补审", mode="relay", packet="阶段生成的方案"))
        self.record("2-gemini")
        self.finish(code=2, decisions=["误将方案当成原稿"], verification={
            "objective:review":dict(test_alpha4.source("已核对方案"), resolves_stage=1)})
        r = self.stage(verification={"objective:review":test_alpha4.source("已核对方案")})["stage_receipt"]
        self.assertEqual(r["outcome"], "open")
        self.assertEqual([gap["stage"] for gap in r["pending_checks"]], [1])
        self.dispatch(self.advance("核对用户原文", mode="relay", packet="用户的论文"))
        self.record("3-gemini")
        r = self.finish(decisions=["核对原文"], verification={
            "objective:review":dict(test_alpha4.source("原稿第 2 段"), resolves_stage=1)})
        self.assertEqual(r["receipt"]["outcome"], "complete")

    def test_local_supplement_needs_no_reassignment(self):
        local = dict(solo_reason="local_only", solo_basis="仅限本地核验", share="local")
        self.prepare(signals={"objective":"review"}, **local)
        prior = self.stage()["stage_receipt"]
        self.assertEqual(prior["outcome"], "open")
        self.assertFalse(prior["collab_complete"])
        self.advance("补审", signals={"objective":"review","artifact_ref":"user:packet"},
                     packet="用户原文", **local)
        r = self.finish(decisions=["核对原文"], verification={
            "objective:review":dict(test_alpha4.source("原稿第 2 段"), resolves_stage=1)})["receipt"]
        self.assertEqual((r["outcome"], r["calls"]), ("complete", 0))
        self.assertFalse(r["collab_complete"])
        self.assertFalse(r["stages"][0]["reassign"])

    def test_handoff_alone_does_not_finish_review(self):
        self.prepare(mode="relay", need="handoff", lead="gpt",
                     signals={"objective":"review","upstream":"整理证据","purpose":"复核原稿"})
        self.dispatch()
        self.record("1-gemini")
        r = self.finish(decisions=["核对了资料"])["receipt"]
        self.assertEqual(r["outcome"], "open")
        self.assertEqual([v["claim"] for v in r["pending_checks"]], ["objective:review"])

    def test_local_gap_cannot_start_workers(self):
        self.prepare(solo_reason="user_solo", solo_basis="只在当前窗口处理",
                     signals={"objective":"review"})
        self.stage()
        self.advance("外发", mode="relay", packet="论文原文", code=2)
        self.assertEqual(list(self.markers.iterdir()), [])

    def test_local_free_text_gap_still_blocks_advance(self):
        local = dict(solo_reason="local_only", solo_basis="仅在本地", share="local")
        self.prepare(signals={"objective":"review"}, **local)
        self.stage(open=["还没确定统计口径"])
        self.advance("补证", code=2, **local)
