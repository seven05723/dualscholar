"""Alpha contracts. Simulated measurements and Orca selections only."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_v140 import task, workflow, abilities, advisor
import test_v140 as previous
import adaptive
import identity
import selection
import session


def observations(n, gap):
    return [dict(skill="deduction", model=who+"-fixture", effort="high", tools=[],
                 samples=n, score=gap if who=="gpt" else 0, source="simulation", date="2026-12-31")
            for who in workflow.AGENTS]


def verify(**extra):
    return task(signals={"objective":"verify", "role_needs":{"deduce":["deduction"]}},
                checks=["推导"], **extra)


class Ranking(unittest.TestCase):
    def test_noise(self):
        b = verify(models={w:w+"-fixture" for w in workflow.AGENTS},
                   efforts=dict.fromkeys(workflow.AGENTS, "high"))
        b["signals"]["role_needs"] = {"deduce":["synthesis","deduction","materials"],
                                      "test":["calculation","precision","testing"]}
        rows = observations(1, .001)
        rows[0]["score"], rows[1]["score"] = .801, .800
        with patch.dict(abilities.PROFILE, observations=rows):
            self.assertEqual(workflow.plan(b)["jobs"]["gemini"], "deduce")

    def test_selection_before_ranking(self):
        for host in workflow.AGENTS:
            other = workflow.partner(host)
            current = {"model":host+"-fixture", "effort":"high"}
            saved = {"model":other+"-fixture", "effort":"high"}
            with patch.dict(abilities.PROFILE, observations=observations(20, .6)), \
                    patch.object(identity, "window_choice", return_value=current), \
                    patch.object(session, "window_choice", return_value=current), \
                    patch.object(selection, "read_defaults", return_value=saved), \
                    tempfile.TemporaryDirectory() as root:
                p = session.prepare(verify(host=host), root, owner="mock", preview_only=True)
                self.assertEqual(p["jobs"]["gpt"], "deduce")
                self.assertEqual(p["dispatches"], 0)
                changed = verify(host=host, models={other:other+"-fixture"})
                q = session.prepare(changed, root, owner="mock", preview_only=True)
                self.assertEqual(q["jobs"]["gemini"], "deduce")
                self.assertIsNone(q["selections"][other]["requested_effort"])


class Routes(unittest.TestCase):
    def test_review_with_causal_dispute(self):
        for host in workflow.AGENTS:
            b = task(host=host, signals={"objective":"review","risk":"premise_disputed",
                     "artifact_ref":"user:packet"}, packet="审稿意见", sources=["原始观察记录"])
            self.assertEqual(workflow.plan(b)["route"], "challenge")
            self.assertEqual(workflow.plan(dict(b,mode="relay"))["route"], "relay")

    def test_multiple_goals_both_hosts(self):
        # Paired human annotations, not a benchmark of natural-language extraction.
        cases = [
            ("检查原文能否支持因果判断", ["review","dispute"], "dispute"),
            ("查因果并核对原文", ["dispute","review"], "dispute"),
            ("复核论文并独立复算", ["review","verify"], "independent-check"),
            ("对照多个方案并检验推导", ["compare","verify"], "independent-check"),
            ("比较多套研究方案", ["compare"], "alternatives"),
            ("关键假设争议下独立复算", ["verify","dispute"], "dispute"),
            ("写研究方案后审稿", ["create","review"], "draft-review"),
            ("审查改写后的初稿", ["review","transform"], "draft-review"),
            ("撰写论文方案", ["create"], "draft-review"),
            ("根据资料改写摘要", ["transform"], "draft-review"),
        ]
        for host in workflow.AGENTS:
            for text, goals, need in cases:
                with self.subTest(host=host, goal=text):
                    p = workflow.plan(task(host=host, goal=text, signals={"objectives":goals},
                                           checks=["假设"], sources=["原始材料"]))
                    self.assertEqual((p["need"],p["objectives"]), (need,goals))

    def test_packet_not_shared(self):
        b = task(signals={"objective":"review","objectives":["dispute"],"artifact_ref":"user:packet"},
                 packet="未公开原稿")
        with self.assertRaises(ValueError):
            workflow.plan(b)
        b["sources"] = ["中性记录"]
        p = workflow.plan(b)
        for role in p["jobs"].values():
            self.assertNotIn(b["packet"],workflow.spec(b,role,[]))
        b["signals"]["artifact_ref"] = "stage:1-gpt"
        with self.assertRaises(ValueError):
            workflow.plan(b)

    def test_depth_contract(self):
        for difficulty, level in (("simple","light"),("normal","standard"),("complex","deep")):
            b = task(signals={"objective":"create","difficulty":difficulty})
            p = workflow.plan(b)
            self.assertEqual(p["depth"],level)
            self.assertIn(p["decision"]["guidance"], workflow.spec(b,"author",[]))
        for extra in ({"risk":"critical"}, {"depth":"light","difficulty":"complex"},
                      {"depth":"unknown"}, {"objectives":["unknown"]}, {"validation":{"x":"source"}}):
            self.assertTrue(advisor.advise(task(signals=dict(extra,objective="create")))["infeasible_reason"])

    def test_scoring_limits(self):
        b = verify(models={w:w+"-fixture" for w in workflow.AGENTS},
                   efforts=dict.fromkeys(workflow.AGENTS, "high"))
        for n, gap, reason in ((1,1,"small_sample"),(100,.001,"small_gap"),(8,.5,"paired")):
            with patch.dict(abilities.PROFILE,observations=observations(n,gap)):
                p = workflow.plan(b)
                self.assertEqual(p["ability_hints"][0]["reason"], reason)
                self.assertEqual(p["jobs"]["gpt"]=="deduce",reason=="paired")
                self.assertEqual(workflow.plan(dict(b,deducer="gemini"))["jobs"]["gemini"],"deduce")
        for key, value in (("source","unrelated"),("model","another"),("tools",["extra"])):
            rows = observations(100,.8)
            rows[0][key] = value
            with patch.dict(abilities.PROFILE,observations=rows):
                self.assertEqual(workflow.plan(b)["ability_hints"][0]["basis"],"prior")


class Evidence(unittest.TestCase):
    def test_typed_evidence(self):
        for kind, data, invalid in [
            ("number",dict(observed=1.2,reference=1.21,atol=.02,unit="m"),
             [{"observed":1.5},{"atol":-1},{"unit":""},{"reference":True},{"atol":float("inf")}]),
            ("units",dict(actual_dim={"L":1,"T":-1},expected_dim={"L":1,"T":-1}),
             [{"actual_dim":{"L":1}},{"actual_dim":{"L":True,"T":-1}},{"expected_dim":{"X":1}}]),
            ("test",dict(command="python3 -m unittest",result="OK",passed=True),
             [{"passed":False},{"result":""},{"command":""}]),
            ("source",dict(locator="第 4 页",excerpt="测量用时 1 秒"),[{"locator":""},{"excerpt":""}])
        ]:
            entry = dict(data, method=adaptive.TYPES[kind], evidence="复查记录")
            adaptive.validate(kind,entry,kind)
            for bad in invalid:
                with self.assertRaises(ValueError):
                    adaptive.validate(kind,dict(entry,**bad),kind)


class OfflineLifecycle(unittest.TestCase):
    setUp, call, prepare = previous.Lifecycle.setUp, previous.Lifecycle.call, previous.Lifecycle.prepare
    dispatch, record = previous.Lifecycle.dispatch, previous.Lifecycle.record
    stage, finish = previous.Lifecycle.stage, previous.Lifecycle.finish
    both, bind = previous.Lifecycle.both, previous.Lifecycle.bind

    def assess(self,event,code=0,**extra):
        path = Path(self.run_dir)/"state.json"
        before = path.read_bytes(), sorted(self.markers.iterdir())
        result = self.call("assess",self.run_dir,"--feedback","-",code=code,body=dict(extra,event=event))
        self.assertEqual(before,(path.read_bytes(),sorted(self.markers.iterdir())))
        if not code:
            self.assertEqual(result["dispatches"],0)
        return result

    def test_wait_and_budget(self):
        self.prepare(mode="relay",packet="原稿",budget={"by_family":{"gemini":1}})
        self.assertEqual(self.assess("sufficient")["action"],"pending")
        self.dispatch()
        self.assertEqual(self.assess("sufficient")["action"],"recover")
        self.record("1-gemini")
        self.assertEqual(self.assess("conflict",expected="独立核对脚注",target="gemini")["action"],"unresolved")
        self.assertEqual(self.assess("sufficient")["action"],"verify")
        self.assertEqual(self.assess("missing_data")["action"],"unresolved")

    def test_merge_before_revision(self):
        self.both(lead="gemini",locked_lead=True,budget={"by_family":{"gemini":3}})
        opts = dict(expected="更正事实",issue="fact",target="gemini")
        self.assertEqual(self.assess("correction",**opts)["action"],"merge")
        self.dispatch(self.call("follow",self.run_dir,"merge","--note","-",body="合并"))
        self.record("2-gemini")
        self.assertEqual(self.assess("correction",**opts)["action"],"revise")
        opts["target"]="gpt"
        self.assertEqual(self.assess("correction",**opts)["action"],"unresolved")

    def test_focus_once(self):
        self.prepare(mode="relay",packet="原稿")
        self.dispatch()
        self.record("1-gemini")
        self.assertEqual(self.assess("conflict",target="gemini")["action"],"unresolved")
        opts = dict(expected="从原表查找样本量",target="gemini")
        self.assertEqual(self.assess("conflict",**opts)["action"],"focus")
        self.dispatch(self.call("follow",self.run_dir,"focus","--note","-",body=opts["expected"]))
        self.record("2-gemini")
        self.assertEqual(self.assess("conflict",**opts)["action"],"unresolved")

    def test_reassign(self):
        self.prepare(mode="relay",packet="原稿",budget={"jobs":3})
        self.dispatch()
        self.record("1-gemini")
        opts = dict(expected="改用两路独立核对假设")
        self.assertEqual(self.assess("method_failed",**opts)["action"],"finish_stage")
        self.stage()
        fresh = dict(self.base,stage="新假设",mode="challenge")
        self.assertEqual(self.assess("method_failed",next_brief=fresh,**opts)["action"],"reassign")
        fresh["budget"]={"jobs":10}
        self.assertEqual(self.assess("method_failed",next_brief=fresh,**opts)["action"],"unresolved")

    def test_strict_closure(self):
        p=self.prepare(mode="relay",packet="原稿",checks=["误差"],
                       signals={"risk":"critical","validation":{"误差":"number"}})
        self.assertEqual(p["depth"],"strict")
        self.dispatch()
        self.record("1-gemini")
        opts = dict(decisions=["有实测"],verification={"误差":{"method":"calculation","evidence":"一致"}})
        self.finish(code=2,**opts)
        opts["verification"]["误差"]["method"]="unresolved"
        self.assertEqual(self.finish(**opts)["receipt"]["outcome"],"open")

    def test_scope_and_stale_draft(self):
        p = self.prepare(signals={"objective":"create"},lead="gpt")
        path=Path(p["draft_path"])
        path.write_text("本轮草稿")
        bound=self.bind()
        self.dispatch(bound)
        self.record("1-gemini")
        checks={k:dict(method="source",evidence="原表第 2 行") for k in "abcd"}
        r=self.stage(host_work="对照原稿及表格",reviewed_sha256=bound["draft_sha256"],verification=checks)["stage_receipt"]
        opts=dict(review_key=r["review_key"],changed=["a"],dependencies={"a":[],"b":["a"],"c":["b"],"d":[]})
        self.assertEqual(self.assess("review_scope",**opts)["reference_only"],["d"])
        self.assess("review_scope",code=2,**dict(opts,review_key="stale"))
        path.write_text("修改后的草稿")
        self.assess("review_scope",code=2,**opts)

    def test_critical_cannot_be_cleared_by_generic_record(self):
        self.prepare(mode="relay",packet="原稿",stage="初读",checks=["误差"],
                     signals={"risk":"critical","validation":{"误差":"number"}})
        self.dispatch()
        self.record("1-gemini")
        self.stage(verification={"误差":{"method":"unresolved","evidence":"须核对原表"}})
        batch=previous.Lifecycle.advance(self, "补充证据",mode="relay",packet="数据表")
        self.dispatch(batch)
        self.record("2-gemini")
        record=dict(method="calculation",evidence="独立重算")
        opts=dict(decisions=["按原表复算"],verification={"误差":record})
        self.finish(code=2,**opts)
        record.update(observed=.11,reference=.10,atol=.01,unit="m")
        self.assertEqual(self.finish(**opts)["receipt"]["outcome"],"complete")

    def test_stale_source(self):
        path = self.cwd/"observations.txt"
        path.write_text("两组")
        self.prepare(mode="relay",packet="旧稿",share="files",files=[str(path)])
        self.dispatch()
        self.record("1-gemini",content='DS-ACK {"source-1.txt":"首行两组"}\n核实完成')
        r=self.stage(verification={"a":dict(method="source",evidence="原表标题")})["stage_receipt"]
        opts=dict(review_key=r["review_key"],changed=[],dependencies={"a":[]})
        self.assertEqual(self.assess("review_scope",**opts)["reference_only"],["a"])
        path.write_text("三组")
        self.assess("review_scope",code=2,**opts)

    def test_unknown_status(self):
        self.env["DS_CASE"]="unknown"
        self.prepare(mode="relay",packet="原稿")
        self.dispatch(code=3)
        self.assertEqual(self.assess("method_failed",expected="改用另一种方法")["action"],"recover")

    def test_relay_window_drift(self):
        p = self.prepare(signals={"objective":"create","role_needs":{"author":["synthesis"]}})
        self.assertEqual(p["lead"],"gemini")
        self.assertEqual(p["decision"]["candidates"]["gpt"]["selection_source"],"window")
        self.env["DS_WINDOW"]="gpt-changed"
        self.dispatch(code=2)
        self.assertFalse(list(self.markers.iterdir()))
