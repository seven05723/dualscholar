"""Regression checks for the 1.3.2 patch. Only fake Orca and temporary homes."""
import json
import os
from pathlib import Path
import subprocess
import unittest

import test_v13 as base
import division
import selection
import workflow


class Patch(unittest.TestCase):
    setUp = base.Run.setUp
    call = base.Run.call
    prepare = base.Run.prepare
    dispatch = base.Run.dispatch
    both = base.Run.both
    record = base.Run.record
    finish = base.Run.finish

    def test_path_and_wire(self):
        f = self.cwd.resolve() / "原文.md"
        f.write_text("/dualscholar 示例", encoding="utf-8")
        for path in ("DualScholar", "dualscholar-review", "plain"):
            data = dict(self.base, share="files", files=[str(f)], signals={"objective":"review","artifact_ref":"file:1"})
            p = self.call("prepare", "--work", path, "--brief", "-", body=data)
            spec = self.call("status", p["run"], "--preview")["jobs"][0]["spec"]
            packet = json.loads(spec[spec.index('\n{\n'):])
            self.assertEqual(Path(packet["material"]).read_bytes(), f.read_bytes())
            self.assertEqual(packet["material"], packet["authorized_read_only_copies"][0])

    def test_quoted_data(self):
        for marker in workflow.TRIGGERS:
            packet = "示例 " + marker + " 检查"
            b = base.task(mode="relay", packet=packet, sources=[packet])
            workflow.plan(b)
            spec = workflow.spec(b,"review",[])
            self.assertNotIn(marker, spec)
            self.assertEqual(json.loads(spec[spec.index('\n{\n'):])["material"], packet)
            with self.assertRaises(ValueError):
                workflow.spec(b,"focus",[],note=packet)

    def test_display(self):
        for term in ("核对 HTTP/2", "修复 @retry 装饰器", "核实 I/O 吞吐"):
            self.assertEqual(division.display_field(term+"。", "titles", 22), term)
        for term in ("/Users/example", "https://site", "test@example.com", "@user", "长"*28+"/abc"):
            with self.assertRaises(ValueError):
                division.display_field(term, "titles", 22)
        s = {"rationale": "分析\n  边界。","actions":{"gpt":"测"*80,"gemini":"校核数字"}}
        cleaned = division.validate_display(s)
        self.assertEqual(cleaned["rationale"],"分析 边界")
        self.assertEqual(len(cleaned["actions"]["gpt"]),64)
        self.assertEqual(len(s["actions"]["gpt"]),80)

    def test_match_id_before_label(self):
        options = [{"id":"gemini-x","label":"A"},{"id":"gemini-y","label":"gemini-x"}]
        self.assertEqual(selection.resolve(options," gemini-x "), {"model":"gemini-x"})

    def test_no_owner(self):
        self.env.pop("ORCA_AGENT_SESSION_ID")
        view = self.call("probe")
        self.assertFalse(view["verified_session"])
        self.assertIsNone(view["host"])
        self.assertIsNone(view["partner"])
        self.call("prepare","--brief","-",body=dict(self.base,mode="parallel"),code=2)
        self.assertFalse((self.cwd/"work").exists())

    def test_failed_merge_is_not_authorship(self):
        self.both(lead="gemini", locked_lead=True)
        follow = self.call("follow", self.run_dir,"merge","--note","-",body="按约定接口合并")
        self.dispatch(follow)
        self.record("2-gemini",content="未能合并",extra=("--failed",))
        self.finish("gemini",code=2)
        result = self.finish("undecided",open=["合并失败"])["receipt"]
        self.assertEqual(result["outcome"],"partial")

    def test_install_conflicts_and_idempotency(self):
        root = Path(__file__).resolve().parents[1]
        if not (root/"install.sh").is_file():
            self.skipTest("Repository-only installer")
        for i, conflicts in enumerate(([],[0],[1],[0,1])):
            home = self.cwd / str(i)
            paths = [home/".codex/skills/dualscholar",home/".gemini/config/skills/dualscholar"]
            for j in conflicts:
                paths[j].mkdir(parents=True)
            for _ in range(2):
                result = subprocess.run(["bash",str(root/"install.sh"),"--local"],cwd=self.cwd,
                                        env={"PATH":os.environ["PATH"],"HOME":str(home)},
                                        text=True,capture_output=True)
                self.assertEqual(result.returncode == 0, not conflicts,result.stderr)
                self.assertEqual("is ready" in result.stdout, not conflicts)
                self.assertEqual(sum(p.is_symlink() for p in paths),0 if conflicts else 2)
