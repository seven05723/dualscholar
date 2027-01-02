"""Alpha.3 regressions. Use an isolated fake Orca, never a provider."""
import hashlib
import os
from pathlib import Path
import unittest

import test_alpha2
import test_v13
import test_v140


class Alpha3(unittest.TestCase):
    setUp, call, prepare = test_alpha2.Runs.setUp, test_alpha2.Runs.call, test_alpha2.Runs.prepare
    dispatch, record = test_alpha2.Runs.dispatch, test_alpha2.Runs.record
    stage, finish = test_alpha2.Runs.stage, test_alpha2.Runs.finish
    advance, reviewed = test_alpha2.Runs.advance, test_alpha2.Runs.reviewed
    both, proofs = test_v140.Lifecycle.both, test_v140.Lifecycle.proofs

    def test_integration_implicit_rule_survives_advance(self):
        self.both(signals=test_v13.split(kind="code"))
        self.stage(**self.proofs("unresolved"))
        self.advance("查表", mode="relay", packet="原稿", checks=["integration"],
                     signals={"validation":{"integration":"source"}}, code=2)
        self.dispatch(self.advance("复查", mode="relay", packet="原稿"))
        self.record("2-gemini")
        for proof in [dict(method="source", evidence="只读了源码"),
                      dict(method="test", evidence="没有运行记录")]:
            self.finish(decisions=["复查"], verification={"integration":proof}, code=2)
        proof = dict(method="test", command="python3 -m unittest", passed=True,
                     result="OK", evidence="空输入与标准输入均通过")
        final = self.finish(decisions=["补做测试"], verification={"integration":proof})
        self.assertEqual(final["receipt"]["outcome"], "complete")

    def test_incompatible_integration_preflight(self):
        brief = dict(self.base, signals=test_v13.split(kind="code", validation={"integration":"source"}),
                     checks=["integration"])
        self.call("prepare", "--brief", "-", body=brief, code=2)
        self.assertFalse(list(self.markers.iterdir()))

    def disputed(self, signals):
        p = self.prepare(signals=signals, sources=["抽样方法不同"])
        self.dispatch()
        for who in ("gpt", "gemini"):
            self.record("1-"+who)
        return p

    def test_review_lost_to_risk_routing(self):
        p = self.disputed({"objective":"review", "risk":"premise_disputed"})
        r = self.finish(host_work="核查抽样", same_side_work={"1-gpt":"检查样本"},
                        decisions=["不能证明因果"], verification={
                            "可比性":dict(method="source", evidence="分组不同")})["receipt"]
        self.assertEqual(r["outcome"], "open")
        self.assertEqual(p["objective_checks"], ["objective:review"])
        self.assertEqual(r["verification"]["objective:review"]["method"], "unresolved")

    def test_review_lost_to_method_check(self):
        p = self.prepare(signals={"objective":"review", "risk":"method_sensitive"},
                         checks=["样本"], sources=["分组数据"])
        self.assertIn("objective:review", p["objective_checks"])

    def test_new_draft_does_not_discharge_original(self):
        self.disputed({"objectives":["review","dispute"]})
        self.stage(host_work="核查抽样", same_side_work={"1-gpt":"检查样本"},
                   verification={"objective:dispute":dict(method="source", evidence="抽样不同")})
        p = self.advance("另写新稿", signals={"objective":"create"}, lead="gpt")
        Path(p["draft_path"]).write_text("本轮新稿")
        bound = self.call("bind-draft", self.run_dir)
        self.dispatch(bound)
        self.record("2-gemini")
        r = self.finish(decisions=["检查新稿"], host_work="另写新稿", reviewed_sha256=bound["draft_sha256"],
                        verification={"objective:review":dict(method="source", evidence="新稿已审")})
        self.assertEqual(r["receipt"]["outcome"], "open")
        self.assertTrue(any("objective:review" in s for s in r["receipt"]["open"]))

    def test_relabelled_new_draft_cannot_stand_in_for_missing_original(self):
        self.disputed({"objective":"review","risk":"premise_disputed"})
        self.stage(host_work="检查数据",same_side_work={"1-gpt":"查样本"},
                   verification={"可比性":dict(method="source",evidence="抽样不同")})
        p = self.advance("另写",signals={"objective":"create"},lead="gpt")
        Path(p["draft_path"]).write_text("本轮新稿")
        bound = self.call("bind-draft",self.run_dir)
        self.dispatch(bound)
        self.record("2-gemini")
        self.stage(host_work="起草",reviewed_sha256=bound["draft_sha256"],
                   verification={"新稿":dict(method="source",evidence="检查新稿")})
        self.dispatch(self.advance("重交",mode="relay",packet="本轮新稿"))
        self.record("3-gemini")
        r = self.finish(decisions=["复核"],verification={
            "objective:review":dict(method="source",evidence="同一份新稿")})
        self.assertEqual(r["receipt"]["outcome"],"open")

    def test_creation_and_review_same_stage(self):
        p = self.prepare(signals={"objectives":["create","review"]}, lead="gpt")
        Path(p["draft_path"]).write_text("本轮新稿")
        bound = self.call("bind-draft", self.run_dir)
        self.dispatch(bound)
        self.record("1-gemini")
        r = self.finish(decisions=["检查本轮稿件"], host_work="起草", reviewed_sha256=bound["draft_sha256"],
                        verification={"objective:"+g:dict(method="source", evidence="依据本轮稿件")
                                      for g in ("create","review")})
        self.assertEqual(r["receipt"]["outcome"], "complete")

    def file(self, name, value):
        p = self.cwd.resolve()/name
        p.write_text(value)
        return p

    def test_solo_preview_and_final_check(self):
        src = self.file("data.txt","A")
        artifact = self.file("result.txt","结果")
        target = self.cwd.resolve()/"final.txt"
        opts = dict(share="files", files=[str(src)], solo_reason="user_solo",
                    solo_basis="用户指定单方", checks=["数据"], targets=[str(target)])
        preview = self.call("prepare","--brief","-","--preview-only",body=dict(self.base,**opts))
        self.prepare(**opts)
        args = ("deliver", self.run_dir,"--input", artifact, "--target",target,"--result","-")
        core = dict(author="gpt",impact="核对数据",verification={"数据":dict(method="source",evidence="A")})
        p = self.call(*args, body=core)
        src.write_text("B")
        self.call(*args, "--confirm", p["confirm"], body=core, code=2)
        self.assertFalse(target.exists())
        self.call("prepare","--brief","-","--preview-id",preview["preview_id"],body=dict(self.base,**opts),code=2)
        self.assertFalse(list(self.markers.iterdir()))

    def test_solo_after_advance_checks_new_inputs(self):
        src = self.file("data.txt","A")
        self.reviewed(ceiling={"share":"files","files":[str(src)]})
        self.stage()
        self.advance("本地核对",share="files",files=[str(src)],solo_reason="user_solo",solo_basis="指定单方")
        src.write_text("B")
        self.finish(code=2)
        src.write_text("A")
        self.assertEqual(self.finish()["receipt"]["outcome"], "complete")

    def test_blind_file_is_local_but_still_verified(self):
        draft = self.file("private.txt","原稿结论")
        source = self.file("data.txt","中性记录")
        self.prepare(share="files", files=[str(draft),str(source)],
                     signals={"objective":"review","risk":"premise_disputed","artifact_ref":"file:1"})
        for j in self.call("dispatch",self.run_dir)["jobs"]:
            folder = Path(self.run_dir)/j["id"]
            self.assertEqual([p.read_text() for p in folder.glob("source-*")],["中性记录"])
        draft.write_text("修改结论")
        self.dispatch(code=2)
        self.assertFalse(list(self.markers.iterdir()))

    def test_draft_alone_is_not_blind_evidence(self):
        draft = self.file("draft.txt","原稿")
        b = dict(self.base,share="files",files=[str(draft)],checks=["统计口径"],
                 signals={"objectives":["review","verify"],"artifact_ref":"file:1"})
        self.call("prepare","--brief","-",body=b,code=2)
        alias = draft.with_name("other.txt")
        os.link(draft,alias)
        self.call("prepare","--brief","-",body=dict(b,files=[str(draft),str(alias)]),code=2)

    def test_confirmation_binds_decisions_and_target(self):
        a,b = (self.cwd.resolve()/s for s in ("a.txt","b.txt"))
        src = self.file("candidate.txt","核准稿")
        self.reviewed(targets=[str(a),str(b)])
        args = ("deliver", self.run_dir, "--input",src,"--result","-","--target")
        core = dict(author="gpt",impact="复核",decisions=["接受建议"],partner_work={"1-gemini":"检查"})
        p = self.call(*args,a,body=core)
        self.assertEqual(p["sha256"],hashlib.sha256(src.read_bytes()).hexdigest())
        token = p["confirm"]
        self.call(*args,a,"--confirm",token,body=dict(core,decisions=["拒绝建议"]),code=2)
        self.call(*args,b,"--confirm",token,body=core,code=2)
        self.call(*args,a,"--confirm",p["sha256"],body=core,code=2)
        self.assertFalse(a.exists() or b.exists())
        self.call(*args,a,"--confirm",token,body=dict(reversed(list(core.items()))))
        self.assertEqual(a.read_text(),src.read_text())

    def test_bound_original_must_match_through_multiple_stages(self):
        self.prepare(signals={"objective":"review","risk":"premise_disputed","artifact_ref":"user:packet"},
                     packet="已提交原稿", sources=["抽样记录"])
        self.dispatch()
        for who in ("gpt","gemini"):
            self.record("1-"+who)
        first = self.stage(host_work="核查抽样",same_side_work={"1-gpt":"核查样本"},
                           verification={"依据":dict(method="source",evidence="抽样记录")})
        self.assertEqual(first["stage_receipt"]["outcome"],"open")
        proof = {"objective:review":dict(method="source",evidence="核对抽样段落")}
        self.dispatch(self.advance("审查其他稿",mode="relay",packet="别的稿件"))
        self.record("2-gemini")
        second = self.stage(verification=proof)
        self.assertEqual(second["stage_receipt"]["outcome"],"open")
        self.dispatch(self.advance("审查原稿",mode="relay",packet="已提交原稿"))
        self.record("3-gemini")
        result = self.finish(decisions=["按原稿核实"],verification=proof)
        self.assertEqual(result["receipt"]["outcome"],"complete")

    def test_review_file_visible_in_ordinary_relay(self):
        draft = self.file("paper.txt","待审稿")
        p = self.prepare(share="files",files=[str(draft)],
                         signals={"objective":"review","artifact_ref":"file:1"})
        self.assertEqual(p["route"], "relay")
        self.assertEqual((Path(self.run_dir)/"1-gemini"/"source-1.txt").read_text(), "待审稿")

    def test_duplicate_draft_rejected_in_neutral_inputs(self):
        draft = self.file("paper.txt","待审稿")
        b = dict(self.base, signals={"objective":"review","risk":"premise_disputed","artifact_ref":"user:packet"},
                 packet="待审稿",share="files",files=[str(draft)])
        self.call("prepare","--brief","-",body=b,code=2)
        self.call("prepare","--brief","-",body=dict(b,share="brief",files=[],sources=["待审稿"]),code=2)
        self.assertFalse(list(self.markers.iterdir()))

    def test_blind_preview_and_followup_keep_draft_local(self):
        draft = self.file("paper.txt","待审稿")
        neutral = self.file("neutral.txt","抽样记录")
        options = dict(share="files",files=[str(neutral),str(draft)], checks=["可比性"],
                       signals={"objective":"review","risk":"method_sensitive","artifact_ref":"file:2"})
        p = self.call("prepare","--brief","-","--preview-only",body=dict(self.base,**options))
        self.assertEqual(p["shared_materials"], {"gpt":[str(neutral)],"gemini":[str(neutral)]})
        self.prepare(**options)
        self.dispatch()
        for who in ("gpt","gemini"):
            self.record("1-"+who,content='DS-ACK {"source-1.txt":"抽样记录第1行"}\n已查抽样')
        self.call("follow",self.run_dir,"focus","--to","gemini","--note","-",body="对照抽样定义")
        copies = (Path(self.run_dir)/"2-gemini").glob("source-*")
        self.assertEqual([p.read_text() for p in copies], ["抽样记录"])
