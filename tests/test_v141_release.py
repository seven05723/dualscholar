"""Release compatibility using isolated homes, synthetic checkpoints and mocked Orca."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "dualscholar"
TOOL = SKILL / "scripts" / "dualscholar.py"
EXPECTED = "DualScholar 1.4.1"
OLD = ("1.4.0", "1.4.1-alpha.5", "1.4.1-alpha.6")
OWNER = "11111111-2222-4333-8444-555555555555"


class Release141(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.env = {
            "HOME": str(self.home),
            "PATH": os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]]),
            "PYTHONUTF8": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "DUALSCHOLAR_DISABLE_SQLITE": "1",
            "DUALSCHOLAR_REPO": str(self.home / "no-remote"),
        }
        env = patch.dict(os.environ, dict(self.env, ORCA_AGENT_SESSION_ID="orca_session_id:" + OWNER),
                         clear=True)
        env.start()
        self.addCleanup(env.stop)
        sys.path.insert(0, str(TOOL.parent))
        self.addCleanup(sys.path.remove, str(TOOL.parent))

    def output(self, *args):
        p = subprocess.run(args, cwd=self.home, env=self.env,
                           capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        return p.stdout.strip()

    def test_version(self):
        import workflow
        self.assertEqual(self.output(sys.executable, "-B", TOOL, "--version"), EXPECTED)
        self.assertEqual(workflow.VERSION, "1.4.1")
        skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn('  version: "1.4.1"', skill)
        self.assertIn("# DualScholar 1.4.1\n", skill)
        versions = ("1.4.1",) + tuple(f"1.4.1-alpha.{i}" for i in range(6, 0, -1)) + ("1.4.0",)
        self.assertEqual(workflow.V14, versions)
        for group in (workflow.V13, workflow.V12_PLUS):
            self.assertTrue(set(versions) <= set(group))

    def test_upgrade_invalidates_uncommitted_preview(self):
        import session
        brief = dict(invocation="$dualscholar", host="gpt", goal="核对记录", criteria=["标出缺项"],
                     share="local", solo_reason="local_only", solo_basis="用户要求仅在本地检查")
        work = self.home / "runs"
        for version in OLD:
            with self.subTest(version=version):
                with patch.object(session, "VERSION", version):
                    old = session.prepare(brief, work, None, preview_only=True)
                with self.assertRaisesRegex(ValueError, "重新预览"):
                    session.prepare(brief, work, None, preview_id=old["preview_id"])
                self.assertFalse(work.exists())
        fresh = session.prepare(brief, work, None, preview_only=True)
        run = session.prepare(brief, work, None, preview_id=fresh["preview_id"])
        self.assertEqual(run["jobs"], [])

    def test_local_entries(self):
        import maintenance
        for _ in range(2):
            log = self.output("bash", ROOT / "install.sh", "--local")
            self.assertIn("Verified: " + EXPECTED + " (", log)
            for parent in (".codex/skills", ".gemini/config/skills"):
                link = self.home / parent / "dualscholar"
                self.assertTrue(link.is_symlink())
                self.assertEqual(link.resolve(strict=True), SKILL.resolve(strict=True))
                self.assertTrue((link / "SKILL.md").is_file())
                self.assertEqual(self.output(sys.executable, "-B", link / "scripts" / TOOL.name,
                                             "--version"), EXPECTED)
        with patch.object(maintenance.orca, "installed", return_value=["gpt", "gemini"]), \
             patch.object(maintenance.orca, "coordinator", return_value=("gpt", None)):
            diag = maintenance.doctor()
        self.assertEqual(diag["entries"], {"gpt": True, "gemini": True})
        self.assertEqual(diag["version"], "1.4.1")
        self.assertEqual(diag["dispatches"], 0)

    def checkpoint(self, version, pending):
        import session
        root = Path(tempfile.mkdtemp(dir=self.home))
        (root / ".lock").touch(mode=0o600)
        brief = dict(invocation="$dualscholar", goal="核对原始记录", criteria=["保留依据"],
                     host="gpt", lead="gpt", need="none", share="local", checks=["记录"])
        plan = dict(route="solo", host="gpt", partner="gemini", lead="gpt", need="none",
                    required=False, blocked=False, jobs={}, reason="本地核对",
                    routing_basis="本地核对", estimated_calls=0, max_calls=0)
        state = dict(version=version, policy_version=version, root=str(root),
                     cwd=str(Path.cwd().resolve()), owner=OWNER, brief=brief, plan=plan,
                     budget=session.permissions.limits(brief), spent=0, history=[], jobs=[],
                     selections={}, delivery={}, sources=[], file_hashes=[], batch=0,
                     locked_lead=None, started=1700000000,
                     ceiling=session.permissions.derive_ceiling(brief, [], session.file_sources))
        proof = dict(method="unresolved" if pending else "source",
                     evidence="缺少原文" if pending else "记录第 1 行")
        session.finish(root, state, dict(author="gpt", impact="已核对记录范围",
                                         verification={"记录": proof}), interim=True)
        if version == "1.4.0":
            state.pop("policy_version")
            for field in ("review_key", "pending_checks", "stage_outcome", "stage_open"):
                state["interim"].pop(field, None)
        session.save(root, state)
        return root

    def test_advance_keeps_old_policy_and_limits(self):
        import session
        for version in OLD:
            with self.subTest(version=version):
                root = self.checkpoint(version, True)
                with session.locked(root) as (path, state):
                    prior = json.loads((path / "state.json").read_bytes())
                    brief = dict(state["brief"], stage="补齐来源", solo_reason="local_only",
                                 solo_basis="用户要求仅在本地检查")
                    session.advance(path, state, brief, "补齐原始记录")
                with session.locked(root) as (_, saved):
                    self.assertEqual(saved["version"], "1.4.1")
                    self.assertEqual(saved["policy_version"], version)
                    for key in ("spent", "budget", "owner", "ceiling", "locked_lead"):
                        self.assertEqual(saved[key], prior[key])
                    self.assertEqual(saved["jobs"], [])
                    self.assertEqual(saved["history"][0]["verification"]["记录"]["method"], "unresolved")

    def test_inflight_recovery(self):
        import adaptive
        import maintenance
        import session
        projection = dict(dispatchId="ctx_123", taskId="task_123", outcome="succeeded",
                          provider={"id": "antigravity"})
        with patch.object(maintenance.orca, "coordinator", return_value=("gpt", OWNER)), \
             patch.object(maintenance.orca, "inspect_local", return_value={"projection": projection}):
            for version in OLD:
                with self.subTest(version=version):
                    root = self.checkpoint(version, False)
                    with session.locked(root) as (path, state):
                        del state["interim"]
                        state["brief"].update(need="handoff", share="brief")
                        state["plan"].update(need="handoff", route="relay", required=True,
                                             jobs={"gemini": "evidence"})
                        state["ceiling"] = session.permissions.derive_ceiling(
                            state["brief"], [], session.file_sources)
                        state.update(spent=1, batch=1, jobs=[dict(
                            id="1-gemini", who="gemini", role="evidence", status="waiting",
                            dispatchId="ctx_123", taskId="task_123")])
                        session.save(path, state)
                    file = root / "state.json"
                    raw = file.read_bytes()
                    with session.locked(root) as (path, state):
                        info = maintenance.recover(path, state)
                        self.assertEqual(info["dispatches"], 0)
                        self.assertEqual(info["jobs"][0]["action"], "record")
                        advice = adaptive.assess(path, state, {"event": "sufficient"})
                        self.assertEqual((advice["action"], advice["spent"], advice["dispatches"]),
                                         ("recover", 1, 0))
                        with self.assertRaises(ValueError):
                            session.seal(path, state)
                    self.assertEqual(file.read_bytes(), raw)

    def test_historical_runs(self):
        import adaptive
        import maintenance
        import session
        self.assertEqual(session.VERSION, "1.4.1")
        with patch.object(maintenance.orca, "coordinator", return_value=("gpt", OWNER)):
            for version in OLD:
                for pending in (False, True):
                    with self.subTest(version=version, pending=pending):
                        root = self.checkpoint(version, pending)
                        file = root / "state.json"
                        raw = file.read_bytes()
                        old = json.loads(raw)
                        with session.locked(root) as (path, state):
                            self.assertEqual(state["policy_version"], version)
                            info = maintenance.recover(path, state)
                            self.assertEqual(info, dict(jobs=[], final=False, dispatches=0))
                            self.assertEqual(file.read_bytes(), raw)
                        with session.locked(root) as (path, state):
                            advice = adaptive.assess(path, state, {"event": "sufficient"})
                            self.assertEqual(advice["action"], "unresolved" if pending else "seal")
                            self.assertEqual((advice["dispatches"], advice["spent"]), (0, 0))
                            self.assertEqual(file.read_bytes(), raw)
                        with session.locked(root) as (path, state):
                            receipt = session.seal(path, state)["receipt"]
                        saved = json.loads(file.read_bytes())
                        self.assertNotIn("interim", saved)
                        self.assertEqual(saved["final"], receipt)
                        self.assertEqual(saved["policy_version"], version)
                        for key, value in old.items():
                            if key != "interim":
                                self.assertEqual(saved[key], value, key)
                        for key in ("verification", "author", "impact", "open", "calls", "models"):
                            self.assertEqual(receipt[key], old["interim"][key], key)
                        self.assertEqual(receipt["outcome"], "open" if pending else "complete")
                        self.assertEqual(receipt["pending_checks"], [
                            dict(stage=1, claim="记录", evidence="缺少原文")
                        ] if pending else [])
                        with session.locked(root) as (path, state):
                            self.assertTrue(maintenance.recover(path, state)["final"])
                            self.assertEqual(adaptive.assess(path, state, {"event": "sufficient"})["action"],
                                             "stop")
                            with self.assertRaises(ValueError):
                                session.seal(path, state)


if __name__ == "__main__":
    unittest.main()
