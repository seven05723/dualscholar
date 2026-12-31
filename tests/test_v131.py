"""User-facing division summaries, without leaking coordinator notes to workers."""
import json
from pathlib import Path
import unittest

import test_v13 as old
from test_v12 import advisor, task, workflow

ACTIONS = {"gpt":"将七个板块改写成纯中文书面稿并核对统计口径",
           "gemini":"按黑白学术样式排版成 Word 并检查分页"}


class Opening(unittest.TestCase):
    def test_word_handoff_both_directions(self):
        for host in ("gpt", "gemini"):
            b = task(host=host, goal="交付导师用的七板块论文答复",
                     lead="gemini", signals=dict(upstream="纯中文书面稿", purpose="交付 Word", actions=ACTIONS))
            if host == "gpt":
                b["packet"] = "核准正文"
            a = advisor.advise(b)
            line = workflow.plan(b)["opening_line"]
            self.assertEqual(a["opening_line"], line)
            self.assertEqual(line, "【Auto → Relay · 分工接力】GPT " + ACTIONS["gpt"] +
                             "，Gemini " + ACTIONS["gemini"] + "（预计派发 1 次）。")
            self.assertNotIn("核准正文", line)

    def test_no_generic_or_broken_pair(self):
        for bad in ({}, {"gpt":"核算积分数值"}, dict(ACTIONS, gemini="主创交稿"),
                    dict(ACTIONS,gpt="负责整理证据"),dict(ACTIONS,gemini="改写\x01文字"),
                    dict(ACTIONS,gpt="/dualscholar"),dict(ACTIONS,gpt="。")):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    workflow.plan(task(mode="parallel", signals={"actions":bad}))

    def test_legacy_brief_still_uses_content(self):
        for opts, key in [({"mode":"challenge"}, "升力下降"),
                          ({"mode":"parallel"}, "升力下降"),
                          ({"signals":{"objective":"verify"},"checks":["容差"]}, "升力下降"),
                          ({"signals":old.REVIEW,"packet":"不展示草稿"}, "升力下降"),
                          ({"signals":old.UPSTREAM}, "接口约定"),
                          ({"signals":old.split()}, "边界用例")]:
            line = workflow.plan(task(goal="升力下降的成因", **opts))["opening_line"]
            self.assertIn(key, line)
            self.assertIn("GPT ", line)
            self.assertIn("Gemini ", line)
            self.assertNotIn("不展示草稿", line)
            self.assertEqual(line.count("。"), 1)

    def test_blocked_and_solo(self):
        b = task(mode="challenge", share="local", signals={"actions":ACTIONS})
        line = workflow.plan(b)["opening_line"]
        self.assertNotIn("GPT",line)
        self.assertIn("0 次",line)
        line = workflow.plan(task(solo_reason="user_solo",solo_basis="用户要求本地整理"))["opening_line"]
        self.assertNotIn("Gemini",line)
        self.assertIn("用户要求本地整理",line)


class Cli(unittest.TestCase):
    setUp = old.Run.setUp
    call = old.Run.call
    prepare = old.Run.prepare
    dispatch = old.Run.dispatch
    record = old.Run.record
    stage = old.Run.stage
    advance = old.Run.advance

    def test_display_notes_are_private(self):
        b = self.prepare(mode="challenge",signals={"actions":{
            "gpt":"核对对照组的温度变化","gemini":"分析传感器偏移是否影响归因"}})
        view = self.call("status", self.run_dir, "--preview")
        self.assertEqual(b["opening_line"], view["opening_line"])
        self.assertIn("传感器", view["opening_line"])
        for j in view["jobs"]:
            self.assertNotIn("传感器", j["spec"])
            self.assertNotIn("温度变化",j["spec"])

    def test_resume_130(self):
        self.prepare(signals=old.UPSTREAM)
        path = Path(self.run_dir)/"state.json"
        snap = json.loads(path.read_text())
        snap.update(version="1.3.0",policy_version="1.3.0")
        path.write_text(json.dumps(snap))
        self.dispatch()
        self.record("1-gemini")
        self.call("finish",self.run_dir,"--stage","--result","-", code=2,
                  body={"author":"gpt","impact":"已读","partner_work":{}})
        self.stage()
        nxt = self.advance("实现与测试", signals=old.split())
        self.assertEqual(nxt["need"],"split")
        self.assertIn("边界用例",nxt["opening_line"])

    finish = old.Run.finish

    def run_pair(self,host="gpt"):
        b = self.prepare(host=host,mode="challenge",goal="评估升力变化的原因",
                         signals={"actions":{"gpt":"检验攻角是否可比","gemini":"核对来流条件变化"},
                                  "strengths":{"gpt":"数据核算","gemini":"物理机理分析"},
                                  "titles":{"gpt":"核对两组攻角","gemini":"分析风洞来流"}})
        self.dispatch()
        for who in workflow.AGENTS:
            self.record("1-"+who, content="对照两组试验记录")
        return b

    def evidence(self,host="gpt"):
        peer = workflow.partner(host)
        data = {"gpt":"发现攻角不同","gemini":"核对了来流温度"}
        return dict(host_work="比对了两份原始记录",
                    partner_work={"1-"+peer:data[peer]},same_side_work={"1-"+host:data[host]},
                    decisions=["攻角不同，不能单独归因于来流"],
                    verification={"工况":{"method":"source","evidence":"试验表第一行"}})

    def test_native_titles_and_private_notes(self):
        b = self.run_pair()
        self.assertIn("数据核算",b["opening_line"])
        self.assertIn("物理机理分析",b["opening_line"])
        for j in b["jobs"]:
            args = json.loads((self.markers / j["id"]).read_text())
            title = args[args.index("--task-title")+1]
            self.assertEqual(title,j["task_title"])
            self.assertTrue(title.startswith("Challenge · "))
            self.assertIn("攻角" if j["who"]=="gpt" else "风洞",title)
            spec = (Path(self.run_dir)/j["id"]/"spec.md").read_text()
            for phrase in ["物理机理分析","数据核算","攻角是否可比","风洞来流"]:
                self.assertNotIn(phrase,spec)
        r = self.finish(**self.evidence())["receipt"]
        self.assertIn("未追加追问",r["minutes"])
        self.assertIn("不能单独归因",r["minutes"])
        self.assertNotIn("双方讨论",r["minutes"])

    def test_invalid_display(self):
        for titles in ({"gpt":"复制 /tmp/file","gemini":"核算降幅"},
                       {"gpt":"a@b.com","gemini":"核算降幅"}):
            with self.assertRaises(ValueError):
                workflow.plan(task(mode="parallel",signals=dict(titles=titles,actions=ACTIONS,
                              strengths={"gpt":"编程","gemini":"写作"})))

    def test_no_invented_discussion_or_same_side(self):
        self.run_pair()
        for patch in ({"focus_topic":"意见一致吗"},{"same_side_work":{}},
                      {"same_side_work":{"1-gemini":"假冒同侧"}},{"host_work":""},
                      {"decisions":["双方经过讨论达成共识"]}):
            self.finish(code=2,**dict(self.evidence(),**patch))

    def test_verified_follow_and_seal(self):
        self.run_pair("gemini")
        batch = self.call("follow",self.run_dir,"focus","--note","-",body="两组攻角一致吗")
        self.dispatch(batch)
        self.record("2-gpt",content="不一致，不能归因")
        data = self.evidence("gemini")
        data["partner_work"]["2-gpt"]="两组攻角不一致"
        self.finish("gemini",code=2,**data)
        self.stage("gemini",focus_topic="两组攻角一致吗",**data)
        r = self.call("seal",self.run_dir)["receipt"]
        self.assertEqual(r["contributions"]["events"][-1]["reply_to"],"1-gpt")
        self.assertIn("Gemini 主会话追问",r["minutes"])
        self.assertIn("两组攻角不一致",r["minutes"])
        self.assertNotIn("未追加追问",r["minutes"])

    def test_failed_focus(self):
        self.run_pair()
        batch = self.call("follow",self.run_dir,"focus","--note","-",body="温度是否一致")
        self.dispatch(batch)
        self.record("2-gemini",content="确认失败",extra=("--failed",))
        self.finish(code=2,focus_topic="温度",**self.evidence())
        r = self.finish(**self.evidence())["receipt"]
        self.assertEqual(r["outcome"],"partial")
        self.assertIn("追问未获有效回报", r["minutes"])
        self.assertNotIn("回应时指出",r["minutes"])

    def test_cancelled_focus(self):
        self.run_pair()
        self.call("follow",self.run_dir,"focus","--note","-",body="温度是否一致")
        self.call("cancel",self.run_dir,"--reason","已核实")
        r = self.finish(**self.evidence())["receipt"]
        self.assertIn("未追加追问",r["minutes"])
        self.assertEqual(len(r["contributions"]["events"]),2)

    def test_prior_contribution_stays_in_its_stage(self):
        self.run_pair()
        self.stage(**self.evidence())
        self.advance("本地成文",need="none",share="local")
        self.finish(code=2,same_side_work={"1-gpt":"重新计算"})
        r = self.finish(host_work="把条件差异写入讨论")["receipt"]
        before, after = r["minutes"].split("第2阶段")
        self.assertIn("核对了来流温度",before)
        self.assertNotIn("核对了来流温度",after)
        self.assertIn("条件差异",after)

    def test_relay_and_solo(self):
        self.prepare(lead="gemini",host="gpt",signals=dict(old.UPSTREAM,actions=ACTIONS),
                     packet="已核准的材料")
        self.dispatch()
        self.record("1-gemini")
        d = dict(host_work="核对了中文原文",partner_work={"1-gemini":"提交了排版说明"})
        self.finish("gemini",code=2,**d)
        r = self.finish("gemini",decisions=["采纳排版建议"],**d)["receipt"]
        self.assertIn("单次交接",r["minutes"])
        self.assertIn("采纳排版建议",r["minutes"])
        self.assertIn("提交了排版说明",r["minutes"])

    def test_display_completeness(self):
        s = dict(objective="create", upstream="七板块中文答复", purpose="制作 Word 文档",
                 actions=ACTIONS, strengths={"gpt":"统计口径核对","gemini":"长文排版"},
                 titles={"gpt":"核对七板块数据","gemini":"排版 Word 并检查分页"})
        self.assertFalse(workflow.plan(task(signals=s))["display_ready"])
        s["rationale"] = "排版需先确定答复正文"
        a = advisor.advise(task(signals=s))
        self.assertTrue(a["display_ready"])
        self.assertIn("排版需先确定",a["opening_line"])
        self.assertLessEqual(len(a["opening_line"]),150)
        s["rationale"] = "私有指令\x01控制字符"
        self.assertTrue(advisor.advise(task(signals=s))["infeasible_reason"])

    def test_wrong_reply_chain(self):
        self.run_pair()
        batch = self.call("follow",self.run_dir,"focus","--note","-",body="来流温度")
        self.dispatch(batch)
        self.record("2-gemini")
        path = Path(self.run_dir)/"state.json"
        snap = json.loads(path.read_text())
        snap["jobs"][-1]["parent"] = snap["jobs"][0]["dispatchId"]
        path.write_text(json.dumps(snap))
        data = self.evidence()
        data["partner_work"]["2-gemini"] = "确认温度"
        self.finish(code=2,focus_topic="来流温度",**data)
