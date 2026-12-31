"""Partner choices are local to DualScholar. Reading defaults never probes a provider."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from workflow import AGENTS, family, require, text, valid_token, validate_models


def catalog(payload, who="gemini"):
    """Present only fields used to select a partner model, never credentials or other families."""
    result = payload.get("result") if isinstance(payload, dict) else None
    require(isinstance(result, dict) and payload.get("ok") is True
            and isinstance(result.get("models"), list), "Orca 未提供可用的型号清单。")
    options = []
    for row in result["models"]:
        if (not isinstance(row, dict) or not family(who, row.get("id"))
                or row.get("runningOnly") or row.get("hidden")):
            continue
        model = row["id"]
        if model.lower() == who:
            continue
        efforts = []
        raw = row.get("efforts")
        if isinstance(raw, list) and row.get("effortsKnown") is not False and not row.get("levelVariants"):
            for item in raw:
                level = item.get("value") if isinstance(item, dict) else item
                if valid_token(level) and level not in efforts:
                    efforts.append(level)
        label = row.get("label") or row.get("displayName") or row.get("name")
        options.append({"id": model, "label": label if text(label) else model,
                        "efforts": efforts, "isDefault": row.get("isDefault") is True,
                        "defaultEffort": row.get("defaultEffort") if
                        valid_token(row.get("defaultEffort")) else None})
    require(options, f"{AGENTS[who]} 未列出可选 {who} 型号。不会替换搭档。")
    return options


def resolve(options, model, effort=None):
    """IDs outrank display names. Never guess from partial or ambiguous matches."""
    require(text(model), "请提供型号 ID 或目录中的完整显示名。")
    model = model.strip()
    if isinstance(effort, str):
        effort = effort.strip()
    matches = [m for m in options if m["id"] == model]
    if not matches:
        matches = [m for m in options if m["label"].casefold() == model.strip().casefold()]
    require(len(matches) == 1, "型号不在当前目录或重名。请按目录选择唯一 ID，未自动换型。")
    choice = matches[0]
    if effort is not None:
        levels = [v for v in choice["efforts"] if valid_token(effort)
                  and v.casefold() == effort.casefold()]
        require(len(levels) == 1, "目录没有确认唯一可用的推理档位。未自动改档。请核对当前型号支持的档位，或明确仅指定型号。")
        return {"model": choice["id"], "effort": levels[0]}
    return {"model": choice["id"]}


def window_variant(options, model, effort):
    """A literal ID has priority over a provider's model-level composite."""
    if any(row["id"] == model for row in options):
        return resolve(options, model, effort)
    candidates = [(row["id"], level) for row in options for level in row["efforts"]
                  if model == row["id"] + "-" + level]
    require(len(candidates) == 1, "无法按目录唯一拆分主窗口型号与档位，请核对后明确指定同侧助手。")
    base, level = candidates[0]
    require(not effort or level.casefold() == effort.casefold(), "主窗口型号后缀与档位冲突，请重新选择。")
    return resolve(options, base, level)


def config_path(who="gemini"):
    require(who in AGENTS, "未知搭档。")
    base = os.environ.get("XDG_CONFIG_HOME")
    directory = Path(base) if base and Path(base).is_absolute() else Path.home() / ".config"
    return directory / "dualscholar" / ("preferences.json" if who == "gemini" else "gpt.json")


def read_defaults(who="gemini"):
    path = config_path(who)
    require(not path.is_symlink() and not path.parent.is_symlink(), "个人配置不接受软链接。")
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(data, dict) and set(data) in ({"model"}, {"model", "effort"}),
            "DualScholar 个人配置格式无效。未自动改用其他模型。")
    validate_models({who: data["model"]},
                    {who: data["effort"]} if "effort" in data else {})
    return data


def write_defaults(choice, who="gemini"):
    path = config_path(who)
    require(not path.is_symlink() and not path.parent.is_symlink(), "个人配置不接受软链接。")
    if choice is None:
        if path.exists():
            path.unlink()
        return {}
    require(isinstance(choice, dict) and set(choice) in ({"model"}, {"model", "effort"}),
            "无效的搭档设置。")
    validate_models({who: choice["model"]},
                    {who: choice["effort"]} if "effort" in choice else {})
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as tmp:
        try:
            json.dump(choice, tmp, ensure_ascii=False)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return choice


def choices(brief, jobs, owner=None, *, legacy=False, snapshot=None):
    """Snapshot before preview. An explicit model replaces the entire saved pair."""
    result = {}
    for who in jobs:
        model = brief.get("models", {}).get(who)
        effort = brief.get("efforts", {}).get(who)
        source = "request" if model else "provider"
        if who == brief.get("host", "gpt") and not model and not legacy:
            from identity import window_choice
            current = window_choice(owner, who, snapshot) or {}
            source = "window" if current.get("model") else "window_unknown"
            model, effort = current.get("model"), current.get("effort")
        elif who != brief.get("host", "gpt") and not model:
            saved = read_defaults(who)
            if saved:
                source, model, effort = "personal", saved["model"], saved.get("effort")
        result[who] = {"requested_model": model, "requested_effort": effort,
                       "selection_source": source}
    return result
