"""V1.4 routing contracts and isolated end-to-end tests, with no provider calls."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from routes140 import requests, DRAFT, REVIEW, VERIFY
import test_v13 as base
from test_v13 import task, split, workflow, advisor
import abilities

PROOF = {"host_work":"核对三组数据来源", "decisions":["逐项核对，保留三个观测值"],
         "verification":{"数据":{"method":"source","evidence":"记录列有三组"}}}


class Routes(unittest.TestCase):
    def test_replays_on_both_hosts(self):
        cases = list(requests())
        self.assertEqual(len(cases), 48)
        for index, host, brief, need in cases:
            with self.subTest(index=index, host=host):
                a = advisor.advise(brief)
                self.assertEqual(a.get("need"), need, a)
                if need:
                    self.assertEqual(sum(a["estimated_by_family"].values()), a["estimated_calls"])
                    self.assertFalse(a["infeasible_reason"])
                    if index == 15:
                        self.assertEqual(a["lead"], "gemini")
                else:
                    self.assertTrue(a["infeasible_reason"])
                    self.assertEqual(a["estimated_calls"], 0)

    def test_profile_roles_and_scope(self):
        s = dict(DRAFT, role_needs={"author":["code"],"review":["cross_file"]})
        for host in workflow.AGENTS:
            self.assertEqual(workflow.plan(task(host=host,signals=s))["lead"],"gpt")
            self.assertEqual(workflow.plan(task(host=host,signals=s,lead="gemini"))["lead"],"gemini")
        s = dict(VERIFY,role_needs={"deduce":["precision"], "test":["cross_file"]})
        self.assertEqual(workflow.plan(task(signals=s,checks=["单位"]))["jobs"]["gpt"],"deduce")
        with self.assertRaises(ValueError):
            workflow.plan(task(signals=dict(DRAFT,role_needs={"author":["magic"]})))

    def test_exact_evaluated_pair(self):
        data = [dict(skill="precision",model=w+"-fixture",effort="high",tools=[],samples=3,
                     score=i,source="fixture",date="2026-12-31") for i,w in enumerate(workflow.AGENTS)]
        b = task(signals=dict(VERIFY,role_needs={"deduce":["precision"]}), checks=["单位"],
                 models={w:w+"-fixture" for w in workflow.AGENTS},efforts=dict.fromkeys(workflow.AGENTS,"high"))
        with patch.dict(abilities.PROFILE,observations=data):
            self.assertEqual(workflow.plan(b)["jobs"]["gemini"],"deduce")
            b["efforts"]["gemini"]="low"
            self.assertEqual(workflow.plan(b)["jobs"]["gpt"],"deduce")

    def test_neutral_work_items(self):
        s=dict(objective="create",interface="读取文本",role_needs={"first":["code"],"second":["materials"]},
               work_items=[{"output":"解析器","criteria":["输入检查"]},{"output":"测试表","criteria":["边界"]}])
        for host in workflow.AGENTS:
            p=workflow.plan(task(host=host,signals=s))
            self.assertEqual(p["outputs_by_family"],{"gpt":"解析器","gemini":"测试表"})
            self.assertEqual(p["lead"],host)
        with self.assertRaises(ValueError):
            workflow.plan(task(signals=s,share="files",files=["/private"]))

    def test_no_stale_or_missing_draft(self):
        for s in (dict(DRAFT,artifact_ref="user:packet"),dict(DRAFT,artifact_ref="stage:1-gpt"),
                  dict(DRAFT,objective="transform"),dict(DRAFT,purpose="用途")):
            self.assertTrue(advisor.advise(task(signals=s))["infeasible_reason"])
        self.assertTrue(advisor.advise(task(signals=DRAFT,packet="未绑定"))["infeasible_reason"])

    def test_limits_and_soft_preference(self):
        brief = task(signals=DRAFT,budget={"conserve":"gemini","by_family":{"gemini":1}})
        self.assertEqual(advisor.advise(brief)["lead"],"gpt")
        self.assertEqual(advisor.advise(dict(brief,lead="gemini"))["lead"],"gemini")
        self.assertEqual(advisor.advise(dict(brief,lead="gemini"))["max_calls"],1)
        for caps in ({"gemini":True},{"gemini":0},{"gemini":-1},{"x":1},[]):
            self.assertTrue(advisor.advise(dict(brief,budget={"by_family":caps}))["infeasible_reason"])
        r=advisor.advise(task(signals=split(),lead="gemini",budget={"by_family":{"gemini":1}}))
        self.assertIn("gemini",r["infeasible_reason"])


class Lifecycle(unittest.TestCase):
    setUp, call, prepare = base.Run.setUp, base.Run.call, base.Run.prepare
    dispatch, record, finish = base.Run.dispatch, base.Run.record, base.Run.finish
    advance, stage, both, proofs = base.Run.advance, base.Run.stage, base.Run.both, base.Run.proofs

    def bind(self):
        return self.call("bind-draft",self.run_dir)

    def test_local_review(self):
        p=self.prepare(signals=DRAFT,lead="gpt")
        self.assertTrue(p["awaiting_draft"])
        self.assertNotIn("confirm",p)
        self.assertEqual(self.call("recover",self.run_dir)["action"],"bind-draft")
        self.finish(code=2)
        self.call("bind-draft",self.run_dir,code=2)
        Path(p["draft_path"]).write_text("三组数据")
        bound=self.bind()
        self.call("bind-draft",self.run_dir,code=2)
        self.assertIn("三组数据",self.call("dispatch",self.run_dir)["jobs"][0]["spec"])
        self.assertFalse(list(self.markers.iterdir()))
        self.dispatch(bound)
        self.record("1-gemini")
        self.finish(code=2,**PROOF)
        self.finish(code=2,reviewed_sha256="previous",**PROOF)
        stamp=hashlib.sha256("三组数据".encode()).hexdigest()
        self.finish(code=2,reviewed_sha256=stamp,**dict(PROOF,verification={
            "数据":{"method":"test","passed":False,"evidence":"实测不符"}}))
        r=self.finish(reviewed_sha256=stamp,**PROOF)["receipt"]
        self.assertEqual((r["outcome"],r["reviewed_sha256"]),("complete",stamp))
        self.assertEqual(r["used_by_family"],{"gpt":0,"gemini":1})
        self.assertIn(stamp[:12],r["minutes"])

    def test_cancel_unbound(self):
        self.prepare(signals=DRAFT,lead="gpt")
        self.call("cancel",self.run_dir,"--reason","撤回")
        self.call("bind-draft",self.run_dir,code=2)
        r=self.finish("undecided",open=["已撤回"])["receipt"]
        self.assertEqual((r["outcome"],r["calls"]),("partial",0))

    def test_draft_delivery(self):
        target = str(self.cwd.resolve()/"final.txt")
        src = self.cwd.resolve()/"candidate.txt"
        src.write_text("三组数据")
        self.prepare(signals=DRAFT,lead="gemini",targets=[target])
        self.dispatch()
        stamp=self.record("1-gemini",content="三组数据")["draft_sha256"]
        args=("deliver",self.run_dir,"--target",target,"--input",str(src))
        self.call(*args,code=2)
        core=dict(PROOF,author="gemini",impact="核验",partner_work={"1-gemini":"撰写初稿"})
        args+=("--result","-")
        self.call(*args,body=core,code=2)
        core.update(reviewed_sha256=stamp)
        src.write_text("四组数据")
        self.call(*args,body=core,code=2)
        self.assertFalse(Path(target).exists())
        src.write_text("三组数据")
        digest=self.call(*args,body=core)["confirm"]
        self.call(*args,"--confirm",digest,body=core)
        self.assertEqual(Path(target).read_text(),src.read_text())
        core["delivery_checks"]={target:dict(method="open",passed=True,evidence="重读一致")}
        self.assertEqual(self.call("finish",self.run_dir,"--result","-",body=core)["receipt"]["outcome"],"complete")

    def test_rechecked_candidate(self):
        target = str(self.cwd.resolve()/"final.txt")
        src = self.cwd.resolve()/"revised.txt"
        src.write_text("核对过的三组数据")
        p=self.prepare(signals=DRAFT,lead="gpt",targets=[target])
        Path(p["draft_path"]).write_text("两组数据")
        bound=self.bind()
        self.dispatch(bound)
        self.record("1-gemini",content="原始材料有三组数据")
        key="candidate:"+hashlib.sha256(src.read_bytes()).hexdigest()
        core=dict(PROOF,author="gpt",impact="已核对",partner_work={"1-gemini":"指出数据组数"},
                  reviewed_sha256=bound["draft_sha256"],
                  verification={key:{"method":"source","evidence":"重读修订稿及原记录，均为三组"}})
        args=("deliver",self.run_dir,"--target",target,"--input",str(src),"--result","-")
        preview=self.call(*args,body=core)
        self.assertEqual(preview["sha256"],key.split(":")[1])
        self.call(*args,"--confirm",preview["confirm"],body=core)
        self.assertEqual(Path(target).read_bytes(),src.read_bytes())

    def test_old_state_recovery(self):
        self.prepare(mode="relay",packet="原文")
        path=Path(self.run_dir)/"state.json"
        state=json.loads(path.read_text())
        state.update(version="1.3.3",policy_version="1.3.3")
        for field in ("ability_hints","awaiting_draft","estimated_by_family"):
            state["plan"].pop(field)
        path.write_text(json.dumps(state))
        self.assertEqual(self.call("recover",self.run_dir)["jobs"][0]["action"],"preview")
        self.dispatch()
        self.record("1-gemini")
        self.assertEqual(self.finish(decisions=["保留"])["receipt"]["calls"],1)

    def test_stale_inputs(self):
        src=self.cwd/"lab.txt"
        src.write_text("三组")
        p=self.prepare(signals={"objective":"transform"},lead="gpt",share="files",files=[str(src)])
        draft=Path(p["draft_path"])
        draft.write_text("三组观测值")
        batch=self.bind()
        draft.write_text("两组")
        self.dispatch(batch,code=2)
        self.call("recover",self.run_dir,code=2)
        draft.write_text("三组观测值")
        src.write_text("改动")
        self.call("recover",self.run_dir,code=2)
        self.dispatch(batch,code=2)
        self.assertFalse(list(self.markers.iterdir()))

    def test_revision_needs_new_evidence(self):
        self.prepare(signals=DRAFT,lead="gemini")
        self.dispatch()
        old=self.record("1-gemini")["draft_sha256"]
        batch=self.call("follow",self.run_dir,"revise","--issue","fact","--note","-",body="核实原文数字")
        self.dispatch(batch)
        fresh=self.record("2-gemini",content="修订稿")["draft_sha256"]
        self.assertNotEqual(old,fresh)
        self.finish("gemini",code=2,reviewed_sha256=old,**PROOF)
        self.assertEqual(self.finish("gemini",reviewed_sha256=fresh,**PROOF)["receipt"]["calls"],2)

    def test_preview_has_no_side_effects(self):
        src=self.cwd/"paper"
        src.write_text("第一版")
        b=task(signals=dict(REVIEW,artifact_ref="file:1"),share="files",files=[str(src)])
        p=self.call("prepare","--brief","-","--preview-only",body=b)
        self.assertEqual(p["dispatches"],0)
        self.assertFalse((self.cwd/"work").exists())
        src.write_text("第二版")
        args=("prepare","--brief","-","--preview-id",p["preview_id"])
        self.call(*args,body=b,code=2)
        src.write_text("第一版")
        self.call(*args,body=dict(b,budget={"jobs":2}),code=2)
        self.assertIn("confirm",self.call(*args,body=b))
        self.assertFalse(list(self.markers.iterdir()))

    def test_cross_stage_family_limit(self):
        self.prepare(mode="relay",packet="原文",budget={"by_family":{"gemini":1}})
        self.dispatch()
        self.record("1-gemini")
        self.stage()
        self.advance("查因果",mode="challenge",code=2)
        self.assertEqual(len(list(self.markers.iterdir())),1)
        self.assertEqual(self.call("seal",self.run_dir)["receipt"]["used_by_family"]["gemini"],1)

    def test_merge_reservation_and_revision(self):
        self.both(lead="gemini",locked_lead=True,budget={"by_family":{"gemini":2}})
        self.call("follow",self.run_dir,"focus","--note","-",body="核对",code=2)
        batch=self.call("follow",self.run_dir,"merge","--note","-",body="核准合并")
        self.dispatch(batch)
        self.record("2-gemini")
        self.call("follow",self.run_dir,"revise","--issue","fact","--note","-",body="调整",code=2)
        r=self.finish("gemini",**self.proofs())["receipt"]
        self.assertEqual(r["used_by_family"],{"gemini":2,"gpt":1})
        self.assertEqual(r["calls"],3)

    def test_merge_then_revise(self):
        self.both(lead="gemini",locked_lead=True,budget={"by_family":{"gemini":3}})
        for index,role in enumerate(("merge","revise"),2):
            extra=("--issue","fact") if index==3 else ()
            batch=self.call("follow",self.run_dir,role,*extra,"--note","-",body="核对后整合")
            self.dispatch(batch)
            self.record(f"{index}-gemini")
        r=self.finish("gemini",**self.proofs())["receipt"]
        self.assertEqual((r["author"],r["calls"],r["used_by_family"]),("gemini",4,{"gemini":3,"gpt":1}))

    def test_preflight_and_unknown(self):
        self.prepare(signals=VERIFY,checks=["单位"],models={"gemini":"gemini-fixture"},efforts={"gemini":"unknown"})
        self.dispatch(code=2)
        self.assertFalse(list(self.markers.iterdir()))
        self.env["DS_CASE"]="unknown"
        self.prepare(mode="relay",packet="原稿",budget={"by_family":{"gemini":1}})
        self.dispatch(code=3)
        self.dispatch(code=2)
        self.assertEqual(self.call("status",self.run_dir)["used_by_family"]["gemini"],1)
