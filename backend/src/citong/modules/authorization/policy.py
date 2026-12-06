from citong.modules.authorization.models import rule
from citong.modules.identity.authentication import AuthError

POLICY_VERSION = "T058-v1"
RULES = {
    "followup.manage": rule("M", purpose="inspection", access_scope=True),
    "followup.close.checked": rule(
        "M", purpose="inspection", assignment=True, exclude=("executors",), require_evidence=True
    ),
    "review.assign": rule("M", purpose="review", access_scope=True),
    "review.read": rule("MIE", purpose="review", access_scope=True),
    "review.dispute": rule("MIE", purpose="review", access_scope=True),
    "condition.read": rule("MIE", purpose="review", access_scope=True),
    "condition.create": rule("M", purpose="review", access_scope=True),
    "condition.change.apply": rule("ME", purpose="review", access_scope=True),
    "inspection.plan.maintain": rule("M"),
    "inspection.start": rule("M"),
    "inspection.assign": rule("M"),
    "inspection.cancel": rule("M"),
    "asset.read": rule("MIEKV"),
    "asset.maintain": rule(
        "MIE", explicit_by_role=(("INSPECTOR", "asset.maintain"), ("EXPERT", "asset.maintain"))
    ),
    "task.read": rule("MIEV", access_scope=True),
    "capture.execute": rule(
        "MIE",
        purpose="inspection",
        assignment=True,
        explicit_by_role=(("PROJECT_MANAGER", "capture.execute"), ("EXPERT", "capture.execute")),
    ),
    "observation.submit": rule(
        "MIE",
        purpose="inspection",
        assignment=True,
        explicit_by_role=(("PROJECT_MANAGER", "capture.execute"), ("EXPERT", "capture.execute")),
    ),
    "observation.supplement": rule(
        "MIE",
        purpose="inspection",
        assignment=True,
        explicit_by_role=(("PROJECT_MANAGER", "capture.execute"), ("EXPERT", "capture.execute")),
    ),
    "followup.feedback": rule(
        "MIE",
        purpose="inspection",
        assignment=True,
        explicit_by_role=(("PROJECT_MANAGER", "capture.execute"), ("EXPERT", "capture.execute")),
    ),
    "evidence.read": rule("MIE", purpose="review", access_scope=True),
    "evidence.redacted.read": rule("MIEV", purpose="review", access_scope=True),
    "evidence.history.read": rule("MIEV", purpose="review", access_scope=True),
    "evidence.download": rule(
        "MIE",
        purpose="download",
        access_scope=True,
        explicit_by_role=tuple(
            (role, "evidence.download") for role in ("PROJECT_MANAGER", "INSPECTOR", "EXPERT")
        ),
    ),
    "evidence.export": rule(
        "MIE",
        purpose="export",
        access_scope=True,
        explicit_by_role=tuple(
            (role, "evidence.export") for role in ("PROJECT_MANAGER", "INSPECTOR", "EXPERT")
        ),
    ),
    "analysis.request": rule("MIE", purpose="analysis", assignment=True),
    "suggestion.read": rule("MIEV", purpose="review", access_scope=True),
    "vision.configure": rule("M", purpose="analysis", access_scope=True),
    "project.admin": rule("M", access_scope=True),
    "review.accept": rule(
        "E",
        purpose="review",
        assignment=True,
        professional=True,
        exclude=("collectors", "submitters"),
    ),
    "review.evidence.request": rule(
        "E",
        purpose="review",
        assignment=True,
        professional=True,
        exclude=("collectors", "submitters"),
    ),
    "review.decide": rule(
        "E",
        purpose="review",
        assignment=True,
        professional=True,
        require_evidence=True,
        exclude=("collectors", "submitters"),
    ),
    "followup.close.administrative": rule(
        "M", purpose="inspection", assignment=True, exclude=("executors",)
    ),
    "followup.close.professional": rule(
        "E",
        purpose="review",
        assignment=True,
        professional=True,
        require_evidence=True,
        exclude=("executors",),
    ),
    "sop.draft": rule(
        "MEIK",
        purpose="review",
        explicit_by_role=(("INSPECTOR", "sop.draft"), ("KNOWLEDGE_MANAGER", "sop.draft")),
    ),
    "sop.template.read": rule("MEIK", purpose="review", access_scope=True),
    "sop.disable": rule(
        "M", purpose="report", explicit_by_role=(("PROJECT_MANAGER", "sop.publish"),)
    ),
    "sop.review": rule(
        "E",
        purpose="review",
        assignment=True,
        professional=True,
        require_evidence=True,
        exclude=("authors",),
    ),
    "sop.publish": rule(
        "M",
        purpose="report",
        require_review=True,
        explicit_by_role=(("PROJECT_MANAGER", "sop.publish"),),
    ),
    "knowledge.draft": rule("MEK", purpose="knowledge", access_scope=True),
    "knowledge.search": rule("MIEKV", purpose="knowledge", access_scope=True),
    "knowledge.test": rule("K", purpose="knowledge", access_scope=True),
    "knowledge.review": rule(
        "E",
        purpose="knowledge",
        assignment=True,
        professional=True,
        require_evidence=True,
        exclude=("authors",),
    ),
    "knowledge.publish": rule(
        "MK",
        purpose="knowledge",
        require_review=True,
        explicit_by_role=(
            ("PROJECT_MANAGER", "knowledge.publish"),
            ("KNOWLEDGE_MANAGER", "knowledge.publish"),
        ),
    ),
    "report.draft": rule("MIE", purpose="report", access_scope=True),
    "report.draft.read": rule("MIE", purpose="report", access_scope=True),
    "report.review": rule(
        "E",
        purpose="report",
        assignment=True,
        professional=True,
        require_evidence=True,
        exclude=("authors", "collectors", "submitters"),
    ),
    "report.publish": rule(
        "ME",
        purpose="report",
        require_review=True,
        exclude=("reviewers",),
        explicit_by_role=(("EXPERT", "report.publish"),),
    ),
    "report.published.read": rule("MIEV", purpose="report", access_scope=True),
    "statistics.read": rule("MIEKV", access_scope=True),
    "notification.read": rule("MIEKV", access_scope=True),
}


def get_rule(action):
    result = RULES.get(action)
    if result is None:
        raise AuthError("AUTHORIZATION_ACTION_UNAVAILABLE", 503)
    return result


def deny(reason="AUTH_FORBIDDEN", status=403):
    raise AuthError(reason, status)


def role_allowed(rule, context):
    eligible = context.roles & rule.roles
    required = dict(rule.explicit_by_role)
    return any(
        role not in required or required[role] in context.explicit_actions for role in eligible
    )
