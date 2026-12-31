"""Local fake CLI. It only emits test receipts and synchronizes temp-directory test files."""
import json
import os
from pathlib import Path
import sys
import time


def main():
    assert os.environ.get("DS_FIXTURE") == "isolated"
    args = sys.argv[1:]
    assert "--environment" in args and args[args.index("--environment") + 1] == "local"
    assert "--json" in args
    case = os.environ.get("DS_CASE")
    if args[:2] == ["orchestration", "worker-show"]:
        number = args[args.index("--dispatch") + 1]
        gpt = number.endswith("-gpt")
        provider = {"id": "codex" if gpt else "antigravity",
                    "model": "gpt-fixture" if gpt else "gemini-fixture", "effort": "high"}
        if case == "wrong-owner":
            provider["id"] = "different"
        if case == "only-session":
            provider = {}
        data = {"projection": {"dispatchId": number, "taskId": number.replace("sim-", "task-", 1),
                               "outcome": "running" if case == "not-done" else "succeeded",
                               "provider": provider},
                "worker": {"dispatchId": number, "residualResources": [{"sessionId": "worker-1"}]}}
        if case in ("released", "retained", "reused", "gone"):
            data["projection"]["resource"] = {"ownerDispatchId": number, "releaseState": "released"}
            data["terminalResource"] = {"ownerDispatchId": "other" if case == "reused" else number,
                                        "retainedReason": "user" if case == "retained" else None}
            if case == "gone":
                data["worker"] = None
                data["projection"]["provider"] = None
        print(json.dumps({"ok": True, "result": data}))
        return 0
    if args[:2] == ["agent", "show"]:
        sid = args[2].split(":", 1)[1]
        directory = Path(os.environ.get("ORCA_USER_DATA_PATH", "."))
        if directory == Path.cwd() / "window":
            import sqlite3
            directory.mkdir(exist_ok=True)
            agent = os.environ.get("DS_HOST")
            model = "gpt-fixture" if agent == "codex" else "gemini-fixture"
            opts = {"model": os.environ.get("DS_WINDOW", model)}
            if "DS_LEVEL" in os.environ:
                opts["effort"] = os.environ["DS_LEVEL"]
            db = sqlite3.connect(directory / "agent-session-domain.db")
            db.execute("CREATE TABLE IF NOT EXISTS agent_session_records(session_id TEXT PRIMARY KEY,record_json TEXT)")
            db.execute("INSERT OR REPLACE INTO agent_session_records VALUES(?,?)",
                       (sid, json.dumps({"sessionId": sid, "provider": agent, "options": opts})))
            db.commit()
            db.close()
        print(json.dumps({"ok": True, "result": {"orcaSessionId": sid, "places": [
            {"agent": os.environ.get("DS_HOST", "antigravity"), "orcaSessionId": sid,
             **({"options": {"model": "gpt-fixture"}} if case == "public" else {})}]}}))
        return 0
    if args[:2] == ["agent", "installed"]:
        print(json.dumps({"ok": True, "result": {"agents": [{"id": "antigravity"}] +
                                      ([] if case == "no-gpt" else [{"id": "codex"}])}}))
        return 0
    if args[:2] == ["agent", "models"]:
        agent = args[args.index("--agent") + 1]
        assert agent in ("antigravity", "codex")
        if os.environ.get("DS_CATALOG_LOG"):
            with open(os.environ["DS_CATALOG_LOG"], "a", encoding="utf-8") as f:
                f.write("query\n")
        if case == "no-catalog":
            print(json.dumps({"ok": False, "error": "fixture-private"}))
            return 1
        options = [
            {"id": "gemini-fixture", "label": "Gemini Sample", "isDefault": True,
             "efforts": [{"value": "low"}, {"value": "high"}], "defaultEffort": "low"},
            {"id": "gemini-other", "label": "Gemini Other", "efforts": ["medium"]},
            {"id": "not-gemini", "label": "Other"},
        ]
        if agent == "codex":
            options = [{"id": "gpt-fixture", "label": "GPT Sample", "isDefault": True,
                        "efforts": ["low", "high"], "defaultEffort": "high"},
                       {"id": "gpt-other", "efforts": ["medium"]},
                       {"id": "gpt-old", "runningOnly": True}, {"id": "gemini-wrong"}]
        if case == "unavailable":
            options.pop(0)
        if case == "ambiguous":
            options[1]["label"] = options[0]["label"]
        if case == "upper-level":
            options[0]["efforts"] = [{"value": "High"}]
        print(json.dumps({"ok": True, "result": {"models": options, "token": "fixture-private"}}))
        return 0
    assert args[0] == "orchestration" and args[1] in ("worker-start", "send")
    assert "--full" in args
    result = {"runId": "demo", "state": "ready", "next": "fixture message"}
    stage = args[1]
    if stage == "worker-start":
        assert args[args.index("--worktree") + 1] == "current"
        agent = args[args.index("--agent") + 1]
        assert agent in ("antigravity", "codex")
        result["agent"] = agent
        if "--model" in args:
            result["model"] = args[args.index("--model") + 1]
        if "--effort" in args:
            assert "--model" in args
            result["effort"] = args[args.index("--effort") + 1]
        target = Path(args[args.index("--spec-file") + 1])
    else:
        assert "--model" not in args and "--effort" not in args
        assert args[args.index("--type") + 1] == "handoff"
        assert args[args.index("--to") + 1].startswith("dispatch:sim-")
        target = Path(args[args.index("--body-file") + 1])
        result["delivery"] = "follow_up"
    assert target.is_file() and target.name == "spec.md"
    jid = target.parent.name
    result.update(dispatchId="sim-" + jid, taskId="task-" + jid)
    if os.environ.get("DS_IDENTITIES") == "reported":
        result.setdefault("model", "gemini-fixture" if jid.endswith("gemini") else "gpt-fixture")
    if jid.endswith("-gpt") and case == "bad-gpt-family":
        result["model"] = "gemini-wrong"
    if case == "parallel-collision":
        result["dispatchId"] = "sim-shared"
    if case == "upper-level" and "effort" in result:
        assert result["effort"] == "High"
        result["effort"] = "high"
    if stage == "send":
        if case in ("same-id", "same-id-bare"):
            result["dispatchId"] = "sim-1-gemini"
        if case in ("same-id-bare", "no-state"):
            result.pop("state")
        if case == "follow-omitted":
            result.pop("model", None)
        if case == "reopened":
            result["delivery"] = "reopened"
    marker = Path(os.environ["DS_MARKERS"])
    callfile = marker / jid
    with callfile.open("x", encoding="utf-8") as f:
        json.dump(args, f)
    if case == "barrier" and stage == "worker-start":
        # A sequential transport would time out waiting for the second request here.
        deadline = time.monotonic() + 4
        other = marker / ("1-gpt" if agent == "antigravity" else "1-gemini")
        while not other.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert other.exists(), "workers ran sequentially"
    if jid == "1-gemini":
        if case == "transport-error":
            print(json.dumps({"ok": False, "error": {"message": "simulated rejection"}}))
            return 1
        if case == "effective":
            result["launch"] = {"effective": {"model": result.pop("model"),
                                              "effort": result.pop("effort")},
                                "requested": {"model": "gemini-other"}, "token": "fixture-private"}
        if case == "requested-only":
            result["launch"] = {"requested": {"model": result.pop("model")}}
        if case == "effort-omitted":
            result.pop("effort", None)
        if case == "effort-changed":
            result["effort"] = "low"
        if case == "failed":
            result.update(failedStage="agent_readiness", state="failed")
            print(json.dumps({"ok": False, "result": result}))
            return 1
        if case == "unknown":
            print("incomplete")
            return 0
        if case == "mismatch":
            result.update(agent="wrong-agent")
        if case == "changed":
            result.update(model="different-model")
        if case == "wrong-family":
            result.update(model="not-gemini")
        if case == "omitted":
            result.pop("model", None)
    print(json.dumps({"ok": True, "result": result}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
