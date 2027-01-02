"""Alpha.6 regressions: cross-paper checks, incomplete supplements, delivery/assess gates and Orca Codex session identity."""
import json
from pathlib import Path
import sqlite3
import time
import unittest

import test_alpha4
from test_v141 import advisor, task, workflow


class Alpha6Regressions(unittest.TestCase):
    helpers = test_alpha4.Alpha4
    setUp, call, prepare = helpers.setUp, helpers.call, helpers.prepare
    dispatch, record, finish = helpers.dispatch, helpers.record, helpers.finish
    stage, file, advance, assess = helpers.stage, helpers.file, helpers.advance, helpers.assess

    def test_distinct_reviewed_papers_do_not_auto_clear_named_checks(self):
        """GPT finding 1: Paper B's unnamed check must not silently erase Paper A's unresolved check."""
        local = dict(solo_reason="local_only", solo_basis="仅限本地逐篇复核", share="local")
        self.prepare(signals={"objective": "review", "artifact_ref": "user:packet"},
                     packet="论文A正文", checks=["页码"], **local)
        first = self.stage(verification={
            "页码": {"method": "unresolved", "evidence": "论文A附录页码缺失"},
            "objective:review": test_alpha4.source("已核对论文A正文")
        })["stage_receipt"]
        self.assertEqual(first["outcome"], "open")

        self.advance("审论文B", signals={"objective": "review", "artifact_ref": "user:packet"},
                     packet="论文B正文", **local)
        second = self.stage(decisions=["论文B结构完整"], verification={
            "页码": test_alpha4.source("论文B页码连续"),
            "objective:review": test_alpha4.source("已核对论文B正文")
        })["stage_receipt"]
        self.assertEqual(second["outcome"], "open")
        self.assertEqual([g["stage"] for g in second["pending_checks"]], [1])

        self.advance("补核论文A页码", signals={"objective": "review", "artifact_ref": "user:packet"},
                     packet="论文A正文", **local)
        closed = self.finish(decisions=["补齐论文A附录页码核对"], verification={
            "页码": test_alpha4.source("论文A第12页核实一致"),
            "objective:review": test_alpha4.source("复查论文A附录")
        })["receipt"]
        self.assertEqual(closed["outcome"], "complete")
        self.assertEqual(closed["pending_checks"], [])

    def test_failed_or_unverified_stage_cannot_clear_prior_pending_checks(self):
        """Host finding A: A partial/failed supplement stage must never erase Stage 1's unresolved gap."""
        self.prepare(mode="relay", packet="初审稿", checks=["误差"])
        self.dispatch()
        self.record("1-gemini")
        self.stage(verification={"误差": {"method": "unresolved", "evidence": "待查原始标定表"}})

        second = self.advance("尝试补查标定表", mode="relay", packet="标定表摘要")
        self.dispatch(second)
        self.record("2-gemini", content="读取超时失败", extra=["--failed"])
        self.finish(code=2, author="undecided", open=["补查失败"], decisions=["失败未采信"],
                    verification={"误差": dict(test_alpha4.source("主会话暂拟"), resolves_stage=1)})
        interim = self.stage(author="undecided", open=["补查失败"], decisions=["失败未采信"],
                             verification={"误差": test_alpha4.source("主会话单方查看")})["stage_receipt"]
        self.assertEqual([g["stage"] for g in interim["pending_checks"]], [1])

    def test_unverified_worker_report_cannot_masquerade_as_missing_original(self):
        """Host finding A2: Even an unverified worker's generated text cannot satisfy missing user original."""
        self.env["DS_IDENTITIES"] = "missing"
        self.env["DS_CASE"] = "only-session"
        self.prepare(mode="parallel", signals={"objectives": ["compare", "review"]},
                     sources=["风洞工况表"], checks=["可行性"])
        self.dispatch()
        # Record 1-gpt with explicit model, while 1-gemini has an unverified model in state
        self.record("1-gpt", content="GPT生成的方案稿",
                    extra=["--recovery", "原生记录", "--verified-model", "gpt-fixture"])
        self.record("1-gemini", content="Gemini生成的未核实方案稿", extra=["--failed"])
        state_path = Path(self.run_dir) / "state.json"
        state = json.loads(state_path.read_text())
        state["jobs"][1].update(status="succeeded", model="gemini")
        state_path.write_text(json.dumps(state))
        self.stage(author="undecided", open=["一侧型号未核实"], host_work="暂存",
                   partner_work={}, same_side_work={"1-gpt": "提出方案"},
                   verification={"可行性": test_alpha4.source("已核工况")})
        self.env["DS_IDENTITIES"] = "reported"
        self.env.pop("DS_CASE", None)
        third = self.advance("改用接力复核", True, mode="relay", packet="Gemini生成的未核实方案稿")
        self.dispatch(third)
        self.record("2-gemini")
        closed = self.finish(decisions=["核对方案"], verification={
            "objective:review": dict(test_alpha4.source("误把前序未核实生成稿当原稿"), resolves_stage=1)
        }, code=2)
        self.assertIn("resolves_stage", str(closed))

    def test_assess_method_failed_with_reserved_targets_returns_unresolved(self):
        """GPT finding 3: assess must not recommend finish_stage when targets forbid interim stage close."""
        target = self.cwd.resolve() / "report.md"
        self.prepare(mode="relay", packet="待审记录", targets=[str(target)], budget={"jobs": 4})
        self.dispatch()
        self.record("1-gemini")
        advice = self.assess("method_failed", expected="改用双路交叉质询")
        self.assertEqual(advice["action"], "unresolved")
        self.assertIn("正式写入只在最终阶段进行", advice["reason"])

    def test_codex_session_options_and_bare_provider_family_resolved_natively(self):
        """GPT finding 4 + real-machine Codex schema: options model/effort & provider-handle resolution."""
        self.env.update(DS_HOST="antigravity", DS_IDENTITIES="missing",
                        ORCA_USER_DATA_PATH=str(self.cwd))
        # Case A: worker-show omits provider (only-session), default provider launch omits launch model,
        # Codex stores options + handle.provider in agent-session-domain.db
        self.env["DS_CASE"] = "only-session"
        self.prepare(host="gemini", mode="relay", packet="气动算例")
        self.dispatch()
        db = sqlite3.connect(self.cwd / "agent-session-domain.db")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE IF NOT EXISTS agent_session_records(session_id TEXT PRIMARY KEY,record_json TEXT)")
        now_ms = int(time.time() * 1000)
        codex_row = {
            "sessionId": "worker-1",
            "provider": "codex",
            "createdAt": now_ms,
            "options": {"model": "gpt-fixture", "effort": "high", "serviceTier": "default"},
            "providerHandleChain": [{"origin": "created", "handle": {"provider": "codex", "threadId": "th-1"}}],
        }
        # Reopened sessions must still be rejected as fresh identity proof
        db.execute("INSERT OR REPLACE INTO agent_session_records VALUES(?,?)",
                   ("worker-1", json.dumps(dict(codex_row, reopenedAt=now_ms))))
        db.commit()
        self.record("1-gpt", extra=["--native", "--task-id", "task-1-gpt"], code=2)

        db.execute("INSERT OR REPLACE INTO agent_session_records VALUES(?,?)",
                   ("worker-1", json.dumps(codex_row)))
        db.commit()
        recorded = self.record("1-gpt", extra=["--native", "--task-id", "task-1-gpt"])
        self.assertEqual(recorded["jobs"][0]["model"], "gpt-fixture")
        self.assertEqual(recorded["jobs"][0]["effort"], "high")

        # Case B: worker-show returns bare family model='gpt', which must refine via session record
        import identity
        from unittest.mock import patch
        fake_show = {
            "projection": {"dispatchId": "sim-1-gpt", "taskId": "task-1-gpt",
                           "outcome": "succeeded", "provider": {"id": "codex", "model": "gpt"}},
            "worker": {"dispatchId": "sim-1-gpt", "residualResources": [{"sessionId": "worker-1"}]},
        }
        with patch("orca_transport.inspect_local", return_value=fake_show), \
                patch.dict("os.environ", {"ORCA_USER_DATA_PATH": str(self.cwd)}):
            obs = identity.observed({"who": "gpt", "dispatchId": "sim-1-gpt",
                                     "taskId": "task-1-gpt", "start_ms": now_ms},
                                    "sim-1-gpt", "task-1-gpt")
            self.assertEqual(obs, {"model": "gpt-fixture", "effort": "high"})

    def test_review_scope_keeps_partially_resolved_claim_dirty(self):
        """Host finding B: Claim resolved for stage 2 but still pending for stage 1 stays in recheck."""
        self.prepare(mode="relay", packet="甲组报告", checks=["误差"])
        self.dispatch()
        self.record("1-gemini")
        self.stage(verification={"误差": {"method": "unresolved", "evidence": "甲组缺标定"}})

        self.dispatch(self.advance("乙组", mode="relay", packet="乙组报告", checks=["误差"]))
        self.record("2-gemini")
        self.stage(verification={"误差": {"method": "unresolved", "evidence": "乙组缺标定"}})

        self.dispatch(self.advance("补乙组", mode="relay", packet="乙组标定表"))
        self.record("3-gemini")
        r = self.stage(decisions=["仅核实乙组标定"], verification={
            "误差": dict(test_alpha4.source("乙组表1"), resolves_stage=2),
            "外推结论": test_alpha4.source("依赖总误差")
        })["stage_receipt"]
        scoped = self.assess("review_scope", review_key=r["review_key"], changed=[],
                             dependencies={"误差": [], "外推结论": ["误差"]})
        self.assertEqual(scoped["recheck"], ["外推结论", "误差"])
        self.assertEqual(scoped["reference_only"], [])

    def test_multistage_dispute_auto_author_respects_tight_budget_on_both_hosts(self):
        """Host finding C: Auto lead in multi-stage dispute falls back to local host when budget is 2."""
        for host in workflow.AGENTS:
            b = task(host=host, budget={"jobs": 2},
                     signals={"kind": "code", "objective": "create",
                              "risk": "premise_disputed", "complexity": "multi_stage"})
            plan = advisor.advise(b)
            self.assertIsNone(plan["infeasible_reason"], host)
            self.assertEqual(plan["estimated_calls"], 2)
        pinned = task(host="gemini", lead="gpt", budget={"jobs": 2},
                      signals={"kind": "code", "objective": "create",
                               "risk": "premise_disputed", "complexity": "multi_stage"})
        self.assertIn("预算不足", advisor.advise(pinned)["infeasible_reason"])


if __name__ == "__main__":
    unittest.main()
