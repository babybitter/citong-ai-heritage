from collections import deque
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Key = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[a-z][a-z0-9_]*$")]
Note = Annotated[str, Field(min_length=1, max_length=2000, pattern=r".*\S.*")]
Family = Literal["routine_inspection", "evidence_review", "repeat_followup"]
Role = Literal["inspector", "expert", "manager", "system"]
Evidence = Literal[
    "task",
    "observation",
    "image_snapshot",
    "limitation",
    "supplement_request",
    "review_decision",
    "followup_feedback",
    "escalation",
]
Fact = Literal["access", "evidence", "decision", "trend", "feedback"]
VALUES = {
    "access": {"available", "unreachable"},
    "evidence": {"complete", "missing"},
    "decision": {"confirmed", "supplement", "escalate"},
    "trend": {"persistent", "uncertain", "stable"},
    "feedback": {"received", "missing"},
}


class GraphIssue(ValueError):
    def __init__(self, code: str, *location: str | int):
        super().__init__(code)
        self.location = location


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Compare(Closed):
    op: Literal["eq", "ne"]
    fact: Fact
    value: str

    @model_validator(mode="after")
    def typed(self):
        if self.value not in VALUES[self.fact]:
            raise ValueError("unknown_value_for_fact")
        return self


class Edge(Closed):
    target: Key
    when: Compare | None = None


class Step(Closed):
    id: Key
    title: Note
    kind: Literal["work", "check", "expert_review", "end"]
    owner: Role
    required_evidence: Annotated[list[Evidence], Field(min_length=1, max_length=10)]
    completion: Note
    deadline_hours: Annotated[int, Field(ge=1, le=8760)]
    exception: Note
    edges: Annotated[list[Edge], Field(max_length=8)]
    outcome: Literal["finished", "blocked", "returned", "escalated"] | None = None
    resume_at: Key | None = None

    @model_validator(mode="after")
    def enforce_boundary(self):
        if len(set(self.required_evidence)) != len(self.required_evidence):
            raise ValueError("duplicate_evidence")
        if self.kind == "end":
            if (
                self.edges
                or self.outcome is None
                or (self.resume_at is not None and self.outcome not in {"returned", "blocked"})
            ):
                raise ValueError("invalid_terminal_step")
        elif (
            self.outcome is not None
            or self.resume_at is not None
            or not self.edges
            or self.edges[-1].when is not None
            or any(e.when is None for e in self.edges[:-1])
        ):
            raise ValueError("step_needs_exactly_one_final_fallback")
        if self.kind == "expert_review" and (
            self.owner != "expert" or "review_decision" not in self.required_evidence
        ):
            raise ValueError("expert_review_requires_responsible_expert_and_decision")
        if (self.owner == "system") != (self.kind == "check"):
            raise ValueError("automated_step_must_be_an_evidence_check")
        if (
            any(e.when and e.when.fact == "decision" for e in self.edges)
            and self.kind != "expert_review"
        ):
            raise ValueError("professional_branch_requires_expert_step")
        facts = {e.when.fact for e in self.edges if e.when}
        if len(facts) > 1:
            raise ValueError("one_fact_per_branch_step")
        if facts:
            remaining = set(VALUES[next(iter(facts))])
            for i, edge in enumerate(self.edges[:-1]):
                matches = {v for v in remaining if (v == edge.when.value) == (edge.when.op == "eq")}
                if not matches:
                    raise GraphIssue("shadowed_or_duplicate_branch", "edges", i, "when")
                remaining -= matches
            if not remaining:
                raise ValueError("unreachable_fallback")
        return self


class TemplateDefinition(Closed):
    family: Family
    name: Note
    applicable_scope: Note
    professional_scope: Annotated[
        str, Field(min_length=1, max_length=128, pattern=r"^[a-z][a-z0-9_.:-]*$")
    ]
    source_basis: Annotated[list[Note], Field(min_length=1, max_length=12)]
    start: Key
    steps: Annotated[list[Step], Field(min_length=2, max_length=40)]

    @model_validator(mode="after")
    def graph(self):
        steps = {s.id: s for s in self.steps}
        positions = {s.id: i for i, s in enumerate(self.steps)}
        if len(steps) != len(self.steps):
            first = next(i for i, s in enumerate(self.steps) if positions[s.id] != i)
            raise GraphIssue("duplicate_step", "steps", positions[self.steps[first].id], "id")
        if self.start not in steps:
            raise GraphIssue("invalid_start", "start")
        visited = set()
        done = set()

        def walk(key):
            if key in visited:
                raise GraphIssue("cycle", "steps", positions[key], "edges")
            if key in done:
                return
            visited.add(key)
            node = steps[key]
            for i, e in enumerate(node.edges):
                if e.target not in steps:
                    raise GraphIssue(
                        "unknown_target", "steps", positions[key], "edges", i, "target"
                    )
                walk(e.target)
            if node.resume_at and (
                node.resume_at not in steps or steps[node.resume_at].kind == "end"
            ):
                raise GraphIssue("invalid_resume", "steps", positions[key], "resume_at")
            visited.remove(key)
            done.add(key)

        walk(self.start)
        if done != set(steps):
            first = next(key for key in steps if key not in done)
            raise GraphIssue("unreachable_step", "steps", positions[first], "id")
        if not any(s.kind == "end" and s.outcome == "finished" for s in self.steps):
            raise GraphIssue("missing_completion_exit", "steps")
        required = {
            "routine_inspection": {"task", "observation", "image_snapshot", "limitation"},
            "evidence_review": {"supplement_request", "observation", "image_snapshot"},
            "repeat_followup": {"followup_feedback", "image_snapshot", "escalation"},
        }[self.family]
        if not required.issubset({e for s in self.steps for e in s.required_evidence}):
            raise GraphIssue("missing_evidence_for_family", "steps")
        queue = deque([(self.start, False, False)])
        seen = set()
        while queue:
            key, worked, reviewed = queue.popleft()
            if (key, worked, reviewed) in seen:
                continue
            seen.add((key, worked, reviewed))
            n = steps[key]
            worked = worked or (n.kind == "work" and n.owner == "inspector")
            reviewed = reviewed or n.kind == "expert_review"
            if n.outcome == "finished" and not (worked and reviewed):
                raise GraphIssue("missing_human_gate", "steps", positions[key])
            queue.extend((e.target, worked, reviewed) for e in n.edges)
        return self

    def check_review_order(self):
        steps = {step.id: step for step in self.steps}
        entries = {self.start} | {step.resume_at for step in self.steps if step.resume_at}
        queue = deque((key, False, False) for key in entries)
        seen = set()
        while queue:
            key, has_work, confirmed = queue.popleft()
            state = (key, has_work, confirmed)
            if state in seen:
                continue
            seen.add(state)
            step = steps[key]
            if step.kind == "work" and step.owner == "inspector":
                has_work, confirmed = True, False
            if step.outcome == "finished" and not confirmed:
                position = next(i for i, n in enumerate(self.steps) if n.id == key)
                raise GraphIssue("missing_confirmation_after_latest_field_work", "steps", position)
            if step.kind == "expert_review":
                if any(edge.when and edge.when.fact == "decision" for edge in step.edges):
                    for decision in VALUES["decision"]:
                        target = next_step(step, {"decision": decision})
                        queue.append((target, has_work, has_work and decision == "confirmed"))
                    continue
                confirmed = False
            queue.extend((edge.target, has_work, confirmed) for edge in step.edges)


def parse_for_use(definition):
    graph = TemplateDefinition.model_validate(definition)
    graph.check_review_order()
    return graph


RULE_VERSION = "sop-enum-branch-v1"


def validate_facts(facts):
    if any(key not in VALUES or value not in VALUES[key] for key, value in facts.items()):
        raise ValueError("unsupported_sop_fact")
    return facts


def match_edge(step: Step, facts: dict):
    validate_facts(facts)
    for index, edge in enumerate(step.edges):
        if edge.when is None:
            return index, edge
        rule = edge.when
        if facts.get(rule.fact) not in VALUES[rule.fact]:
            raise ValueError("missing_or_invalid_fact_" + rule.fact)
        if (facts[rule.fact] == rule.value) == (rule.op == "eq"):
            return index, edge
    raise ValueError("terminal_step_has_no_successor")


def next_step(step: Step, facts: dict):
    return match_edge(step, facts)[1].target


def rule_trace(step, facts, evidence_refs):
    index, edge = match_edge(step, facts)
    return {
        "rule_version": RULE_VERSION,
        "from_step_id": step.id,
        "facts": facts,
        "evidence_refs": evidence_refs,
        "edge_index": index,
        "predicate": edge.when.model_dump(mode="json") if edge.when else None,
        "target": edge.target,
    }
