"""Offline controller regressions for evidence carried across stages."""
import hashlib
import json
from pathlib import Path
import unittest

import test_alpha2
import test_alpha3
from test_v13 import split


def source(note):
    return dict(method="source", evidence=note)


class Alpha4(unittest.TestCase):
    setUp, call, prepare = test_alpha2.Runs.setUp, test_alpha2.Runs.call, test_alpha2.Runs.prepare
    dispatch, record, stage = test_alpha2.Runs.dispatch, test_alpha2.Runs.record, test_alpha2.Runs.stage
    finish, advance, assess = test_alpha2.Runs.finish, test_alpha2.Runs.advance, test_alpha2.Runs.assess
    reviewed, file = test_alpha2.Runs.reviewed, test_alpha3.Alpha3.file
    both, proofs = test_alpha3.Alpha3.both, test_alpha3.Alpha3.proofs

    def local_delivery(self):
        p = self.prepare(signals={"objective":"create"}, lead="gpt")
        Path(p["draft_path"]).write_text("证据不足")
        bound = self.call("bind-draft", self.run_dir)
        self.dispatch(bound)
        self.record("1-gemini", content="同意证据不足")
        self.stage(host_work="核对报告", reviewed_sha256=bound["draft_sha256"],
                   verification={"结论":source("证据不足")})
        out = self.cwd.resolve()/"out.txt"
        self.advance("本地收尾", need="none", share="local", targets=[str(out)])
        candidate = self.file("candidate.txt","证据充分")
        args = ("deliver",self.run_dir,"--input",candidate,"--target",out,"--result","-")
        core = dict(author="gpt",impact="交付稿件",partner_work={},decisions=["核对原稿"])
        return out, candidate, args, core

    def test_changed_draft_needs_evidence_even_after_local_handoff(self):
        out, candidate, args, core = self.local_delivery()
        self.call(*args,body=core,code=2)
        self.assertFalse(out.exists())
        key = "candidate:" + hashlib.sha256(candidate.read_bytes()).hexdigest()
        core["verification"] = {key:source("重新检查了补充数据")}
        token = self.call(*args,body=core)["confirm"]
        self.call(*args,"--confirm",token,body=core)
        core["delivery_checks"] = {str(out):dict(method="open",passed=True,evidence="已打开")}
        r = self.call("finish",self.run_dir,"--result","-",body=core)
        self.assertEqual(r["receipt"]["outcome"],"complete")

    def test_unchanged_draft_is_still_valid(self):
        out, candidate, args, core = self.local_delivery()
        candidate.write_text("证据不足")
        token = self.call(*args,body=core)["confirm"]
        self.call(*args,"--confirm",token,body=core)
        self.assertEqual(out.read_text(),"证据不足")

    def paper(self, name, n, **kw):
        opts = dict(signals={"objective":"review","risk":"premise_disputed",
                             "artifact_ref":"user:packet"}, packet=name, sources=["抽样表"])
        opts.update(kw)
        if opts.get("packet") is None: del opts["packet"]
        p = self.prepare(**opts) if n == 1 else self.advance(name,**opts)
        self.dispatch(p)
        for who in ("gpt","gemini"):
            self.record(f"{n}-{who}")
        return self.stage(host_work="查抽样表", same_side_work={f"{n}-gpt":"检查分组"},
                          verification={"可比性":source("两组样本不同")})["stage_receipt"]

    def test_new_review_does_not_fill_missing_paper(self):
        self.paper("甲缺原稿", 1, packet=None,
                   signals={"objective":"review", "risk":"premise_disputed"})
        p = self.advance("审乙", packet="乙论文", sources=["乙抽样表"],
                         signals={"objective":"review", "risk":"premise_disputed",
                                  "artifact_ref":"user:packet"})
        self.dispatch(p)
        for who in ("gpt", "gemini"):
            self.record("2-" + who)
        r = self.stage(host_work="对照乙原稿", same_side_work={"2-gpt":"核实样本"},
                       verification={"objective:review":source("乙第 2 段")})["stage_receipt"]
        self.assertEqual([gap["stage"] for gap in r["pending_checks"]], [1])
        self.dispatch(self.advance("补审甲", mode="relay", packet="甲论文"))
        self.record("3-gemini")
        proof = dict(source("甲第 3 段"), resolves_stage=1)
        final = self.finish(decisions=["已取得甲原稿"], verification={"objective:review":proof})
        self.assertEqual(final["receipt"]["outcome"], "complete")

    def test_two_papers_only_one_reviewed(self):
        self.paper("论文甲",1)
        self.paper("论文乙",2)
        self.dispatch(self.advance("补审甲",mode="relay",packet="论文甲"))
        self.record("3-gemini")
        r = self.finish(decisions=["只查甲"],verification={"objective:review":source("甲第二段")})["receipt"]
        self.assertEqual(r["outcome"],"open")
        self.assertEqual([x["stage"] for x in r["pending_checks"]],[2])

    def test_two_papers_resolve_in_reverse_order(self):
        self.paper("论文甲",1)
        self.paper("论文乙",2)
        for n, name in [(3,"论文乙"),(4,"论文甲")]:
            self.dispatch(self.advance("核对"+name,mode="relay",packet=name))
            self.record(f"{n}-gemini")
            proof = {"objective:review":source("查过"+name)}
            if n == 3:
                r = self.stage(verification=proof)["stage_receipt"]
                self.assertEqual([x["stage"] for x in r["pending_checks"]],[1])
            else:
                self.assertEqual(self.finish(decisions=["补查甲"],verification=proof)["receipt"]["outcome"],"complete")

    def test_two_modules_do_not_share_one_integration_check(self):
        self.both(signals=split(kind="code"))
        self.stage(**self.proofs("unresolved"))
        s = split(kind="code",interface="绘图函数")
        s["parts"]["gpt"]["output"]="绘图实现"
        s["parts"]["gemini"]["output"]="绘图测试"
        self.dispatch(self.advance("绘图模块",signals=s))
        for who in ("gpt","gemini"):
            self.record("2-"+who)
        test = dict(method="test",command="python3 -m unittest test_plot",passed=True,result="OK",evidence="绘图通过")
        proof = {"2-gpt":source("绘图实现"),"2-gemini":source("绘图测试"),"integration":test}
        r = self.stage(decisions=["只检查绘图"],verification=proof)["stage_receipt"]
        self.assertEqual(r["outcome"],"open")
        self.assertEqual([x["stage"] for x in r["pending_checks"]],[1])
        self.dispatch(self.advance("补测解析",mode="relay",packet="解析模块"))
        self.record("3-gemini")
        checked = dict(test,command="python3 -m unittest test_parse",evidence="解析通过")
        for invalid in (2, True, 0, "1", None):
            self.finish(code=2, decisions=["补测"], verification={"integration":dict(checked,resolves_stage=invalid)})
        r = self.finish(decisions=["补测解析"],verification={"integration":dict(checked,resolves_stage=1)})
        self.assertEqual(r["receipt"]["outcome"],"complete")

    def test_same_named_checks_need_unambiguous_resolution(self):
        self.reviewed(checks=["误差"])
        self.stage(verification={"误差":dict(method="unresolved",evidence="甲缺表")})
        self.dispatch(self.advance("乙",mode="relay",packet="乙报告",checks=["误差"]))
        self.record("2-gemini")
        self.stage(verification={"误差":dict(method="unresolved",evidence="乙缺表")})
        self.dispatch(self.advance("查表",mode="relay",packet="补充表"))
        self.record("3-gemini")
        r = self.finish(decisions=["只补乙"],verification={"误差":dict(source("乙表"),resolves_stage=2)})["receipt"]
        self.assertEqual(r["outcome"],"open")
        self.assertIn("甲缺表",str(r["open"]))

    def test_previous_file_cannot_return_as_blind_input(self):
        path = self.file("paper.txt","原始稿件")
        self.paper("甲",1,share="files",files=[str(path)],packet=None,
                   signals={"objective":"review","risk":"premise_disputed","artifact_ref":"file:1"})
        self.advance("独立复算",share="files",files=[str(path)],checks=["数值"],
                     signals={"objective":"verify"},sources=["数据"],code=2)
        self.assertEqual(len(list(self.markers.iterdir())),2)

    def test_previous_text_cannot_return_as_blind_input(self):
        self.paper("论文原稿",1)
        self.advance("独立复算",checks=["数值"],signals={"objective":"verify"},sources=["论文原稿"],code=2)
        self.dispatch(self.advance("独立复算",checks=["数值"],signals={"objective":"verify"},sources=["中性参数表"]))

    def test_follow_and_assess_do_not_reveal_original(self):
        self.prepare(signals={"objective":"review","risk":"premise_disputed","artifact_ref":"user:packet"},
                     packet="原文结论",sources=["抽样表"])
        self.dispatch()
        for who in ("gpt","gemini"):
            self.record("1-"+who)
        args=("follow",self.run_dir,"focus","--to","gemini","--note","-")
        self.call(*args,body="原文结论",code=2)
        self.assertEqual(self.assess("conflict",expected="原文结论",target="gemini")["action"],"unresolved")
        self.assertIn("confirm",self.call(*args,body="请核对样本数"))

    def test_solo_review_and_verify_file(self):
        path = self.file("paper.txt","甲论文")
        self.solo_review("file:1", share="files", files=[str(path)])

    def test_solo_review_and_verify_packet(self):
        self.solo_review("user:packet", share="local", packet="原稿内容")

    def solo_review(self, ref, **kw):
        p = self.prepare(solo_reason="user_solo",solo_basis="用户指定单方",
                         signals={"objectives":["review","verify"],"artifact_ref":ref},**kw)
        r = self.finish(verification={k:source("查过原文") for k in p["objective_checks"]})["receipt"]
        self.assertEqual(r["outcome"],"complete")
        self.assertFalse(r["collab_complete"])
        self.assertFalse(list(self.markers.iterdir()))

    def test_solo_invalid_ref_rejected(self):
        b = dict(self.base,solo_reason="user_solo",solo_basis="用户指定单方",
                 signals={"objectives":["review","verify"],"artifact_ref":"file:2"})
        self.call("prepare","--brief","-",body=b,code=2)

    def test_invalid_preference_blocks_assess_and_advance(self):
        self.reviewed()
        self.stage()
        prefs=self.cwd/".config/dualscholar/preferences.json"
        prefs.parent.mkdir(parents=True,exist_ok=True)
        prefs.write_text("{}")
        self.advance("重查",True,mode="challenge",code=2)
        opts = dict(expected="核实依据",next_brief=dict(self.base,stage="重查",mode="challenge"))
        self.assertEqual(self.assess("method_failed",**opts)["action"],"unresolved")
        prefs.write_text('{"model":"gemini-fixture"}')
        self.assertEqual(self.assess("method_failed",**opts)["action"],"reassign")
        self.assertEqual(self.advance("重查",True,mode="challenge")["need"],"dispute")

    def test_unqualified_same_name_keeps_both_gaps_on_seal(self):
        self.reviewed(checks=["误差"])
        self.stage(verification={"误差":dict(method="unresolved", evidence="缺甲")})
        self.dispatch(self.advance("乙", mode="relay", packet="乙报告", checks=["误差"]))
        self.record("2-gemini")
        self.stage(verification={"误差":dict(method="unresolved", evidence="缺乙")})
        self.dispatch(self.advance("补证", mode="relay", packet="补充表"))
        self.record("3-gemini")
        proof = {"误差":source("未说明补哪一项")}
        before = self.stage(verification=proof)["stage_receipt"]
        after = self.call("seal", self.run_dir)["receipt"]
        self.assertEqual(after["outcome"], "open")
        self.assertEqual([x["stage"] for x in after["pending_checks"]], [1, 2])
        self.assertEqual(after["open"], before["open"])
        self.assertEqual(len(after["open"]), 2)

    def test_explicit_stage_cannot_override_review_binding(self):
        self.paper("原论文", 1)
        self.dispatch(self.advance("另审", mode="relay", packet="另一份论文"))
        self.record("2-gemini")
        proof = dict(source("另稿检查"), resolves_stage=1)
        self.finish(code=2, decisions=["另稿检查"], verification={"objective:review":proof})
        result = self.finish(decisions=["另稿检查"], verification={"objective:review":source("另稿检查")})
        self.assertEqual(result["receipt"]["outcome"], "open")

    def test_solo_review_needs_actual_original(self):
        p = self.prepare(signals={"objective":"review"}, solo_reason="local_only",
                         solo_basis="仅限本地", share="local")
        self.assertEqual(p["objective_checks"], ["objective:review"])
        r = self.finish(verification={"objective:review":source("找不到原稿")})["receipt"]
        self.assertEqual(r["outcome"], "open")
        self.assertEqual(r["pending_checks"][0]["stage"], 1)
        self.assertFalse(list(self.markers.iterdir()))

    def test_resumed_older_followup_rechecked_before_dispatch(self):
        self.prepare(signals={"objective":"review","risk":"premise_disputed","artifact_ref":"user:packet"},
                     packet="论文结论", sources=["抽样表"])
        self.dispatch()
        for who in ("gpt", "gemini"):
            self.record("1-"+who)
        batch = self.call("follow", self.run_dir, "focus", "--to", "gemini", "--note", "-", body="核对样本")
        # Reconstruct a valid Alpha.3 preview whose follow-up repeated the draft.
        state_path = Path(self.run_dir) / "state.json"
        state = json.loads(state_path.read_text())
        state["version"] = state["policy_version"] = "1.4.1-alpha.3"
        job = state["jobs"][-1]
        spec = state_path.parent / job["id"] / "spec.md"
        spec.chmod(0o600)
        spec.write_text(spec.read_text().replace("核对样本", "论文结论"))
        spec.chmod(0o400)
        job["spec_hash"] = hashlib.sha256(spec.read_bytes()).hexdigest()
        state_path.write_text(json.dumps(state))
        error = self.dispatch(batch, code=2)
        self.assertIn("待审稿", str(error))
        self.assertEqual(len(list(self.markers.iterdir())), 2)
