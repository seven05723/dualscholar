"""V1.3 contracts. Each replay pairs an original request with coordinator annotations."""
import json
from pathlib import Path
import unittest

import test_v12 as baseline
from test_v12 import task, advisor, workflow


def split(**more):
    return dict({"objective":"create", "interface":"CSV，返回整数，空输入报错",
                 "parts":{"gpt":{"output":"解析实现", "criteria":["严格字段"], "files":[]},
                          "gemini":{"output":"边界用例", "criteria":["覆盖空表"], "files":[]}}}, **more)


REVIEW = {"objective":"review", "artifact_ref":"user:packet"}
UPSTREAM = {"upstream":"接口约定", "purpose":"供实现和测试共用"}


class Routes(unittest.TestCase):
    def test_replays(self):
        cases = [
            ("从零设计一个新 Skill，比较几种可行架构", {"objective":"compare"}, "alternatives",
             {"checks":["体验","成本","维护性","扩展","失败风险"]}),
            ("按已定接口实现数据解析，同时准备边界测试", split(), "split", {}),
            ("接口尚未确定，先设计再编码", UPSTREAM, "handoff", {}),
            ("从多页报告提取参数，按原文复现计算", {"upstream":"参数、单位与页码","purpose":"复算"}, "handoff", {}),
            ("用两种方法核算一个积分", {"objective":"verify"}, "independent-check", {"checks":["无量纲，误差 1e-6"]}),
            ("实验结果变化是否由单一因素造成", {"objective":"dispute"}, "dispute", {}),
            ("给你现成报告，只查错误", REVIEW, "review", {"packet":"报告原文"}),
            ("沿用旧稿的数据，重新设计整套论证", dict(UPSTREAM, objective="transform"), "handoff", {"sources":["旧稿数据"]}),
            ("检查报告，未提供原稿", {"objective":"review"}, None, {})]
        for host in workflow.AGENTS:
            for goal, s, need, extra in cases:
                with self.subTest(host=host, goal=goal):
                    b = task(host=host, goal=goal, signals=s, **extra)
                    a = advisor.advise(b)
                    if need:
                        self.assertEqual(a.get("need"), need, a)
                        self.assertIn("预计", a["opening_line"])
                        self.assertEqual(workflow.plan(b)["jobs"], a["jobs"])
                    else:
                        self.assertTrue(a["infeasible_reason"])
                        with self.assertRaises(ValueError):
                            workflow.plan(b)

    def test_no_default_or_forged_review(self):
        for opts in ({}, {"packet":"稿"}, {"need":"review","packet":"旧稿",
                     "signals":dict(REVIEW, objective="transform")}, {"signals":{"kind":"planning"}},
                     {"mode":"relay","need":"review"}, {"signals":{"objective":"review","artifact_ref":"file:1"}}):
            self.assertTrue(advisor.advise(task(**opts))["infeasible_reason"])
            with self.assertRaises(ValueError):
                workflow.plan(task(**opts))

    def test_split_invalid(self):
        for patch in ({"output":"解析实现"}, {"depends_on":["gpt"]}, {"files":[1]},
                      {"criteria":[]}, {"output":"复核另一方答案"}, {"sources":["/dualscholar"]}):
            s = split()
            s["parts"]["gemini"].update(patch)
            with self.assertRaises(ValueError):
                workflow.plan(task(mode="parallel", need="split", signals=s))
        for s in (split(interface=""), split(parts={}), split(interface=None)):
            with self.assertRaises(ValueError):
                workflow.plan(task(signals=s))


class Run(unittest.TestCase):
    setUp = baseline.Integration.setUp
    call = baseline.Integration.call
    prepare = baseline.Integration.prepare
    dispatch = baseline.Integration.dispatch
    record = baseline.Integration.record
    stage = baseline.Integration.stage
    advance = baseline.Integration.advance
    finish = baseline.Integration.finish

    def test_scope(self):
        s = split()
        files = []
        for i, who in enumerate(workflow.AGENTS, 1):
            p = self.cwd / (who + ".md")
            p.write_text(who)
            files.append(str(p))
            s["parts"][who].update(files=[i], sources=[who+"-only"])
        self.prepare(share="files", files=files, signals=s)
        for j in self.call("status", self.run_dir, "--preview")["jobs"]:
            who = j["who"]
            self.assertIn(who+"-only", j["spec"])
            self.assertNotIn(workflow.partner(who)+"-only", j["spec"])
            self.assertEqual((Path(self.run_dir)/j["id"]/"source-1.md").read_text(), who)
            self.assertEqual(j["materials"], ["source-1.md"])

    def proofs(self, method="test"):
        return dict(decisions=["保留两份成果，接口相符"], verification={
            "1-gpt":{"method":"source","evidence":"实现符合接口"},
            "1-gemini":{"method":"source","evidence":"设计了空表测试"},
            "integration":{"method":method,"evidence":"核对空输入行为"}})

    def both(self, **options):
        self.prepare(**dict({"signals":split()}, **options))
        self.dispatch()
        for who in workflow.AGENTS:
            self.record("1-"+who)

    def test_both_hosts_and_early_seal(self):
        self.env["DS_CASE"] = "barrier"
        for host in workflow.AGENTS:
            self.both(host=host)
            self.finish(host, code=2)
            self.finish(workflow.partner(host), changed_author="切换", code=2, **self.proofs())
            self.stage(host, **self.proofs())
            r = self.call("seal", self.run_dir)["receipt"]
            self.assertEqual((r["outcome"],r["calls"]), ("complete",2))
            self.assertEqual(r["partner_work"][0]["who"], workflow.partner(host))
            self.assertEqual(len(r["outputs"]), 2)
            for marker in self.markers.iterdir():
                marker.unlink()

    def test_unrun_not_complete(self):
        self.both(signals=split(kind="code"))
        self.finish(code=2, **self.proofs("source"))
        failed = self.proofs()
        failed["verification"]["integration"]["passed"] = False
        self.finish(code=2, **failed)
        self.assertEqual(self.finish(**self.proofs("unresolved"))["receipt"]["outcome"],"open")

    def test_remote_merge_and_budget(self):
        b = task(signals=split(), lead="gemini", locked_lead=True, budget={"jobs":2})
        self.assertTrue(advisor.advise(b)["infeasible_reason"])
        b["budget"]["jobs"] = 3
        self.assertEqual(advisor.advise(b)["estimated_calls"], 3)
        self.both(**b)
        self.finish("gemini", code=2, **self.proofs())
        self.call("follow",self.run_dir,"focus","--note","-",body="问题",code=2)
        self.call("follow",self.run_dir,"merge","--to","gpt","--note","-",body="合并",code=2)
        step = self.call("follow",self.run_dir,"merge","--note","-",body="核准输入与测试结果")
        spec = self.call("status",self.run_dir,"--preview")["jobs"][-1]["spec"]
        self.assertNotIn("本路仅交付",spec)
        self.assertIn("核准输入与测试结果",spec)
        self.dispatch(step)
        self.record("2-gemini")
        r = self.finish("gemini", **self.proofs())["receipt"]
        self.assertEqual((r["calls"],r["outcome"]), (3,"complete"))

    def test_real_file_artifact(self):
        p = self.cwd.resolve()/"original.md"
        b = task(signals={"objective":"review","artifact_ref":"file:1"}, share="files",files=[str(p)])
        for value in (None,""):
            if value is not None:
                p.write_text(value)
            self.call("prepare","--brief","-",body=b,code=2)
        p.write_text("原文")
        self.prepare(**b)
        spec = self.call("status",self.run_dir,"--preview")["jobs"][0]["spec"]
        self.assertIn("source-1.md",spec)
        self.assertNotIn(str(p),spec)

    def test_prior_artifact(self):
        opts = dict(signals={"objective":"review","artifact_ref":"stage:1-gemini"},packet="成品")
        self.call("prepare","--brief","-",body=task(**opts),code=2)
        self.prepare(signals=UPSTREAM)
        self.dispatch()
        self.record("1-gemini", "成品")
        self.stage()
        self.advance("核验",code=2,**dict(opts, packet="偷换版本"))
        self.assertEqual(self.advance("核验",**opts)["need"],"review")

    def test_legacy_12_unchanged(self):
        self.prepare(signals=UPSTREAM)
        path = Path(self.run_dir)/"state.json"
        state = json.loads(path.read_text())
        state.pop("policy_version")
        state["version"] = "1.2.0"
        path.write_text(json.dumps(state))
        self.dispatch()
        self.record("1-gemini")
        self.finish(partner_work={},code=2)
        self.stage()
        self.advance("互补",signals=split(),code=2)
        p = self.advance("按旧策略定稿", packet="前序稿")
        self.assertEqual(p["need"],"review")
        self.assertEqual(json.loads(path.read_text())["policy_version"],"1.2.0")
        self.dispatch(p)
        self.record("2-gemini")
        self.assertEqual(self.finish(decisions=["旧策略复核"])["receipt"]["outcome"], "complete")

    def test_interrupted(self):
        self.env["DS_CASE"] = "unknown"
        self.prepare(signals=split())
        self.dispatch(code=3)
        self.dispatch(code=2)
        self.record("1-gpt")
        self.finish(code=2,**self.proofs())
        self.assertEqual(self.call("status",self.run_dir)["used"],2)

    def test_failed_retain_work(self):
        self.env["DS_CASE"] = "failed"
        self.prepare(signals=split(),lead="gpt",locked_lead=True)
        self.dispatch(code=3)
        self.record("1-gpt")
        self.stage()
        self.advance("补缺",True,mode="relay",need="handoff",code=2)
        self.advance("补缺",True,signals=dict(UPSTREAM,upstream="解析实现"),lead="gpt",locked_lead=True,code=2)
        self.env.pop("DS_CASE")
        p = self.advance("补缺",True,signals=UPSTREAM,lead="gpt",locked_lead=True)
        self.assertEqual(p["transition"]["retained"],["解析实现"])
        self.dispatch(p)
        self.record("2-gemini")
        r = self.finish()["receipt"]
        self.assertEqual((r["outcome"], r["calls"]), ("partial",3))
        self.assertIn("边界用例",str(r["open"]))

    def test_budget_persists(self):
        self.prepare(signals=UPSTREAM,budget={"jobs":2})
        self.dispatch()
        self.record("1-gemini")
        self.stage()
        self.advance("并行",signals=split(), code=2)
        self.assertEqual(self.call("seal",self.run_dir)["receipt"]["calls"],1)

    def test_no_broadcast_or_writer_pair(self):
        s = split()
        for v in s["parts"].values():
            v["files"] = [1]
        with self.assertRaises(ValueError):
            workflow.plan(task(signals=s, files=["a"],share="files"))
        with self.assertRaises(ValueError):
            workflow.plan(task(signals=split(), resources={who:baseline.old.tools("scratch") for who in workflow.AGENTS}))

    def test_later_authorization_and_ack(self):
        s = split()
        p = self.cwd.resolve()/"private.md"
        p.write_text("仅 GPT")
        s["parts"]["gpt"]["files"]=[1]
        opts = dict(share="files",files=[str(p)])
        self.prepare(signals=s, **opts)
        self.dispatch()
        self.record("1-gpt",code=2)
        self.record("1-gpt",'DS-ACK {"source-1.md":"已读首行仅 GPT"}\n结果')
        self.record("1-gemini")
        self.stage(**self.proofs())
        self.advance("交接",signals=UPSTREAM,**opts,code=2)
        p = self.advance("交接",signals=UPSTREAM)
        self.assertEqual(p["jobs"][0]["id"],"2-gemini")

    def test_file_integrity_per_route(self):
        p = self.cwd.resolve()/"input.md"
        p.write_text("原始文件")
        s = split()
        s["parts"]["gemini"]["files"]=[1]
        self.prepare(signals=s,share="files",files=[str(p)])
        copy = Path(self.run_dir)/"1-gemini"/"source-1.md"
        copy.chmod(0o600)
        copy.write_text("改动")
        self.dispatch(code=2)
        self.assertFalse(list(self.markers.iterdir()))

    def test_delivery_pins_integration(self):
        target = str(self.cwd.resolve()/"final.txt")
        src = self.cwd.resolve()/"candidate.txt"
        src.write_text("核准版本")
        self.both(targets=[target])
        args = ("deliver",self.run_dir,"--target",target,"--input",str(src))
        self.call(*args,code=2)
        args += ("--result","-")
        core = dict(self.proofs(),author="gpt",impact="核验",partner_work={"1-gemini":"空表测试"})
        self.call(*args,body=dict(core,verification={}),code=2)
        preview = self.call(*args,body=core)
        self.call(*args,"--confirm",preview["confirm"],body=core)
        self.assertEqual(Path(target).read_text(),"核准版本")
        core["delivery_checks"]={target:dict(method="open",passed=True,evidence="已重读")}
        self.call("finish",self.run_dir,"--result","-",body=dict(core,impact="更换证据"),code=2)
        self.assertEqual(self.call("finish",self.run_dir,"--result","-",body=core)["receipt"]["outcome"],"complete")

    def test_inherited_model_mismatch(self):
        self.env["DS_CASE"]="effort-changed"
        self.prepare(signals=split(),models={"gemini":"gemini-fixture"}, efforts={"gemini":"high"})
        self.dispatch(code=3)
        self.record("1-gpt")
        self.record("1-gemini",code=2)
        self.finish(code=2,**self.proofs())

    def test_five_calls_leave_only_one(self):
        self.prepare(signals=UPSTREAM, budget={"jobs":6},lead="gpt",locked_lead=True)
        step = self.initial
        for i in range(1,6):
            self.dispatch(step)
            self.record(str(i)+"-gemini")
            self.stage()
            if i < 5:
                step = self.advance("取证"+str(i),signals=dict(UPSTREAM,upstream="参数表"+str(i)),
                                    lead="gpt",locked_lead=True)
        self.advance("分路",signals=split(),lead="gpt",locked_lead=True,code=2)
        self.assertEqual(self.call("seal",self.run_dir)["receipt"]["calls"],5)

    def test_handoff_to_split(self):
        self.prepare(signals=UPSTREAM,lead="gpt",locked_lead=True)
        self.dispatch()
        self.record("1-gemini")
        self.stage()
        step = self.advance("开发",signals=split(),lead="gpt",locked_lead=True)
        self.assertEqual(step["transition"]["additional_calls"],2)
        self.dispatch(step)
        self.record("2-gpt")
        self.record("2-gemini")
        proof = self.proofs()
        proof["verification"] = {k.replace("1-","2-"):v for k,v in proof["verification"].items()}
        r = self.finish(**proof)["receipt"]
        self.assertEqual((r["outcome"],r["calls"]),("complete",3))
