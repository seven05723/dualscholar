"""Black-box runs with a local executable in place of Orca. No live workers."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent / "skills" / "dualscholar" / "scripts" / "dualscholar.py"


class OfflineCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ds offline 中文 ")
        self.addCleanup(self.tmp.cleanup)
        self.cwd = Path(self.tmp.name)
        self.markers = self.cwd / "calls"
        self.markers.mkdir()
        fixture = self.cwd / "local fake orca"
        fixture.write_text("#!" + sys.executable + "\n" + (HERE / "orca_fixture.py").read_text(encoding="utf-8"),
                           encoding="utf-8")
        fixture.chmod(0o700)
        # Closed test environment: no credentials, no live Orca environment or fallback binary on PATH.
        self.env = {"HOME": str(self.cwd), "PATH": str(self.cwd), "LANG": "en_US.UTF-8",
                    "PYTHONDONTWRITEBYTECODE": "1", "ORCA_CLI_COMMAND": str(fixture),
                    "ORCA_AGENT_SESSION_ID": "fixture-host", "DS_HOST": "codex",
                    "DS_FIXTURE": "isolated", "DS_MARKERS": str(self.markers),
                    "DS_IDENTITIES": "reported", "DS_CATALOG_LOG": str(self.cwd / "catalog-log")}
        self.env["ORCA_USER_DATA_PATH"] = str(self.cwd.resolve() / "window")
        self.base = {"invocation": "$dualscholar", "goal": "公开任务，检查 $(echo never) 和 'quoted' 文本",
                     "criteria": ["可独立复核"], "share": "brief"}

    def call(self, *args, body=None, code=0):
        if args[0] == "finish" and isinstance(body, dict) and "partner_work" not in body:
            state = json.loads((Path(args[1]) / "state.json").read_text())
            body["partner_work"] = {j["id"]: "独立检查模拟算例的条件与分母" for j in state["jobs"]
                                    if j["status"] == "succeeded" and j["who"] != state["plan"]["host"]}
        if isinstance(body, dict):
            body = json.dumps(body, ensure_ascii=False)
        r = subprocess.run([sys.executable, "-B", str(TOOL), *args], text=True, input=body,
                           cwd=self.cwd, env=self.env, capture_output=True, timeout=15)
        self.assertEqual(r.returncode, code, str(args) + "\n" + r.stderr + "\n" + r.stdout[:650])
        return json.loads(r.stderr if code == 2 else r.stdout)

    def prepare(self, **opts):
        if self.env.get("ORCA_AGENT_SESSION_ID") == "fixture-host":
            self.env["DS_HOST"] = "antigravity" if opts.get("host") == "gemini" else "codex"
        self.initial = self.call("prepare", "--brief", "-", body={**self.base, **opts})
        self.run_dir = self.initial["run"]
        return self.initial

    def dispatch(self, batch=None, code=0):
        value = batch or self.initial
        return self.call("dispatch", self.run_dir, "--confirm", value["confirm"], code=code)

    def record(self, who, content="模拟返回正文", extra=(), code=0):
        task = [] if "--task-id" in extra else ["--task-id", "task-" + who]
        return self.call("record", self.run_dir, who, "--dispatch-id", "sim-" + who,
                         "--report", "-", *task, *extra, body=content, code=code)

    def finish(self, author="gpt", code=0, **opts):
        return self.call("finish", self.run_dir, "--result", "-", code=code,
                         body={"author": author, "impact": "离线测试成功", **opts})

    def test_lifecycle_manual_and_two_blind_workers(self):
        self.env["DS_CASE"] = "barrier"
        p = self.prepare(mode="parallel", checks=["分母"])
        preview = self.call("dispatch", self.run_dir)
        self.assertEqual(preview["jobs"][0]["spec"], preview["jobs"][1]["spec"])
        self.assertEqual(list(self.markers.iterdir()), [])
        result = self.dispatch()
        self.assertEqual([j["status"] for j in result["jobs"]], ["waiting", "waiting"])
        self.dispatch(p, code=2)
        self.assertEqual(len(list(self.markers.iterdir())), 2)
        self.assertNotIn("公开任务", (self.markers / "1-gpt").read_text())
        self.call("record", self.run_dir, "1-gpt", "--dispatch-id", "sim-1-gemini",
                  "--report", "-", body="串线结果", code=2)
        self.record("1-gpt")
        self.record("1-gpt", code=2)
        self.finish(code=2)
        self.record("1-gemini", "完整保留原稿")
        r = self.finish("gemini", verification={"分母": {"method": "calculation", "evidence": "10/10=1"}})
        self.assertEqual(r["receipt"]["outcome"], "complete")
        self.assertEqual(r["receipt"]["author"], "gemini")
        self.assertEqual(Path(r["jobs"][1]["report"]).read_text(), "完整保留原稿")
        self.finish(code=2)
        self.assertEqual(self.call("status", self.run_dir)["receipt"], r["receipt"])

    def test_direct_challenge_one_focus_then_unresolved(self):
        self.prepare(mode="challenge")
        self.dispatch()
        self.record("1-gpt")
        self.call("follow", self.run_dir, "focus", "--note", "-", body="过早", code=2)
        self.record("1-gemini")
        follow = self.call("follow", self.run_dir, "focus", "--note", "-", body="证据能排除季节效应吗？")
        self.dispatch(follow)
        args = json.loads((self.markers / "2-gemini").read_text())
        self.assertIn("dispatch:sim-1-gemini", args)
        self.record("2-gemini")
        self.call("follow", self.run_dir, "focus", "--note", "-", body="重复", code=2)
        self.finish("undecided", code=2)
        result = self.finish("undecided", open=["缺少对照记录"])
        self.assertEqual(result["receipt"]["outcome"], "open")

    def test_gemini_leads_and_revises_own_work(self):
        self.prepare(mode="relay", lead="gemini")
        self.dispatch()
        self.record("1-gemini", "原稿")
        self.finish("gpt", code=2, decisions=["不能接管"])
        follow = self.call("follow", self.run_dir, "revise", "--issue", "requirement", "--note", "-", body="表一限定为本月，请修订")
        self.dispatch(follow)
        self.record("2-gemini", "原因与最终稿")
        self.call("follow", self.run_dir, "revise", "--issue", "requirement", "--note", "-", body="重复请求", code=2)
        self.finish("gemini", code=2)
        r = self.finish("gemini", decisions=["已将样本限定为本月"])
        self.assertEqual(r["receipt"]["author"], "gemini")

    def test_review_does_not_take_over(self):
        self.prepare(packet="待审稿", mode="relay")
        self.dispatch()
        self.record("1-gemini")
        self.call("follow", self.run_dir, "revise", "--issue", "requirement", "--note", "-", body="接管", code=2)
        self.finish("gemini", code=2, changed_author="切换", decisions=["1"])
        r = self.finish("gpt", decisions=["已核对样本，未发现实质错误"])
        self.assertEqual(r["receipt"]["outcome"], "complete")
        self.assertEqual(len(list(self.markers.iterdir())), 1)

    def test_auto_handoff_in_both_directions(self):
        self.prepare(signals={"upstream":"原文约束","purpose":"据实成文"}, need="handoff", value="跨材料定位", lead="gpt")
        self.assertEqual(self.initial["jobs"][0]["role"], "evidence")
        self.dispatch()
        self.record("1-gemini", "来源摘录")
        self.finish()
        # Reset only this fixture's private marker to simulate a second, independent run.
        (self.markers / "1-gemini").unlink()
        self.prepare(signals={"upstream":"原文约束","purpose":"据实成文"}, need="handoff", value="综合成文", lead="gemini", packet="核验结果 20%")
        self.assertIn("核验结果", self.call("dispatch", self.run_dir)["jobs"][0]["spec"])
        self.dispatch()
        self.record("1-gemini")
        self.finish("gemini")

    def test_partial_failure_must_be_visible(self):
        self.env["DS_CASE"] = "failed"
        self.prepare(mode="parallel")
        r = self.dispatch(code=3)
        self.assertEqual([j["status"] for j in r["jobs"]], ["waiting", "failed"])
        self.record("1-gpt")
        self.finish("gemini", code=2)
        self.assertEqual(self.finish()["receipt"]["outcome"], "partial")

    def test_unknown_blocks_replay_and_finish(self):
        self.env["DS_CASE"] = "unknown"
        self.prepare(mode="relay", lead="gemini")
        self.dispatch(code=3)
        self.dispatch(code=2)
        self.record("1-gemini", code=2)
        self.finish(code=2)
        self.record("1-gemini", extra=["--recovery", "已核对模拟派发编号和实际型号",
                                      "--verified-model", "gemini-fixture"])
        self.finish("gemini", decisions=["已复核"])

    def test_agent_mismatch_not_promoted(self):
        self.env["DS_CASE"] = "mismatch"
        self.prepare(mode="relay", lead="gemini")
        self.dispatch(code=3)
        self.record("1-gemini", extra=["--recovery", "收到"], code=2)
        self.record("1-gemini", extra=["--recovery", "型号错误", "--failed"])
        self.assertEqual(self.finish(changed_author="交付本机部分")["receipt"]["outcome"], "partial")

    def test_requested_model_is_checked(self):
        self.env["DS_CASE"] = "changed"
        self.prepare(mode="relay", lead="gemini", models={"gemini": "gemini-fixture"})
        self.dispatch(code=3)
        self.assertIn("gemini-fixture", json.loads((self.markers / "1-gemini").read_text()))
        self.record("1-gemini", extra=["--recovery", "收到"], code=2)

    def test_antigravity_does_not_imply_gemini_when_model_differs(self):
        self.env["DS_CASE"] = "wrong-family"
        self.prepare(mode="relay", lead="gemini")
        self.dispatch(code=3)
        self.record("1-gemini", extra=["--recovery", "有人回报"], code=2)

    def test_requested_model_unreported_requires_identity_check(self):
        self.env["DS_CASE"] = "omitted"
        self.prepare(mode="relay", lead="gemini", models={"gemini": "gemini-fixture"})
        self.dispatch()
        self.record("1-gemini", code=2)
        self.record("1-gemini", extra=["--recovery", "会话中的实际型号为 gemini-fixture",
                                      "--verified-model", "gemini-fixture"])
        self.finish("gemini", decisions=["模拟审查"])

    def test_disabled_cross_provider_and_no_trigger(self):
        self.call("prepare", "--brief", "-", body={**self.base, "invocation": ""}, code=2)
        self.call("prepare", "--brief", "-", body='{"share":"local","share":"files"}', code=2)
        self.prepare(share="local", mode="challenge")
        self.assertNotIn("confirm", self.initial)
        self.assertEqual(self.finish()["receipt"]["outcome"], "partial")
        self.assertFalse(list(self.markers.iterdir()))

    def test_single_gemini_can_correct_material_issue_without_a_second_reviewer(self):
        self.prepare(signals={"upstream":"原文约束","purpose":"据实成文"}, packet="已核实的原文约束", lead="gemini", value="核对材料条件")
        self.dispatch()
        self.record("1-gemini")
        self.call("follow", self.run_dir, "focus", "--note", "-", body=" ", code=2)
        follow = self.call("follow", self.run_dir, "revise", "--issue", "requirement", "--note", "-", body="缺少计时单位")
        self.dispatch(follow)
        self.record("2-gemini")
        self.assertEqual(self.finish("gemini", decisions=["核实修订"])["receipt"]["author"], "gemini")

    def test_local_partial_after_missing_gemini(self):
        self.env["DS_CASE"] = "failed"
        self.prepare(signals={"upstream":"原文约束","purpose":"据实成文"}, packet="已核实的原文约束", lead="gemini", value="归纳材料")
        self.dispatch(code=3)
        r = self.finish()["receipt"]
        self.assertEqual(r["participation"], [])
        self.assertEqual(r["outcome"], "partial")

    def test_selected_author_after_parallel_remains_responsible(self):
        self.prepare(mode="parallel")
        self.dispatch()
        self.record("1-gpt")
        self.record("1-gemini")
        follow = self.call("follow", self.run_dir, "revise", "--issue", "requirement", "--note", "-", body="保留图一出处")
        self.assertEqual(follow["lead"], "gemini")
        self.dispatch(follow)
        self.record("2-gemini")
        self.finish("gpt", code=2)
        self.finish("gemini")

    def test_missing_orca_shows_partial_no_model_fallback(self):
        self.prepare(mode="relay", packet="待审查")
        self.env["ORCA_CLI_COMMAND"] = str(self.cwd / "missing-pretend-orca")
        self.dispatch(code=2)
        self.call("cancel", self.run_dir, "--reason", "本机 CLI 不可用，批次未发送")
        self.assertEqual(self.finish()["receipt"]["outcome"], "partial")

    def test_catalog_alias_levels_and_private_data(self):
        catalog = self.call("models")
        self.assertEqual([m["id"] for m in catalog["models"]], ["gemini-fixture", "gemini-other"])
        self.assertNotIn("fixture-private", str(catalog))
        self.assertEqual(self.call("models", "--match", "gemini sample", "--effort", "High"),
                         {"model": "gemini-fixture", "effort": "high",
                          "closing_line": "本次仅查询型号，未启动协作助手。"})
        self.call("models", "--match", "Gemini", code=2)
        self.call("models", "--match", "gemini-other", "--effort", "high", code=2)
        self.env["DS_CASE"] = "ambiguous"
        self.call("models", "--match", "Gemini Sample", code=2)
        self.env["DS_CASE"] = "no-catalog"
        self.assertNotIn("fixture-private", str(self.call("models", code=2)))
        self.assertFalse(list(self.markers.iterdir()))

    def test_defaults_private_and_frozen_until_next_run(self):
        catalog_log = Path(self.env["DS_CATALOG_LOG"])
        self.assertEqual(self.call("defaults", "show")["defaults"], {})
        self.prepare(mode="parallel")
        self.call("status", self.run_dir, "--preview")
        self.assertFalse(catalog_log.exists())
        self.call("defaults", "set", "--model", "Gemini Sample", "--effort", "High")
        prefs = self.cwd / ".config" / "dualscholar" / "preferences.json"
        self.assertEqual(prefs.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(prefs.read_text()), {"model": "gemini-fixture", "effort": "high"})
        self.call("defaults", "set", "--model", "not-gemini", code=2)
        self.assertEqual(self.call("defaults", "show")["defaults"]["model"], "gemini-fixture")
        self.assertEqual(self.prepare(solo_reason="user_solo", solo_basis="明确单方")["jobs"], [])
        self.assertNotIn("confirm", self.prepare(mode="parallel", share="local"))
        self.assertEqual(len(catalog_log.read_text().splitlines()), 2)
        override = self.prepare(mode="parallel", models={"gemini": "gemini-other"})["jobs"][1]
        self.assertEqual(override["selection_source"], "request")
        self.assertNotIn("requested_effort", override)
        selection = self.prepare(mode="relay", packet="待审件")["jobs"][0]
        self.assertEqual(selection["selection_source"], "personal")
        self.assertEqual(selection["requested_effort"], "high")
        self.assertIn("指定", selection["task_title"])
        self.assertNotIn("gemini-fixture", self.call("dispatch", self.run_dir)["jobs"][0]["spec"])
        self.call("defaults", "clear")
        self.assertFalse(prefs.exists())
        self.dispatch()
        args = json.loads((self.markers / "1-gemini").read_text())
        self.assertEqual(args[args.index("--model") + 1], "gemini-fixture")
        self.assertEqual(args[args.index("--effort") + 1], "high")
        self.assertEqual(args[args.index("--task-title") + 1], selection["task_title"])
        self.assertEqual(self.prepare(mode="parallel")["jobs"][1]["selection_source"], "provider")

    def test_unavailable_prevents_both_parallel_launches(self):
        self.call("defaults", "set", "--model", "gemini-fixture")
        self.prepare(mode="parallel")
        self.env["DS_CASE"] = "unavailable"
        self.dispatch(code=2)
        self.assertFalse(list(self.markers.iterdir()))
        self.assertTrue(all(j["status"] == "prepared" for j in self.call("status", self.run_dir)["jobs"]))
        self.env["DS_CASE"] = "no-catalog"
        self.dispatch(code=2)
        self.assertFalse(list(self.markers.iterdir()))

    def test_effective_selection_and_progress(self):
        self.env["DS_CASE"] = "effective"
        p = self.prepare(mode="relay", packet="草稿", models={"gemini": "gemini-fixture"},
                         efforts={"gemini": "high"})
        self.assertIn("拟交给", p["notice"])
        self.assertNotIn("已派发", p["notice"])
        result = self.dispatch()
        self.assertIn("gemini-fixture · high", result["notice"])
        self.assertIn("独立复核", result["notice"])
        self.assertNotIn("fixture-private", str(result))
        self.assertIn("→ GPT 核验", self.record("1-gemini")["notice"])
        closed = self.finish(decisions=["复核通过"])
        self.assertIsNone(closed["notice"])
        model = closed["receipt"]["models"]["1-gemini"]
        self.assertEqual((model["model"], model["effort"], model["model_source"]),
                         ("gemini-fixture", "high", "launch.effective"))

    def test_omitted_default_identity_is_not_implicitly_verified(self):
        self.env["DS_CASE"] = "omitted"
        self.prepare(mode="relay", packet="草稿")
        self.assertIn("型号待核实", self.dispatch()["notice"])
        self.assertFalse(Path(self.env["DS_CATALOG_LOG"]).exists())
        for extra in ([], ["--recovery", "只核对了编号"], ["--verified-model", "gemini"],
                      ["--verified-model", "not-gemini", "--recovery", "错误家族"]):
            self.record("1-gemini", extra=extra, code=2)
        self.finish(code=2)
        self.record("1-gemini", extra=["--verified-model", "gemini",
                                       "--recovery", "仅核对家族"], code=2)
        result = self.record("1-gemini", extra=["--verified-model", "gemini-fixture",
                                               "--recovery", "原生会话确认具体型号"])
        self.assertEqual(result["jobs"][0]["model"], "gemini-fixture")
        self.assertEqual(self.finish(decisions=["已复核"])["receipt"]["outcome"], "complete")

    def test_requested_does_not_prove_effective(self):
        self.env["DS_CASE"] = "requested-only"
        self.prepare(mode="relay", lead="gemini", models={"gemini": "gemini-fixture"})
        self.assertNotIn("model", self.dispatch()["jobs"][0])
        self.record("1-gemini", extra=["--verified-model", "gemini", "--recovery", "家族"], code=2)
        self.record("1-gemini", extra=["--verified-model", "gemini-other", "--recovery", "其他"], code=2)
        self.record("1-gemini", extra=["--verified-model", "gemini-fixture", "--recovery", "原生记录"])
        self.assertEqual(self.finish("gemini", decisions=["已复核"])["receipt"]
                         ["models"]["1-gemini"]["model_source"], "native_check")

    def test_missing_effort_requires_separate_evidence(self):
        self.env["DS_CASE"] = "effort-omitted"
        self.prepare(mode="relay", packet="草稿", models={"gemini": "gemini-fixture"},
                     efforts={"gemini": "high"})
        self.assertIn("档位待核实", self.dispatch()["notice"])
        self.record("1-gemini", code=2)
        for effort, code in [("low", 2), ("high", 0)]:
            self.record("1-gemini", extra=["--verified-effort", effort, "--recovery", "本轮记录"], code=code)
        self.finish(decisions=["已复核"])

    def test_live_identity_does_not_finish_or_repeat(self):
        self.env["DS_CASE"] = "omitted"
        self.prepare(mode="relay", packet="草稿")
        self.dispatch()
        def identify(model, code, dispatch="sim-1-gemini", evidence="原生任务型号记录"):
            return self.call("identify", self.run_dir, "1-gemini", "--dispatch-id", dispatch,
                             "--verified-model", model, "--recovery", evidence, code=code)
        identify("gemini-fixture", 2, dispatch="wrong-job")
        identify("gemini-fixture", 2, evidence=" ")
        identify("other", 2)
        identify("gemini", 2)
        result = identify("gemini-fixture", 0)
        self.assertEqual(result["jobs"][0]["status"], "waiting")
        self.assertNotIn("receipt", result)
        self.assertIn("gemini-fixture", result["notice"])
        self.finish(code=2)
        identify("gemini-other", 2)
        self.record("1-gemini")
        identify("gemini-fixture", 2)
        self.assertEqual(self.finish(decisions=["核对完成"])["receipt"]["outcome"], "complete")
        self.assertEqual(len(list(self.markers.iterdir())), 1)

    def without_id(self, *args, code=2):
        return self.call("record", self.run_dir, "1-gemini", "--report", "-", *args,
                         body="模拟确认未创建派发", code=code)

    def test_confirmed_missing_id_failure_only(self):
        self.env["DS_CASE"] = "transport-error"
        self.prepare(mode="relay", lead="gemini")
        self.dispatch(code=3)
        self.without_id("--failed")
        self.without_id("--failed", "--recovery", "   ")
        self.without_id("--recovery", "没有编号", "--verified-model", "gemini")
        self.finish(code=2)
        data = self.without_id("--failed", "--recovery", "独立查证未创建", code=0)
        self.assertNotIn("dispatchId", data["jobs"][0])
        closed = self.finish()["receipt"]
        self.assertEqual((closed["outcome"], closed["participation"]), ("partial", []))

    def test_unknown_no_id_with_other_leg_completed(self):
        self.env["DS_CASE"] = "unknown"
        self.prepare(mode="parallel")
        self.dispatch(code=3)
        self.record("1-gpt")
        self.finish(code=2)
        self.without_id("--failed", "--recovery", "已确认测试替身没有派发", code=0)
        r = self.finish()["receipt"]
        self.assertEqual((r["outcome"], r["participation"]), ("partial", ["1-gpt"]))

    def test_known_id_is_required_even_when_failed(self):
        self.prepare(mode="relay", packet="草稿")
        self.dispatch()
        self.without_id("--failed", "--recovery", "不应放行")
        self.call("record", self.run_dir, "1-gemini", "--dispatch-id", "sim-wrong", "--failed",
                  "--report", "-", body="错号", code=2)
        self.record("1-gemini", extra=["--failed"])
        self.assertEqual(self.finish()["receipt"]["outcome"], "partial")

    def test_follow_named_model_new_id_and_no_new_selection(self):
        self.env["DS_CASE"] = "follow-omitted"
        self.prepare(mode="relay", lead="gemini", models={"gemini": "gemini-fixture"},
                     efforts={"gemini": "high"})
        self.dispatch()
        self.record("1-gemini")
        follow = self.call("follow", self.run_dir, "revise", "--issue", "requirement", "--note", "-", body="补充证据")
        result = self.dispatch(follow)
        args = json.loads((self.markers / "2-gemini").read_text())
        self.assertIn("修订原稿", args[args.index("--subject") + 1])
        self.assertNotIn("--model", args)
        self.assertNotIn("--effort", args)
        self.assertIn("型号待核实", result["notice"])
        self.assertEqual(Path(self.env["DS_CATALOG_LOG"]).read_text().splitlines(), ["query"])
        self.record("2-gemini", code=2)
        self.record("2-gemini", extra=["--recovery", "本轮原生记录", "--verified-model",
                                      "gemini-fixture", "--verified-effort", "high"])
        self.assertEqual(self.finish("gemini", decisions=["复核"])["receipt"]["outcome"], "complete")

    def test_same_id_duplicate_rejected_even_with_recovery(self):
        self.env["DS_CASE"] = "same-id"
        self.prepare(mode="relay", packet="待审稿")
        self.dispatch()
        self.record("1-gemini")
        follow = self.call("follow", self.run_dir, "focus", "--note", "-", body="核对分母")
        j = self.dispatch(follow, code=3)["jobs"][-1]
        self.assertEqual(j["status"], "unknown")
        self.assertNotIn("dispatchId", j)
        self.assertNotIn("model", j)
        self.assertEqual(j["conflicting_dispatch_id"], "sim-1-gemini")
        self.call("record", self.run_dir, "2-gemini", "--dispatch-id", "sim-1-gemini",
                  "--recovery", "不应重复登记", "--report", "-", body="重复", code=2)
        self.finish(code=2)
        self.record("2-gemini", extra=["--recovery", "查到独立派发", "--verified-model", "gemini-fixture"])
        self.assertEqual(self.finish(decisions=["核实独立派发"])["receipt"]["outcome"], "complete")

    def test_duplicate_without_state_can_close_verified_noncreation(self):
        self.env["DS_CASE"] = "same-id-bare"
        self.prepare(mode="relay", packet="待审稿")
        self.dispatch()
        self.record("1-gemini")
        follow = self.call("follow", self.run_dir, "focus", "--note", "-", body="核对分母")
        self.dispatch(follow, code=3)
        self.call("record", self.run_dir, "2-gemini", "--failed", "--recovery", "确认只有原始任务",
                  "--report", "-", body="续发未创建")
        self.assertEqual(self.finish()["receipt"]["outcome"], "partial")

    def test_parallel_ambiguous_id_binds_to_neither(self):
        self.env["DS_CASE"] = "parallel-collision"
        self.prepare(mode="parallel")
        result = self.dispatch(code=3)
        for job in result["jobs"]:
            self.assertEqual(job["status"], "unknown")
            self.assertNotIn("dispatchId", job)
        self.call("record", self.run_dir, "1-gpt", "--dispatch-id", "sim-shared", "--task-id", "task-1-gpt",
                  "--recovery", "只有编号，未核实型号", "--report", "-", body="模拟结果", code=2)
        self.call("record", self.run_dir, "1-gpt", "--dispatch-id", "sim-shared", "--task-id", "task-1-gpt",
                  "--verified-model", "gpt-fixture", "--recovery", "核实为窗口选择的 GPT 型号", "--report", "-", body="模拟结果")
        self.call("record", self.run_dir, "1-gemini", "--dispatch-id", "sim-shared", "--task-id", "task-1-gemini",
                  "--verified-model", "gemini", "--recovery", "重复", "--report", "-", body="重复", code=2)
        self.without_id("--failed", "--recovery", "确认未创建另一派发", code=0)
        self.assertEqual(self.finish()["receipt"]["participation"], ["1-gpt"])

    def test_effort_canonicalization_both_directions(self):
        for case, requested, expected in (("upper-level", "high", "High"), ("default", "High", "high")):
            self.env["DS_CASE"] = case
            self.prepare(mode="relay", packet="初稿", models={"gemini": "gemini-fixture"},
                         efforts={"gemini": requested})
            self.dispatch()
            marker = self.markers / "1-gemini"
            args = json.loads(marker.read_text())
            self.assertEqual(args[args.index("--effort") + 1], expected)
            self.record("1-gemini")
            self.assertEqual(self.finish(decisions=["核实档位"])["receipt"]["outcome"], "complete")
            marker.unlink()

    def test_reopened_worker_can_use_fresh_id(self):
        self.env["DS_CASE"] = "reopened"
        self.prepare(mode="relay", packet="初稿")
        self.dispatch()
        self.record("1-gemini")
        batch = self.call("follow", self.run_dir, "focus", "--note", "-", body="核对分母")
        r = self.dispatch(batch)
        self.assertEqual(r["jobs"][-1]["delivery"], "reopened")
        self.assertIn("回应质询", r["notice"])
        self.record("2-gemini")
        self.assertEqual(self.finish(decisions=["已核对"])["receipt"]["outcome"], "complete")

    def test_follow_without_state_requires_recovery(self):
        self.env["DS_CASE"] = "no-state"
        self.prepare(mode="relay", packet="初稿")
        self.dispatch()
        self.record("1-gemini")
        batch = self.call("follow", self.run_dir, "focus", "--note", "-", body="核对分母")
        self.dispatch(batch, code=3)
        self.record("2-gemini", code=2)
        self.record("2-gemini", extra=["--recovery", "已核实新任务和派发编号"])
        self.finish(decisions=["已核对"])

    def test_mismatched_effort_cannot_be_overridden(self):
        self.env["DS_CASE"] = "effort-changed"
        self.prepare(mode="relay", packet="稿件", models={"gemini": "gemini-fixture"},
                     efforts={"gemini": "high"})
        self.assertIn("mismatch", self.dispatch(code=3)["jobs"][0])
        self.record("1-gemini", extra=["--verified-effort", "high", "--recovery", "覆盖"], code=2)
        self.record("1-gemini", extra=["--failed", "--recovery", "核实档位不符"])
        self.assertEqual(self.finish()["receipt"]["outcome"], "partial")


if __name__ == "__main__":
    unittest.main()
