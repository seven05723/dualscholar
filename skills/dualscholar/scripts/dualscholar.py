#!/usr/bin/env python3
"""DualScholar - run from the user's working directory using Python 3.9+."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

import advisor
import identity
import maintenance
import orca_transport
import delivery
import selection
import session
from workflow import AGENTS, VERSION, TRIGGERS, partner, require, same_choice


def read_file(name):
    if name == "-":
        return sys.stdin.read()
    return Path(name).read_text(encoding="utf-8")


def obj(name):
    def unique(pairs):
        d = {}
        for key, v in pairs:
            if key in d:
                raise ValueError("JSON 含有重复字段。")
            d[key] = v
        return d
    return json.loads(read_file(name), object_pairs_hook=unique)


def parser():
    p = argparse.ArgumentParser(description="DualScholar 本地控制器，默认不派发任务。", allow_abbrev=False)
    p.add_argument("--version", action="version", version="DualScholar " + VERSION)
    commands = p.add_subparsers(dest="command", required=True)

    def sub(name, help_text):
        cmd = commands.add_parser(name, help=help_text, allow_abbrev=False)
        if name not in ("prepare", "models", "defaults", "probe", "advise", "doctor"):
            cmd.add_argument("run", help="prepare 返回的任务目录")
        return cmd

    sub("advise", "仅预览分工，不启动助手").add_argument("--task", required=True)
    sub("assess", "只读检查证据缺口与剩余预算").add_argument("--feedback", required=True)
    sub("doctor", "自检本地接入与窗口信息，不查型号目录，不派发")
    sub("recover", "只读核对原派发并给出下一步，不重发或登记")
    clean = sub("clean", "预览已结束任务可回收的只读副本与简报")
    clean.add_argument("--confirm", help="核对清单后提供预览摘要")
    sub("probe", "核对当前主会话与已安装搭档，不查型号，不派发")
    models = sub("models", "查询搭档型号和档位，可能启动临时探测会话")
    models.add_argument("--for", dest="who", choices=tuple(AGENTS))
    models.add_argument("--match", help="匹配型号 ID 或完整显示名，不做模糊猜测")
    models.add_argument("--effort", help="核对该型号的推理档位，配合 --match 使用")
    defaults = sub("defaults", "只管理 DualScholar 的个人默认搭档，保存时核对目录")
    actions = defaults.add_subparsers(dest="action", required=True)
    show = actions.add_parser("show", help="查看本地搭档偏好，不探测模型")
    clear = actions.add_parser("clear", help="仅在明确要求时清除个人默认值")
    update = actions.add_parser("set", allow_abbrev=False, help="仅在明确要求时保存搭档")
    for action in (show, clear, update):
        action.add_argument("--for", dest="who", choices=tuple(AGENTS))
    update.add_argument("--model", required=True, help="型号 ID 或完整显示名")
    update.add_argument("--effort", help="匹配的推理档位")
    sub("bind-draft", "绑定本轮新稿，准备送审，尚不派发")
    new = sub("prepare", "建立一次本地任务，规划分工并生成简报")
    new.add_argument("--brief", required=True, help="JSON 简报文件或 -")
    preview = new.add_mutually_exclusive_group()
    preview.add_argument("--preview-only", action="store_true", help="只读核对获准材料和选型，返回预览编号")
    preview.add_argument("--preview-id", help="按原计划建立任务，条件改变则暂停")
    new.add_argument("--work", default="work/ds-runs", help="可写的任务临时目录")
    advance = sub("advance", "在同一任务内切换阶段或使用一次计划外重分工")
    advance.add_argument("--brief", required=True)
    advance.add_argument("--reason", required=True)
    advance.add_argument("--reassign", action="store_true")
    cancel = sub("cancel", "撤回当前确定尚未发出的准备批次，不终止已发任务")
    cancel.add_argument("--reason", required=True)
    sub("seal", "不再进入下一阶段，沿用当前阶段结果正式结束")
    apply = sub("deliver", "核对后由主会话单独写入已经授权的正式路径")
    apply.add_argument("--result", help="协作交付或含核验要求的写入验收依据")
    apply.add_argument("--input", required=True)
    apply.add_argument("--target", required=True)
    apply.add_argument("--confirm", help="使用交付预览返回的 confirm，绑定文件、目标和验收依据")
    apply.add_argument("--replace", action="store_true", help="仅已明确授权替换现有目标时可用")
    view = sub("status", "读取本地状态，不读取 Orca 信箱")
    view.add_argument("--preview", action="store_true", help="同时显示待发送的完整文本")
    send = sub("dispatch", "默认只预览。确认授权后带 --confirm 才实际派发")
    send.add_argument("--confirm", metavar="BATCH", help="当前预览返回的一次性批次码")
    identify = sub("identify", "进行中补充原生会话已核实的身份，不登记回报")
    identify.add_argument("job", help="本次派发的工作助手")
    identify.add_argument("--dispatch-id", required=True, help="对应的实际派发编号")
    identify.add_argument("--verified-model", required=True, help="核实的型号 ID，需具体型号")
    identify.add_argument("--verified-effort", help="已核实的推理档位")
    identify.add_argument("--recovery", required=True, help="对应原生会话的核实依据")
    record = sub("record", "登记已收到的原生 worker_done 或已确认的失败")
    record.add_argument("job", help="任务内编号，如 1-gemini")
    record.add_argument("--dispatch-id", help="实际派发编号。仅已核实未创建派发的失败可省略")
    record.add_argument("--task-id", help="真实 worker_done 的任务编号")
    record.add_argument("--native", action="store_true", help="按当前派发和任务核对一次本机已完成记录")
    record.add_argument("--payload", help="原生回报的 Payload JSON 文件")
    record.add_argument("--access", help="工作助手的逐项读取与工具证据 JSON 文件")
    record.add_argument("--report", required=True, help="原始回报文本文件或 -")
    record.add_argument("--failed", action="store_true", help="实际回报为失败或已确认无法完成")
    record.add_argument("--recovery", help="注明原生会话、派发情况或失败的独立核实依据")
    record.add_argument("--verified-model", help="回执缺型号时填写已核实的实际 ID，需具体型号")
    record.add_argument("--verified-effort", help="回执缺指定档位时填写原生会话核实的实际档位")
    follow = sub("follow", "生成一次集中追问或原主创修订的预览")
    follow.add_argument("kind", choices=("focus", "revise", "merge"))
    follow.add_argument("--to", choices=tuple(AGENTS))
    follow.add_argument("--issue", metavar="{fact,logic,test,requirement}",
                        help="实质修订依据，分别对应事实、推导、测试、明确要求")
    follow.add_argument("--note", required=True, help="已核准的单点问题或修订意见文件，或 -")
    close = sub("finish", "检查主创归属与证据缺口，生成协作回执")
    close.add_argument("--stage", action="store_true", help="阶段登记，允许 advance")
    close.add_argument("--result", required=True, help="交付检查记录 JSON 文件或 -")
    return p


def record(args, root, state):
    job = session.find_job(state, args.job)
    task, number = args.task_id, args.dispatch_id
    observed, evidence = {}, []
    if args.payload:
        payload = obj(args.payload)
        require(isinstance(payload, dict), "需要原生 Payload 对象。")
        task = task or payload.get("taskId")
        number = number or payload.get("dispatchId")
        observed = identity.check_payload(job, number, task, args.failed, payload)
        if observed:
            evidence.append("worker_done 的 workerSettings.runtime.admitted")
    if args.native:
        require(not args.failed, "失败请提供已核对的 --failed 和具体依据。")
        values = identity.observed(job, number, task)
        for k, value in values.items():
            require(k not in observed or same_choice(k, observed[k], value), "原生记录与回报设置冲突。")
            observed[k] = value
        if values:
            evidence.append("本派发已完成的 worker-show 或同一工作助手原生会话记录")
    for k in ("model", "effort"):
        manual = getattr(args, "verified_" + k)
        if manual is not None:
            require(args.recovery and (k not in observed or same_choice(k, observed[k], manual)),
                    "手动核对需有明确依据且不能和实际回执冲突。")
            observed[k] = manual
    if args.recovery:
        evidence.append(args.recovery)
    return session.record(root, state, args.job, number, read_file(args.report), args.failed,
                          " / ".join(evidence) or None, observed.get("model"),
                          observed.get("effort"), task, obj(args.access) if args.access else None)


def run(args):
    if args.command == "advise":
        return advisor.advise(obj(args.task))
    if args.command == "doctor":
        return maintenance.doctor()
    if args.command == "probe":
        snapshot = {}
        host, owner = orca_transport.coordinator(snapshot=snapshot)
        if owner is None:
            return {"host": None, "partner": None, "verified_session": False, "version": VERSION,
                    "window_selection": {}, "mode": "offline",
                    "notice": "未识别 Orca 原生会话，仅支持明确 host 的离线预览。"}
        return {"host": host, "window_selection": identity.window_info(owner, host, snapshot)[0], "verified_session": bool(owner), "partner": partner(host),
                "installed": orca_transport.installed(), "version": VERSION}
    if args.command in ("models", "defaults"):
        host = None if args.who else orca_transport.coordinator()[0]
        require(args.who or host, "非 Orca 会话，请用 --for 明确指定搭档家族。")
        who = args.who or partner(host)
    if args.command == "models":
        if args.effort is not None and not args.match:
            raise ValueError("核对档位需提供 --match。")
        options = orca_transport.models(who)
        if args.match is not None:
            return selection.resolve(options, args.match, args.effort)
        return {"agent": AGENTS[who], "models": options}
    if args.command == "defaults":
        if args.action == "set":
            choice = selection.resolve(orca_transport.models(who), args.model, args.effort)
            selection.write_defaults(choice, who)
        elif args.action == "clear":
            selection.write_defaults(None, who)
        return {"partner": who, "defaults": selection.read_defaults(who)}
    if args.command == "prepare":
        brief = obj(args.brief)
        require(isinstance(brief, dict) and brief.get("invocation") in TRIGGERS, "仅接受明确调用。")
        snapshot = {}
        host, owner = orca_transport.coordinator(brief.get("host"), snapshot=snapshot)
        require(host, "非 Orca 会话，请在离线预览简报中明确 host。实际协作请在 Orca 内启动。")
        return session.prepare(dict(brief, host=host), args.work, owner, snapshot=snapshot,
                               preview_only=args.preview_only, preview_id=args.preview_id)
    with session.locked(args.run) as (root, state):
        if args.command == "status":
            return session.summary(root, state, args.preview)
        session.ensure_owner(state)
        if args.command == "assess":
            import adaptive
            return adaptive.assess(root, state, obj(args.feedback))
        if args.command == "bind-draft":
            return session.bind_draft(root, state)
        if args.command == "recover":
            return maintenance.recover(root, state)
        if args.command == "clean":
            return maintenance.clean(root, state, args.confirm)
        if args.command == "cancel":
            return session.cancel(root, state, args.reason)
        if args.command == "seal":
            return session.seal(root, state)
        if args.command == "advance":
            return session.advance(root, state, obj(args.brief), args.reason, args.reassign)
        if args.command == "deliver":
            import adaptive
            session.verify_host(state)
            adaptive.verify_inputs(state)
            if (state["plan"]["route"] != "solo" or state["brief"].get("checks")
                    or state["plan"].get("objective_checks") or state.get("history")
                    or args.result or "approved" in state):
                require(args.result, "正式交付需先提供 --result 验收依据。")
                core = obj(args.result)
                require("approved" not in state or state["approved"] == core, "不能更换合并依据。")
                checked = session.check_close(state, core)
                session.overall(state, checked)
                require(checked["outcome"] == "complete", "交付验收尚未通过。")
                state["approved"] = core
            result = delivery.deliver(root, state, args.target, args.input, args.confirm, args.replace)
            if args.confirm:
                session.save(root, state)
            return result
        if args.command == "dispatch":
            return session.dispatch(root, state, args.confirm)
        if args.command == "identify":
            return session.identify(root, state, args.job, args.dispatch_id, args.recovery,
                                    args.verified_model, args.verified_effort)
        if args.command == "record":
            return record(args, root, state)
        if args.command == "follow":
            return session.follow(root, state, args.to or partner(state["plan"]["host"]),
                                  args.kind, read_file(args.note), args.issue)
        if args.command == "finish":
            return session.finish(root, state, obj(args.result), args.stage)
    raise ValueError("未知命令。")


def main():
    os.umask(0o077)
    args = parser().parse_args()
    try:
        result = run(args)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    if args.command in ("probe", "models", "defaults", "doctor"):
        label = {"doctor": "检查本地接入", "probe": "核对环境", "models": "查询型号", "defaults": "管理搭档偏好"}
        result["closing_line"] = "本次仅" + label[args.command] + "，未启动协作助手。"
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.command == "dispatch" and args.confirm and any(
        j["status"] in ("unknown", "failed") for j in result["jobs"]
    ):
        return 3  # read all receipts, never retry the batch
    return 0


if __name__ == "__main__":
    sys.exit(main())
