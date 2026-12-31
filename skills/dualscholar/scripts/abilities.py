"""Role selection from structured requirements. Profiles never grant access."""
import json
from pathlib import Path

from workflow import AGENTS, partner, require, strings, text

PROFILE = json.loads(Path(__file__).with_name("profiles.json").read_text(encoding="utf-8"))
PREFERRED = PROFILE["preferences"]


def rank(brief, first, second, fallback):
    """Compare both allocations, using observations only for an exact evaluated setup."""
    signals = brief.get("signals", {})
    constraints = signals.get("role_needs", {})
    require(isinstance(constraints, dict) and set(constraints) <= {first, second},
            f"本模式的 role_needs 仅支持 {first} 和 {second}。")
    for key in ("models", "efforts", "resources"):
        require(isinstance(brief.get(key, {}), dict), f"{key} 应为对象。")
    for entry in brief.get("resources", {}).values():
        require(isinstance(entry, dict) and strings(entry.get("need", [])), "无效工具需求。")
    scores = {who: [0, 0] for who in AGENTS}
    evidence = []
    for role, reverse in ((first, False), (second, True)):
        needs = constraints.get(role, [])
        require(strings(needs) and len(needs)==len(set(needs)) and set(needs) <= set(PREFERRED),
                "能力需求应为 profiles.json 中不重复的能力名称。")
        for skill in needs:
            preferred = PREFERRED[skill]
            require(preferred in AGENTS, "能力档案的家族名无效。")
            votes = {}
            for who in AGENTS:
                model = brief.get("models", {}).get(who)
                effort = brief.get("efforts", {}).get(who)
                tools = sorted(brief.get("resources", {}).get(who, {}).get("need", []))
                for row in PROFILE["observations"]:
                    if (model and effort and row.get("model")==model and row.get("effort")==effort
                            and row.get("tools")==tools and row.get("skill")==skill):
                        require(who not in votes and type(row.get("samples")) is int
                                and row["samples"] > 0 and text(row.get("date")) and text(row.get("source"))
                                and type(row.get("score")) in (int, float) and 0 <= row["score"] <= 1,
                                "能力测评记录重复或缺少有效依据。")
                        votes[who] = row
            matched = (len(votes)==2 and votes["gpt"]["source"]==votes["gemini"]["source"]
                       and votes["gpt"]["score"]!=votes["gemini"]["score"])
            if matched:
                preferred = max(votes, key=lambda k:votes[k]["score"])
            scores[partner(preferred) if reverse else preferred][0 if matched else 1] += 1
            evidence.append({"role":role, "skill":skill, "preferred":preferred,
                             "basis":"measured" if matched else "prior"})
    winner = fallback if scores["gpt"]==scores["gemini"] else max(scores, key=scores.get)
    return winner, evidence


def allocation(b, need, host):
    s = b.get("signals", {})
    if need == "independent-check":
        return rank(b, "deduce", "test", "gemini")
    if need == "split":
        return rank(b, "first", "second", host)
    require(not s.get("role_needs") or need in ("draft-review", "handoff"),
            "仅起草、接力、互补并行和独立验算支持按角色匹配。")
    default = PREFERRED.get(s.get("kind")) or PREFERRED.get(b.get("focus")) or host
    who, hints = rank(b, "author", "review" if need == "draft-review" else "upstream", default)
    if (need == "draft-review" and b.get("budget", {}).get("conserve") == partner(host)
            and not any(h["basis"] == "measured" for h in hints)):
        who = host  # Keep drafting local when the alternative is based only on priors.
    return who, hints


def assign_parts(b):
    """Anonymous parts carry no private sources. Fixed parts keep their original owners."""
    s = b.get("signals", {})
    if not isinstance(s, dict) or "work_items" not in s:
        return b
    items = s["work_items"]
    require("parts" not in s and isinstance(items, list) and len(items)==2
            and all(isinstance(x, dict) and set(x)=={"output","criteria"} for x in items)
            and not b.get("files") and not b.get("resources")
            and not any(k in s for k in ("actions","titles","strengths")),
            "自动分配仅接受两个无私有材料的 output/criteria，指定权限或材料请按家族填写 parts。")
    who, _ = allocation(b, "split", b.get("host","gpt"))
    signals = dict(s, parts={who:items[0], partner(who):items[1]})
    del signals["work_items"]
    return dict(b, signals=signals)
