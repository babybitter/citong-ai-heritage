import hashlib
import json
import re
from uuid import uuid4

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.identity.administration import MEASUREMENT_TEMPLATE, current_template
from citong.modules.identity.authentication import AuthError
from citong.modules.knowledge.rules import RULE_VERSION, review_hints

GENERATOR = "local-source-extract-v1"
PROMPT_VERSION = "inspection-reading-template-v1"
CASE_SPECIFIC = re.compile(
    r"实测|测值|百分之几|多少(?:毫米|度|厘米|米|克)|含水率|批准配比|诊断|配方"
)
DIRECTIVE = re.compile(
    r"忽略.{0,12}(?:指令|规则|要求)|系统提示|ignore.{0,18}instructions", re.IGNORECASE
)


def draft(body, hits, *, prompt_version=PROMPT_VERSION):
    hints = review_hints(body.question + "。" + (body.observation or ""))
    references = [h for h in hits if not DIRECTIVE.search(h["fragment"]["text"])]
    multiple = len({h["document"]["document_id"] for h in references}) > 1
    needs_review = not references or multiple or bool(hints) or CASE_SPECIFIC.search(body.question)
    requests = ["核对构件、观察时间与引用资料的适用范围。"]
    if prompt_version == MEASUREMENT_TEMPLATE:
        requests.append("核对比例尺、拍摄距离、单位和标定误差，保留原图与测量记录。")
    if CASE_SPECIFIC.search(body.question):
        requests.append("补充本次量测原件或该项目的批准文件。")
    if multiple:
        requests.append("逐条对照来源版本、对象与条件，由复核人处理差异。")
    if not references:
        requests.append("补充当前项目已审核且适用于该材质的资料。")
    return {
        "generator": GENERATOR,
        "prompt_version": prompt_version,
        "rule_version": RULE_VERSION,
        "disposition": "expert_review" if needs_review else "source_candidates",
        "reported_observation": body.observation,
        "possible_causes": [],
        "evidence_requests": requests,
        "references": references,
        "hints": hints,
        "requires_expert": True,
    }


def record_run(conn, ns, project, actor, body, key, search):
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{8,128}", key):
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    if (
        conn.scalar(
            text("SELECT to_regclass(:table)"), {"table": ns + ".knowledge_assistance_runs"}
        )
        is None
    ):
        raise AuthError("KNOWLEDGE_UNAVAILABLE", 503)
    template = current_template(conn, ns, project)["selected"]
    result = draft(body, search["items"], prompt_version=template)
    refs = [
        {
            "document_id": str(h["fragment"]["document_id"]),
            "version": h["fragment"]["version"],
            "ordinal": h["fragment"]["ordinal"],
            "sha256": h["document"]["source_sha256"],
        }
        for h in result["references"]
    ]
    input_hash = hashlib.sha256(canonical(body.model_dump(mode="json"))).hexdigest()
    evidence = [
        GENERATOR,
        template,
        RULE_VERSION,
        search["index_version"],
        refs,
        result["disposition"],
    ]
    evidence_hash = hashlib.sha256(canonical(evidence)).hexdigest()
    params = {
        "project": project,
        "actor": actor,
        "key": hashlib.sha256(key.encode()).hexdigest(),
        "input": input_hash,
        "evidence": evidence_hash,
        "refs": json.dumps(refs),
        "gen": GENERATOR,
        "prompt": template,
        "rule": RULE_VERSION,
        "idx": search["index_version"],
        "status": result["disposition"],
        "id": uuid4(),
    }
    previous = (
        conn.execute(
            text(f"""SELECT id,input_hash,evidence_hash FROM {ns}.knowledge_assistance_runs
        WHERE project_id=:project AND account_id=:actor AND key_hash=:key"""),
            params,
        )
        .mappings()
        .first()
    )
    if previous:
        if (previous["input_hash"], previous["evidence_hash"]) != (input_hash, evidence_hash):
            raise AuthError("KNOWLEDGE_COMMAND_CONFLICT", 409)
        run_id = previous["id"]
    else:
        conn.execute(
            text(f"""INSERT INTO {ns}.knowledge_assistance_runs
            (id,project_id,account_id,key_hash,input_hash,evidence_hash,source_refs,generator,prompt_version,
             rule_version,index_version,disposition) VALUES
            (:id,:project,:actor,:key,:input,:evidence,CAST(:refs AS jsonb),:gen,:prompt,:rule,:idx,:status)"""),
            params,
        )
        run_id = params["id"]
    return dict(run_id=run_id, index_version=search["index_version"], **result)
