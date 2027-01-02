"""Role selection from structured requirements. Profiles never grant access."""
from decimal import Decimal
import json
import math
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
    scores = {who: 0.0 for who in AGENTS}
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
            # One skill carries at most one vote. These are conservative policy
            # weights, not estimates of model accuracy or statistical confidence.
            weight = 0.0
            measured = None
            reason = "unmatched"
            if len(votes) == 2 and votes["gpt"]["source"] == votes["gemini"]["source"]:
                n = min(row["samples"] for row in votes.values())
                gap = abs(Decimal(str(votes["gpt"]["score"])) - Decimal(str(votes["gemini"]["score"])))
                reason = "small_sample" if n < 3 else "small_gap" if gap < Decimal("0.02") else "paired"
                if reason == "paired":
                    measured = max(votes, key=lambda w: votes[w]["score"])
                    weight = (n / (n + 1)) * min(1.0, float(gap / Decimal("0.2")))
            for who, share in ((preferred, 1 - weight), (measured, weight)):
                if share:
                    scores[partner(who) if reverse else who] += share
            evidence.append({"role":role, "skill":skill, "prior":preferred,
                             "preferred": measured if weight > .5 else preferred,
                             "basis":"measured" if weight else "prior", "reason":reason,
                             "supports_lead":partner(measured) if measured and reverse else measured,
                             "measurement_weight":round(weight, 6)})
    tied = math.isclose(scores["gpt"], scores["gemini"], abs_tol=1e-10)
    return (fallback if tied else max(scores, key=scores.get)), evidence


def prefer_local(b, host, hints):
    """Weak or contrary measurements must not cancel the user's soft preference."""
    if b.get("budget", {}).get("conserve") != partner(host):
        return False
    evidence = sum(h["measurement_weight"] * (-1 if h["supports_lead"] == host else 1)
                   for h in hints)
    return evidence <= .5


def allocation(b, need, host, candidates=None):
    # A local planning view only. Never turn preferences into explicit requests.
    if candidates:
        b = dict(b, models={w:v["requested_model"] for w,v in candidates.items()},
                 efforts={w:v["requested_effort"] for w,v in candidates.items()})
    s = b.get("signals", {})
    if need == "independent-check":
        return rank(b, "deduce", "test", "gemini")
    if need == "split":
        return rank(b, "first", "second", host)
    require(not s.get("role_needs") or need in ("draft-review", "handoff"),
            "仅起草、接力、互补并行和独立验算支持按角色匹配。")
    default = PREFERRED.get(s.get("kind")) or PREFERRED.get(b.get("focus")) or host
    who, hints = rank(b, "author", "review" if need == "draft-review" else "upstream", default)
    if need == "draft-review" and prefer_local(b, host, hints):
        who = host
    return who, hints


def assign_parts(b, candidates=None):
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
    who, _ = allocation(b, "split", b.get("host","gpt"), candidates)
    signals = dict(s, parts={who:items[0], partner(who):items[1]})
    del signals["work_items"]
    return dict(b, signals=signals)
