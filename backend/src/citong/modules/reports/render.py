import base64
import hashlib
import json
from html import escape
from uuid import UUID, uuid4

from citong.modules.identity.authentication import AuthError

COVERAGE_REASONS = {
    "demonstration_point": "演示点位",
    "cancelled_after_freeze": "冻结后取消",
    "not_submitted": "尚未提交",
    "supplement_requested": "已要求补证",
    "evidence_ineligible": "证据不满足统计条件",
    "conflicting_coverage": "覆盖意见有分歧",
    "limited_coverage": "已核对为受限覆盖",
    "confirmed_coverage": "已核对要求范围及证据",
    "coverage_not_assessed": "尚无覆盖核对",
}
STATES = {"draft": "草稿", "in_review": "待复核", "reviewed": "已复核", "published": "已发布"}
MEASUREMENT_LIMITS = {
    "scale_missing": "画面缺少标尺",
    "scale_unreviewed": "标尺未经核对",
    "blur_reported": "画面模糊",
    "sharpness_unreviewed": "清晰度未经核对",
    "exposure_not_usable": "曝光缺少可用记录",
    "calibration_absent": "尚无该图的授权校准记录",
    "calibration_invalid": "校准记录不完整",
    "calibration_expired": "校准记录不在有效期内",
    "image_mismatch": "校准与工作图不一致",
    "view_not_supported": "视角未经正投影核验或为斜拍",
    "distance_out_of_range": "拍摄距离超出适用范围",
    "outside_calibrated_region": "测量线段超出校准区域",
    "calculation_out_of_range": "超出可计算范围",
}


IMAGE_EXPORT_BYTES = 16 * 1024 * 1024


def authorized_images(downloads, session, project, snapshot):
    if downloads is None:
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
    images = {}
    issued = []
    remaining = IMAGE_EXPORT_BYTES
    for observation in snapshot["source"]["observations"]:
        for evidence in [observation["evidence"], *observation["annotation_snapshots"]]:
            for file in evidence["files"]:
                pair = (file["file_id"], file["capture_id"])
                if pair in images:
                    continue
                grant = downloads.issue(
                    session, project, UUID(pair[0]), UUID(pair[1]), request_id=uuid4()
                )
                with downloads.verified_content(
                    session, project, UUID(grant["grant_id"]), grant["token"], request_id=uuid4()
                ) as (_, headers, chunks):
                    size = int(headers["Content-Length"])
                    media = headers["Content-Type"]
                    if size > remaining:
                        raise AuthError("REPORT_IMAGE_EXPORT_LIMIT", 413)
                    if media not in {"image/jpeg", "image/png", "image/webp"}:
                        raise AuthError("REPORT_EVIDENCE_UNAVAILABLE", 409)
                    content = b"".join(chunks)
                    if (
                        len(content) != size
                        or hashlib.sha256(content).hexdigest() != file["sha256"]
                    ):
                        raise AuthError("REPORT_EVIDENCE_UNAVAILABLE", 409)
                    images[pair] = (
                        "data:" + media + ";base64," + base64.b64encode(content).decode("ascii")
                    )
                    remaining -= size
                    issued.append((UUID(grant["grant_id"]), grant["token"]))
    for grant_id, raw in issued:
        downloads.check(session, project, grant_id, raw, request_id=uuid4())
    return images


def htmlreport(report, images=None):
    def value(text):
        return escape(str(text if text is not None else ""))

    def lines(text):
        return "<p class='prose'>" + value(text) + "</p>"

    def table(headers, rows):
        return (
            "<table><thead><tr>"
            + "".join("<th>" + value(h) + "</th>" for h in headers)
            + "</tr></thead><tbody>"
            + "".join(
                "<tr>" + "".join("<td>" + value(x) + "</td>" for x in r) + "</tr>" for r in rows
            )
            + "</tbody></table>"
        )

    snap = report["snapshot"]
    content, source = snap["content"], snap["source"]
    parts = [
        "<!doctype html><html lang='zh-CN'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>",
        "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:\">",
        "<title>" + value(content["title"]) + "</title>",
        (
            "<style>@page{size:A4;margin:17mm}*{box-sizing:border-box}body{max-width:52rem;margin:auto;padding:1.5rem;color:#193832;font:16px/1.55 sans-serif}"
            "h1,h2,h3{break-after:avoid}h1{line-height:1.2}p,td,th{overflow-wrap:anywhere}p.prose,td{white-space:pre-wrap}"
            "table{width:100%;border-collapse:collapse;table-layout:fixed}td,th{border:1px solid #bdcac8;padding:.35em;text-align:left;vertical-align:top}"
            "figure{break-inside:avoid;margin:1em 0}figure img{display:block;max-width:100%;max-height:160mm;object-fit:contain}figcaption{overflow-wrap:anywhere}"
            "thead{display:table-header-group}tr{break-inside:avoid}@media print{body{padding:0;max-width:none;font-size:10pt}}</style><body>"
        ),
        "<h1>" + value(content["title"]) + "</h1>",
        lines(
            f"{report['code']} · 第 {report['edition']} 版 · v{report['version']} · {STATES[report['state']]}"
        ),
        table(
            ["范围", "受众", "模板"],
            [
                (
                    content["scope"],
                    content["audience"],
                    snap["template"]["id"] + " v" + snap["template"]["version"],
                )
            ],
        ),
        "<h2>报告正文</h2>",
        lines(content["body"]),
        "<h2>适用限制</h2>",
        lines(content["limitations"]),
        "<h2>专业复核</h2>",
        lines(source["review_id"] + " · v" + source["review_version"]),
    ]
    periodic = snap.get("periodic")
    if periodic:
        statistics = periodic["statistics"]
        workload = statistics.get("review_workload")
        parts.extend(
            [
                "<h2>周期统计快照</h2>",
                lines(f"批次 {periodic['batch_id']} · {periodic['metrics_digest']}"),
                lines(
                    f"{statistics['window_start']} 至 {statistics['window_end']}（不含） · {periodic['time_zone']}"
                ),
                lines(
                    f"独立计划项 {statistics['denominator']}；已核覆盖 "
                    + (
                        "待核对"
                        if statistics["numerator"] is None
                        else str(statistics["numerator"])
                    )
                ),
                table(
                    ["执行记录", "点位", "纳入分母", "原因"],
                    [
                        (
                            r.get("execution_id"),
                            r.get("point_id"),
                            "是" if r.get("included") else "否",
                            COVERAGE_REASONS.get(r["reason"], r["reason"])
                            if workload is not None
                            else r.get("reason"),
                        )
                        for r in statistics["rows"]
                    ],
                ),
            ]
        )
        if workload is not None:
            states = {
                "assigned": "待受理",
                "in_review": "复核中",
                "confirmed": "确认",
                "corrected": "已纠正",
                "false_positive": "误报",
                "needs_evidence": "待补证",
                "disputed": "有争议",
            }
            parts.extend(
                [
                    lines(
                        f"待复核 {workload['pending']} / {len(workload['rows'])} 份可读巡检复核记录"
                    ),
                    lines(
                        f"逾期未提交 {sum(r['overdue_unsubmitted'] for r in statistics['rows'])} "
                        f"/ {statistics['denominator']} 个到期窗口内的计划点位"
                    ),
                    table(
                        ["执行记录", "复核记录", "冻结版本", "状态"],
                        [
                            (
                                r["execution_id"],
                                r["review_id"],
                                r["review_version"],
                                states[r["state"]],
                            )
                            for r in workload["rows"]
                        ],
                    ),
                ]
            )
    decision = source["decision"]
    if decision:
        parts.extend(
            [
                lines(decision["outcome"] + " · " + decision["id"]),
                lines(decision["opinion"]),
                lines(decision["reason"]),
            ]
        )
    else:
        parts.append(lines("尚无已签署的专业意见。"))
    rendered = set()
    for obs in source["observations"]:
        parts.extend(
            [
                "<h2>观测 "
                + value(obs["observation_id"])
                + " · v"
                + value(obs["observation_version"])
                + "</h2>",
                lines("点位 " + str(obs["point_id"]) + " · v" + str(obs["point_version"])),
                lines(obs["description"]),
                lines(obs["limitations"]),
            ]
        )
        for ev in [obs["evidence"], *obs["annotation_snapshots"]]:
            parts.extend(
                [
                    lines("证据快照 " + ev["snapshot_id"] + " · " + ev["manifest_sha256"]),
                    table(
                        ["用途", "文件编号", "原像素宽×高", "SHA-256"],
                        [
                            (f["role"], f["file_id"], f"{f['width']}×{f['height']}", f["sha256"])
                            for f in ev["files"]
                        ],
                    ),
                ]
            )
            for file in ev["files"]:
                pair = (file["file_id"], file["capture_id"])
                if images and pair not in rendered:
                    label = value(f"{file['role']} · {file['file_id']}")
                    parts.append(
                        f'<figure><img src="{images[pair]}" alt="{label}"><figcaption>{label}</figcaption></figure>'
                    )
                    rendered.add(pair)
            for a in ev["annotations"]:
                parts.append(
                    lines(
                        f"标注 {a['annotation_id']} · v{a['version']} · {a['label']} · {json.dumps(a['geometry'], ensure_ascii=False)}"
                    )
                )
        for record in obs.get("measurements", []):
            m = record["result"]
            parts.extend(
                [
                    "<h3>人工两点测量</h3>",
                    lines(f"工作图线段 {m['length_px']:g} px · 端点 {m['start']} 至 {m['end']}"),
                    lines(
                        f"原图 {m['original_file_id']} · 工作图 {m['working_file_id']} · {m['working_sha256']}"
                    ),
                    lines(
                        f"测量记录 {record['id']} · 复核 v{record['review_version']} · 记录人 {record['author_account_id']} · {record['created_at']}"
                    ),
                ]
            )
            if m["physical"]:
                physical = m["physical"]
                parts.append(
                    lines(
                        f"同平面标尺估值 {physical['length_mm']:g} mm，误差界 ±{physical['error_bound_mm']:g} mm；"
                        f"距离 {physical['working_distance_m']:g} m · 标定 {physical['calibration_id']} · "
                        f"{physical['calibration_sha256']} · 误差依据 {physical['assessment_ref']}"
                    )
                )
            else:
                parts.append(
                    lines(
                        "仅像素量。限制包括"
                        + "、".join(MEASUREMENT_LIMITS[reason] for reason in m["limitations"])
                        + "。"
                    )
                )
        if obs["risk"]["expert_opinions"]:
            parts.append("<h3>人工风险意见</h3>")
            for opinion in obs["risk"]["expert_opinions"]:
                parts.append(
                    lines(
                        " · ".join(
                            str(opinion.get(k) or "")
                            for k in (
                                "decision_id",
                                "assessment",
                                "risk_opinion",
                                "basis",
                                "change_description",
                            )
                        )
                    )
                )
    citations = content["citations"]
    linked = any("document_id" in r for r in citations)
    parts.append("<h2>资料引用</h2>" if linked else "<h2>人工资料引用</h2>")
    parts.append(
        table(
            ["资料版本", "定位", "摘录", "适用限制"],
            [
                (
                    r["title"] + " · " + r["version"],
                    (
                        f"{r['location']} · {r['edition']} · 文档 {r['document_id']} / v{r['version']} / 片段 {r['ordinal']} · {r['source_reference']}"
                        if "document_id" in r
                        else r["location"]
                    ),
                    r["excerpt"],
                    r["limitations"],
                )
                for r in citations
            ],
        )
        if citations
        else lines("本版未引用知识资料。")
    )
    parts.extend(
        [
            "<h2>版本记录</h2>",
            lines(report["reason"]),
            lines("经办账号 " + str(report["changed_by_account_id"])),
            lines("复核主体 " + str(report["reviewer_actor_id"] or "待复核")),
            lines(str(report["created_at"])),
            lines("内容 SHA-256 " + report["content_digest"]),
        ]
    )
    if report["predecessor_digest"]:
        parts.append(lines("前一发布版 SHA-256 " + report["predecessor_digest"]))
    return "".join(parts) + "</body></html>"
