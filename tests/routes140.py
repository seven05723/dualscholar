"""24 annotated requests, replayed on both hosts. Lifecycle cases also have CLI tests."""
from test_v12 import task
from test_v13 import split

DRAFT = {"objective":"create", "kind":"long_writing"}
CHECK = {"checks":["量纲和容差"]}
VERIFY = {"objective":"verify"}
REVIEW = {"objective":"review","artifact_ref":"user:packet"}
CASES = [
    ("按项目事实写一份同学能看懂的介绍，核对功能", DRAFT, {"sources":["本项目支持四种模式"]}, "draft-review"),
    ("把纪要改成导师邮件，保留数字", {"objective":"transform"}, {"sources":["计划完成 3 组实验"]}, "draft-review"),
    ("只查邮件中的数字，保持原文", REVIEW, {"packet":"测量三组"}, "review"),
    ("请审阅这封邮件，未附正文", {"objective":"review"}, {}, None),
    ("从风洞报告提取单位和量程再写脚本", {"kind":"code","upstream":"单位和量程","purpose":"写脚本"}, {}, "handoff"),
    ("这份报告能证明翼型改动降低阻力吗", {"objective":"dispute"}, {}, "dispute"),
    ("按两种路径复算阻力系数", VERIFY, CHECK, "independent-check"),
    ("针对报告独立提出两套试验方案", {"objective":"compare"}, {"checks":["成本和误差"]}, "alternatives"),
    ("接口已定，实现 CSV 并补边界用例", split(kind="code"), {}, "split"),
    ("先定返回值再写解析器", {"objective":"create","upstream":"返回值","purpose":"写解析器"}, {}, "handoff"),
    ("梳理调用链再修复登录超时", {"kind":"debug","upstream":"调用链","purpose":"修复登录超时"}, {}, "handoff"),
    ("写一份登录接入指南，核对示例", DRAFT, {}, "draft-review"),
    ("背靠背复算积分", VERIFY, CHECK, "independent-check"),
    ("换两条独立思路算这个积分再比较", VERIFY, CHECK, "independent-check"),
    ("Relay 由 Gemini 主笔，GPT 查单位", DRAFT, {"mode":"relay","lead":"gemini","locked_lead":True}, "draft-review"),
    ("GPT 合并，最多派发两次", split(), {"lead":"gpt","locked_lead":True,"budget":{"jobs":2}}, "split"),
    ("本次只要单方处理", {}, {"solo_reason":"user_solo","solo_basis":"明确要求单方"}, "none"),
    ("必须双参与，禁止交接", DRAFT, {"both":True,"share":"local"}, None),
    ("只预览分工", DRAFT, {}, "draft-review"),
    ("预览后修改原件", REVIEW, {"packet":"初稿"}, "review"),
    ("指定目录不支持的推理等级", VERIFY, dict(CHECK,models={"gemini":"gemini-fixture"},efforts={"gemini":"unknown"}), "independent-check"),
    ("必须实测，双方均无可用工具", dict(DRAFT,author_tools=["compute"]), {}, None),
    ("派发超时，继续核对原任务", REVIEW, {"packet":"原文"}, "review"),
    ("对侧主创合并失败", split(), {"locked_lead":True}, "split"),
]


def requests():
    for host in ("gpt", "gemini"):
        for idx,(goal,signals,extra,expected) in enumerate(CASES,1):
            opts = dict(extra)
            if idx==16 and host=="gemini":
                expected = None
            if idx==24:
                opts["lead"] = "gemini" if host=="gpt" else "gpt"
            yield idx, host, task(host=host, goal=goal, signals=signals, **opts), expected
