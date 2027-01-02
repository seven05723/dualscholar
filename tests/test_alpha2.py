"""Regression cases from the Alpha.1 offline review. Only the isolated CLI fixture runs."""
from pathlib import Path
import unittest
from unittest.mock import patch

import test_v141 as base
import test_v140
from test_v141 import abilities, advisor, task, workflow

STRICT = {"risk":"critical", "validation":{"偏差":"number"}}


class Decisions(unittest.TestCase):
    def test_decimal_threshold_and_soft_preference(self):
        candidates = {w:dict(requested_model=w+"-fixture",requested_effort="high")
                      for w in workflow.AGENTS}
        brief = task(signals={"objective":"create","role_needs":{"author":["deduction"]}},
                     budget={"conserve":"gemini"})
        for a,b in ((.82,.80),(.81,.79),(.80,.82)):
            rows = base.observations(3,0)
            rows[0]["score"],rows[1]["score"] = a,b
            with patch.dict(abilities.PROFILE,observations=rows):
                p = workflow.plan(brief,candidates=candidates)
                self.assertEqual(p["ability_hints"][0]["measurement_weight"],.075)
                self.assertEqual(p["lead"],"gpt")
        rows = base.observations(20,0)
        rows[1]["score"] = .9
        with patch.dict(abilities.PROFILE,observations=rows):
            self.assertEqual(workflow.plan(brief,candidates=candidates)["lead"],"gemini")

    def test_advice_covers_optional_calls(self):
        for budget, n in [({},4),({"jobs":3},3),({"by_family":{"gpt":1,"gemini":1}},2),
                          ({"by_family":{"gpt":2,"gemini":1}},3)]:
            b = base.verify(budget=budget)
            self.assertEqual(advisor.advise(b)["max_calls"],n)
        self.assertEqual(advisor.advise(task(mode="relay",packet="稿件"))["max_calls"],2)


class Runs(unittest.TestCase):
    setUp, call, prepare = base.OfflineLifecycle.setUp, base.OfflineLifecycle.call, base.OfflineLifecycle.prepare
    dispatch, record = base.OfflineLifecycle.dispatch, base.OfflineLifecycle.record
    stage, finish = base.OfflineLifecycle.stage, base.OfflineLifecycle.finish
    advance, assess = test_v140.Lifecycle.advance, base.OfflineLifecycle.assess

    def reviewed(self, **kw):
        self.prepare(mode="relay",packet="原文",**kw)
        self.dispatch()
        ack = 'DS-ACK {"source-1.txt":"第一行观测值"}\n' if kw.get("files") else ""
        self.record("1-gemini",content=ack+"核对原表")

    def test_strict_delivery_gate(self):
        target = self.cwd.resolve()/"final.txt"
        source = self.cwd.resolve()/"candidate.txt"
        source.write_text("核验结果")
        self.reviewed(targets=[str(target)],signals=STRICT,checks=["偏差"])
        args = ("deliver",self.run_dir,"--input",source,"--target",target)
        self.call(*args,code=2)
        bad = dict(method="calculation",observed=2,reference=1,unit="m",atol=.1,evidence="原表复算")
        core = dict(author="gpt",impact="核实数据",partner_work={"1-gemini":"复核偏差"},
                    decisions=["按原表取值"],verification={"偏差":bad})
        args += ("--result","-")
        self.call(*args,body=core,code=2)
        bad["observed"]=1
        stamp=self.call(*args,body=core)["confirm"]
        bad["observed"]=2
        self.call(*args,"--confirm",stamp,body=core,code=2)
        self.assertFalse(target.exists())
        bad["observed"]=1
        self.call(*args,"--confirm",stamp,body=core)
        core["delivery_checks"]={str(target):dict(method="open",passed=True,evidence="重读原表")}
        self.assertEqual(self.call("finish",self.run_dir,"--result","-",body=core)["receipt"]["outcome"],"complete")

    def test_stale_seal_advance_and_assess(self):
        src=self.cwd.resolve()/"original.txt"
        src.write_text("数据A")
        self.reviewed(share="files",files=[str(src)])
        self.stage()
        src.write_text("数据B")
        self.call("seal",self.run_dir,code=2)
        self.advance("对照",mode="relay",packet="复查",code=2)
        self.assertEqual(self.assess("sufficient")["action"],"unresolved")
        src.write_text("数据A")
        self.assertEqual(self.call("seal",self.run_dir)["receipt"]["outcome"],"complete")

    def test_changed_prior_source(self):
        src=self.cwd.resolve()/"original.txt"
        src.write_text("数据A")
        self.reviewed(share="files",files=[str(src)])
        self.stage()
        self.dispatch(self.advance("后续",mode="relay",packet="更新"))
        self.record("2-gemini")
        src.write_text("数据B")
        self.finish(code=2,decisions=["已查对"])

    def test_no_stale_report(self):
        self.reviewed()
        self.stage()
        import json
        job=json.loads((Path(self.run_dir)/"state.json").read_text())["jobs"][0]
        report=Path(job["report"])
        report.chmod(0o600)
        report.write_text("不同的回执")
        self.call("seal",self.run_dir,code=2)

    def test_schema_conflict_before_spending(self):
        self.reviewed(signals=STRICT,checks=["偏差"])
        self.stage(verification={"偏差":dict(method="unresolved",evidence="缺原表")})
        self.advance("查表",mode="relay",packet="原始表",signals={"validation":{"偏差":"source"}},
                     checks=["偏差"],code=2)
        self.assertEqual(len(list(self.markers.iterdir())),1)
        self.assertEqual(self.call("seal",self.run_dir)["receipt"]["outcome"],"open")

    def test_preview_rejects_unusable_target(self):
        self.reviewed()
        self.stage()
        brief=dict(self.base,stage="复算",mode="challenge",targets=["relative.txt"])
        r=self.assess("method_failed",expected="交叉核对",next_brief=brief)
        self.assertEqual(r["action"],"unresolved")

    def test_multiple_goals_need_separate_evidence(self):
        for packet, proof, status in [(False,False,"open"),(False,True,"open"),
                                     (True,False,"open"),(True,True,"complete")]:
            with self.subTest(packet=packet,proof=proof):
                markers=self.cwd/f"calls-{packet}-{proof}"
                markers.mkdir()
                self.env["DS_MARKERS"]=str(markers)
                signals={"objectives":["review","dispute"]}
                extra={}
                if packet:
                    signals["artifact_ref"]="user:packet"
                    extra["packet"]="原稿摘要"
                self.prepare(signals=signals,sources=["两组抽样方法不同"],checks=["可比性"],**extra)
                self.dispatch()
                for who in workflow.AGENTS:
                    self.record("1-"+who,content="两组不可比")
                checks={"可比性":dict(method="source",evidence="抽样方法不同"),
                        "objective:dispute":dict(method="source",evidence="两组条件不一致")}
                if proof:
                    checks["objective:review"]=dict(method="source",evidence="原稿第 2 行应修改")
                result=self.finish(host_work="检查组别",same_side_work={"1-gpt":"核对样本"},
                                   decisions=["两组不可比"],verification=checks)["receipt"]
                self.assertEqual(result["outcome"],status)
                if status=="open":
                    self.assertTrue(any("objective:review" in item for item in result["open"]))

    def test_estimate_covers_focus(self):
        preview=self.call("prepare","--brief","-","--preview-only",body=base.verify())
        self.prepare(**base.verify())
        self.dispatch()
        for who in workflow.AGENTS:
            self.record("1-"+who)
        self.assertEqual(self.assess("conflict",target="gemini",expected="查清单位")["action"],"focus")
        self.dispatch(self.call("follow",self.run_dir,"focus","--to","gemini","--note","-",body="查清单位"))
        self.assertGreaterEqual(preview["max_calls"],len(list(self.markers.iterdir())))

    def test_missing_review_requires_bound_supplement(self):
        self.prepare(signals={"objectives":["review","dispute"]},sources=["抽样不一致"])
        self.dispatch()
        for who in workflow.AGENTS:
            self.record("1-"+who)
        result=self.stage(host_work="核对组间差异",same_side_work={"1-gpt":"核对样本"},
                          verification={"objective:dispute":dict(method="source",evidence="两组抽样不同")})
        self.assertEqual(result["stage_receipt"]["outcome"],"open")
        p=self.advance("原稿复核", signals={"objective":"review","artifact_ref":"user:packet"},
                       packet="原稿第2行假设抽样相同")
        self.dispatch(p)
        self.record("2-gemini",content="第2行假设与抽样表不一致")
        final=self.finish(decisions=["删除抽样相同的假设"],
                          verification={"objective:review":dict(method="source",evidence="第2行对照记录")})
        self.assertEqual(final["receipt"]["outcome"],"complete")

    def test_changed_original_between_preview_and_confirmation(self):
        folder=self.cwd.resolve()
        src, target, artifact=folder/"input.txt",folder/"final.txt",folder/"candidate.txt"
        src.write_text("第一组")
        artifact.write_text("候选稿")
        self.reviewed(share="files",files=[str(src)],targets=[str(target)])
        args=("deliver",self.run_dir,"--input",artifact,"--target",target,"--result","-")
        core=dict(author="gpt",decisions=["采用复核意见"],impact="逐项核查",
                  partner_work={"1-gemini":"第一组原文"})
        stamp=self.call(*args,body=core)["confirm"]
        src.write_text("第二组")
        self.call(*args,"--confirm",stamp,body=core,code=2)
        self.assertFalse(target.exists())
