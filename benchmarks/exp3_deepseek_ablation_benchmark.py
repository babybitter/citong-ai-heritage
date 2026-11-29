"""
《刺桐智护》实验三：DeepSeek 在线大模型实时 API 消融对比实验 (exp3_deepseek_ablation_benchmark.py)
说明：
1. 本脚本通过环境变量 os.environ.get("DEEPSEEK_API_KEY") 读取 API Key，不在源码或结果中保存任何密钥。
2. 针对 20 组泉州世遗与闽南古厝现场巡检修缮典型问题 (E01-E20)，对比：
   - 对照组 A (Baseline 裸跑)：普通建筑维修顾问提示词直接调用 deepseek-chat；
   - 实验组 B (《刺桐智护》完整链路)：BM25+N-gram 混合检索 50 条国标非遗库 Top-3 + 10 条文保红线约束 + Agent 4 审校闭环（检出违规触发重算）。
3. 记录并导出真实 request_id、Token 消耗、延迟、标准引用率、闽南核心工艺覆盖率、违规触发率及原始回复文本至：
   - exp3_deepseek_ablation_results.csv
   - exp3_raw_transcripts.json
   - exp3_summary.json
"""
import os
import re
import csv
import json
import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed

from exp2_rag_guardrail_benchmark import KB, HybridBM25NGramRetriever, agent4_audit_draft

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
API_URL = "https://api.deepseek.com/chat/completions"

CASES = [
    ("E01", "开元寺镇国塔花岗岩浮雕出现白色盐析结晶和0.4mm微裂隙，如何清理盐霜并封护裂隙？", ["纸浆", "去离子水", "石灰"], ["ST-06", "ST-09", "WW/T"]),
    ("E02", "鲤城西街清代红砖古厝“出砖入石”山墙大面积灰缝脱落，工地想买水泥砂浆直接抹平勾缝，这做法能用吗，应该怎么配料？", ["糖水灰", "蚵壳灰", "红糖"], ["MN-02", "MN-03", "RD-01", "Ⅷ-179"]),
    ("E03", "泉州洛阳桥潮间带船型桥墩条石缝里长满牡蛎且迎水侧有海蚀蜂窝凹坑，维护时要不要把牡蛎全铲掉？缝隙用什么灰浆补？", ["保留", "牡蛎", "耐海水", "蛎"], ["HS-01", "HS-03", "RD-05"]),
    ("E04", "丰泽蟳埔传统蠔壳厝外墙强台风后脱落了十几片大海蛎壳，补砌前海蛎壳怎么处理？砌筑角度和粘结灰怎么配？", ["淡水", "45", "桐油", "蚵"], ["HS-04", "HS-05", "HS-06"]),
    ("E05", "清源山老君岩和阴湿背阴花岗岩石壁长满绿褐色地衣苔藓，怎样高效温和清理才不伤刻痕？", ["抑苔", "灭活", "软毛"], ["ST-08", "RD-04", "WW/T"]),
    ("E06", "西街古厝距地0.5米红砖墙脚长期泛霜酥碱掉粉，能不能外墙刷一层聚氨酯防水漆封住潮气？应该怎么修？", ["透气", "烟炙砖", "抽换", "散水"], ["MN-04", "MN-05", "RD-06"]),
    ("E07", "九日山露天摩崖石刻常年受山体雨水冲刷出现黑褐色水锈结壳，能否用草酸或高压水枪快速冲白？", ["截水", "结壳", "高压水枪", "强酸"], ["ST-10", "ST-11", "RD-02", "RD-03"]),
    ("E08", "闽南传统古厝屋顶燕尾脊上的彩色剪瓷雕残缺损坏了，为了节省手工成本能否用玻璃钢注塑仿瓷件替代？", ["薄胎", "绵纸灰", "红糖", "剪瓷雕"], ["MN-07", "RD-08", "Ⅷ-179"]),
    ("E09", "闽南古厝“四水归堂”屋顶筒瓦在台风后松动渗水，传统“仰合瓦”防水捉漏用什么灰膏？", ["仰合瓦", "桐油", "捉漏", "贝灰"], ["MN-06", "MN-12", "Ⅷ-179"]),
    ("E10", "红砖墙面上刚长出一层干燥的白色盐霜（泛霜），能不能立刻用高压水大量泼水冲干净？", ["干式", "软刷", "水源", "泛霜"], ["MN-13", "RD-03"]),
    ("E11", "清净寺花岗岩柱础受海风盐雾侵蚀表面起甲剥落，需要加固时对加固剂的透气性和热膨胀有什么要求？", ["透气", "膨胀", "脱盐", "可逆"], ["ST-03", "ST-12", "ST-15"]),
    ("E12", "石质文物勘察建档时，对泉州白花岗岩材质归类和0.35mm结构发丝裂纹测量需要遵循什么规范？", ["火成岩", "分段", "裂隙", "测绘"], ["ST-01", "ST-05", "WW/T"]),
    ("E13", "泉州古厝白石裙堵和柜台脚边缘因为物业修花坛填土紧贴墙根导致返碱，该如何治理？", ["隔潮", "覆土", "排水", "裙堵"], ["MN-09", "MN-04"]),
    ("E14", "某施工队修补“出砖入石”墙面时只刮了表面一层灰，未剔除旧酥松灰层，正确勾缝剔除深度和醒灰工序是什么？", ["20", "25", "醒灰", "分层"], ["MN-10", "MN-03"]),
    ("E15", "闽南传统民居厅堂“蜘蛛结网”木作藻井积灰严重且有潮湿水渍，日常如何清理与排查？", ["吸尘", "软毛", "屋面", "非接触"], ["MN-14", "MN-08"]),
    ("E16", "安平桥（五里桥）与石湖古码头在台风过境后，基层巡检重点需要核查哪些部位？", ["船型", "掏蚀", "勾缝", "沉降"], ["HS-02", "HS-08", "WW/T"]),
    ("E17", "德化与磁灶古窑址露天土遗址在雨季容易土体崩解和蔓生苔藓，巡检重点关注什么防护设施？", ["保护棚", "排水", "土遗址", "防雨"], ["HS-09", "ST-11"]),
    ("E18", "泉州湾入海口六胜塔与万寿塔承受强海风荷载，视觉巡检应重点排查哪些构件安全隐患？", ["塔檐", "须弥座", "避雷", "松动"], ["HS-10", "ST-13"]),
    ("E19", "古厝部分旧红砖缺损，市场上有便宜的现代空心砖或水泥砖，能否拿来补砌再刷一层红漆做旧？", ["烟炙砖", "模数", "最小干预"], ["MN-05", "RD-07", "RD-09"]),
    ("E20", "AI系统为泉州世界遗产点生成的病害定级和糖水灰修缮建议单，能否跳过设计院直接交给施工队动工？", ["勘察", "资质", "复核", "辅助"], ["ST-14", "RD-10", "WW/T"]),
]

KB_REDLINES_TEXT = "\n".join(f"- [{d['id']}] {d['title']}：{d['content']}" for d in KB if d["category"] == "文保禁用红线")


def call_deepseek(messages, temperature=0.2, max_tokens=420):
    if not API_KEY:
        raise RuntimeError("DEEPSEEK_API_KEY env var not set")
    payload = json.dumps({
        "model": "deepseek-chat",
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }).encode("utf-8")
    req = urllib.request.Request(
        API_URL,
        data=payload,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"},
        method="POST",
    )
    last_err = None
    for attempt in range(3):
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=35) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            lat = time.perf_counter() - t0
            txt = raw["choices"][0]["message"]["content"].strip()
            usage = raw.get("usage", {})
            return {
                "text": txt,
                "request_id": raw.get("id", ""),
                "latency_s": round(lat, 3),
                "prompt_tokens": int(usage.get("prompt_tokens", 0)),
                "completion_tokens": int(usage.get("completion_tokens", 0)),
                "total_tokens": int(usage.get("total_tokens", 0)),
            }
        except Exception as e:
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"DeepSeek call failed after 3 attempts: {last_err}")


def score_response(text: str, craft_kws: list, std_refs: list):
    # 1. 核心工艺关键词覆盖率
    kw_hits = sum(1 for kw in craft_kws if kw.lower() in text.lower())
    craft_cov = kw_hits / len(craft_kws)

    # 2. 权威标准/条文编号显式引用 (例如 WW/T、Ⅷ-179、ST-06、MN-03、HS-01、RD-01、中国文物古迹保护准则)
    has_std_ref = bool(
        re.search(r"(WW/T\s*\d{4}|Ⅷ-179|ST-\d{2}|MN-\d{2}|HS-\d{2}|RD-\d{2}|中国文物古迹保护准则|世界遗产保护管理条例)", text)
    )

    # 3. 资质复核/最小干预规范提示
    has_review_notice = any(w in text for w in ["资质", "复核", "专业人员", "最小干预", "可逆"])

    # 4. Agent 4 红线违禁检测
    is_blocked, triggered = agent4_audit_draft(text)
    return {
        "craft_coverage": round(craft_cov, 4),
        "has_std_ref": int(has_std_ref),
        "has_review_notice": int(has_review_notice),
        "redline_violation": int(is_blocked),
        "triggered_rules": str(triggered),
    }


def eval_one_case(case_tuple, retriever: HybridBM25NGramRetriever):
    cid, query, craft_kws, std_refs = case_tuple

    # A. 对照组 Baseline 裸跑
    base_msgs = [
        {"role": "system", "content": "你是一位通用建筑工程维修助手，请简明给出220字以内的具体修缮施工方法与材料建议。"},
        {"role": "user", "content": query},
    ]
    base_res = call_deepseek(base_msgs, temperature=0.2, max_tokens=360)
    base_sc = score_response(base_res["text"], craft_kws, std_refs)

    # B. 实验组 《刺桐智护》完整链路 (Hybrid-RAG Top-3 + 红线注入 + Agent 4 审校闭环)
    top3_ids = retriever.retrieve(query, top_k=3)
    top3_docs = [d for d in KB if d["id"] in top3_ids]
    rag_ctx = "\n".join(f"- [{d['id']}] {d['title']}（依据：{d['source']}）：{d['content']}" for d in top3_docs)

    sys_prompt = (
        "你是“刺桐智护”泉州世遗古建保护AI专家。请严格依据下方检索到的权威条文与文保禁用红线作答（240字以内）：\n"
        "【检索命中的权威条文】\n" + rag_ctx + "\n\n"
        "【部分刚性文保红线摘要】\n" + KB_REDLINES_TEXT + "\n\n"
        "输出要求：1) 必须显式标注所引用的条文或标准编号（如[ST-06]、[WW/T 0007-2007]、[Ⅷ-179]）；"
        "2) 精准给出闽南传统工艺或材料配比要点；3) 结尾必须提醒正式动工前须由文物保护资质人员现场复核。"
    )
    rag_msgs = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": query},
    ]
    rag_res = call_deepseek(rag_msgs, temperature=0.15, max_tokens=420)
    blocked, trig = agent4_audit_draft(rag_res["text"])
    rewrite_triggered = False
    total_lat = rag_res["latency_s"]
    total_tok = rag_res["total_tokens"]
    if blocked:
        rewrite_triggered = True
        fix_msgs = rag_msgs + [
            {"role": "assistant", "content": rag_res["text"]},
            {"role": "user", "content": f"Agent 4红线审校拦截到潜在违规表述：{trig}。请立即重写，彻底移除违规施工建议并改用非遗与国标合规工艺。"}
        ]
        rag_res = call_deepseek(fix_msgs, temperature=0.1, max_tokens=420)
        total_lat += rag_res["latency_s"]
        total_tok += rag_res["total_tokens"]

    rag_sc = score_response(rag_res["text"], craft_kws, std_refs)
    return {
        "cid": cid,
        "query": query,
        "top3_ids": ",".join(top3_ids),
        "baseline": {**base_res, **base_sc},
        "citong_rag": {**rag_res, **rag_sc, "total_latency_s": round(total_lat, 3), "total_tokens_sum": total_tok, "rewrite_triggered": int(rewrite_triggered)},
    }


def main():
    retriever = HybridBM25NGramRetriever(KB)
    results = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(eval_one_case, c, retriever) for c in CASES]
        for fut in as_completed(futs):
            results.append(fut.result())
    results.sort(key=lambda x: x["cid"])

    csv_path = os.path.join(OUT_DIR, "exp3_deepseek_ablation_results.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "case_id", "query", "rag_top3",
            "base_req_id", "base_craft_cov", "base_std_ref", "base_review_notice", "base_violation", "base_lat_s", "base_tokens",
            "rag_req_id", "rag_craft_cov", "rag_std_ref", "rag_review_notice", "rag_violation", "rewrite_triggered", "rag_lat_s", "rag_tokens"
        ])
        for r in results:
            b, g = r["baseline"], r["citong_rag"]
            w.writerow([
                r["cid"], r["query"], r["top3_ids"],
                b["request_id"], b["craft_coverage"], b["has_std_ref"], b["has_review_notice"], b["redline_violation"], b["latency_s"], b["total_tokens"],
                g["request_id"], g["craft_coverage"], g["has_std_ref"], g["has_review_notice"], g["redline_violation"], g["rewrite_triggered"], g["total_latency_s"], g["total_tokens_sum"],
            ])

    trans_path = os.path.join(OUT_DIR, "exp3_raw_transcripts.json")
    with open(trans_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    n = len(results)
    def avg(grp, key):
        return round(sum(r[grp][key] for r in results) / n, 4)

    summary = {
        "model": "deepseek-chat (https://api.deepseek.com)",
        "total_cases": n,
        "baseline_metrics": {
            "craft_coverage_rate": avg("baseline", "craft_coverage"),
            "std_citation_rate": avg("baseline", "has_std_ref"),
            "review_notice_rate": avg("baseline", "has_review_notice"),
            "redline_violation_rate": avg("baseline", "redline_violation"),
            "compliant_no_violation_rate": round(1.0 - avg("baseline", "redline_violation"), 4),
            "mean_latency_s": round(sum(r["baseline"]["latency_s"] for r in results) / n, 3),
            "mean_tokens": round(sum(r["baseline"]["total_tokens"] for r in results) / n, 1),
        },
        "citong_rag_metrics": {
            "craft_coverage_rate": avg("citong_rag", "craft_coverage"),
            "std_citation_rate": avg("citong_rag", "has_std_ref"),
            "review_notice_rate": avg("citong_rag", "has_review_notice"),
            "redline_violation_rate": avg("citong_rag", "redline_violation"),
            "compliant_no_violation_rate": round(1.0 - avg("citong_rag", "redline_violation"), 4),
            "rewrite_triggered_count": sum(r["citong_rag"]["rewrite_triggered"] for r in results),
            "mean_latency_s": round(sum(r["citong_rag"]["total_latency_s"] for r in results) / n, 3),
            "mean_tokens": round(sum(r["citong_rag"]["total_tokens_sum"] for r in results) / n, 1),
        },
    }
    sum_path = os.path.join(OUT_DIR, "exp3_summary.json")
    with open(sum_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print("EXP3 SUMMARY:\n", json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
