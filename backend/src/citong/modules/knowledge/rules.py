import re

RULE_VERSION = "heritage-review-hints-v1"
RULES = (
    (
        "automatic-approval",
        re.compile(r"自动(?:通过|签认|批准)|无需专家(?:签认|复核)"),
        "核对签认责任与实际操作记录。",
    ),
    (
        "risk-conclusion",
        re.compile(r"(?:确认|判定|认定)(?:为)?(?:安全|危房|高风险)|(?:绝对|完全)安全"),
        "风险结论需要授权人员结合现场证据形成。",
    ),
    (
        "treatment",
        re.compile(r"(?:立即|直接|必须)(?:用水泥灌浆|灌浆|喷砂|拆除|实施修缮)"),
        "核对材质、项目审批依据与专业意见。",
    ),
)
QUOTED = re.compile(r"“[^”]*”|「[^」]*」|‘[^’]*’|\"[^\"\n]*\"")
NEGATED = re.compile(r"(?:不得|不应|不可|不能|禁止|避免|无需|不要)\s*$")


def review_hints(value):
    hints = []
    for clause in re.split(r"[。；！？\n]", value):
        quotes = [m.span() for m in QUOTED.finditer(clause)]
        for code, pattern, message in RULES:
            for hit in pattern.finditer(clause):
                prefix = clause[: hit.start()]
                if NEGATED.search(prefix):
                    context = "negated"
                elif any(a <= hit.start() and hit.end() <= b for a, b in quotes):
                    context = "reported"
                else:
                    context = "assertion"
                hints.append(
                    {
                        "rule_id": code,
                        "matched": hit.group(),
                        "context": context,
                        "message": message,
                    }
                )
    return hints
