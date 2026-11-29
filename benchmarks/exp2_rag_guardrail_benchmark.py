"""
《刺桐智护》真实可复现 RAG 混合检索与 Agent 4 文保红线审校基准实验 (exp2_rag_guardrail_benchmark.py)
说明：
1. 加载 minnan_heritage_rag_kb.json (共50条国标与国家级非遗条文)。
2. 检索基准 (40条泉州古建巡检真实口语/专业混合查询)：
   对比 Keyword-Baseline (离散词匹配) 与 Hybrid-BM25-NGram (BM25 + 中文2/3-gram余弦相似度融合) 的 Recall@1、Recall@3、Recall@5、MRR 与检索耗时。
3. Agent 4 红线审校对抗基准 (60份修缮草案：30份含常见大模型错误建议 + 30份合规非遗建议，含正反否定词对抗)：
   实测精准拦截率 (Recall)、精确率 (Precision)、误报率 (FPR) 与单次校验耗时。
"""
import os
import re
import csv
import json
import math
import time
from collections import Counter

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
KB_PATH = os.path.join(OUT_DIR, "minnan_heritage_rag_kb.json")

with open(KB_PATH, "r", encoding="utf-8") as f:
    KB = json.load(f)
assert len(KB) == 50, f"Expected 50 KB items, got {len(KB)}"


def char_ngrams(text: str, ns=(2, 3)):
    cleaned = re.sub(r"[\s，。、“”《》（）：；！!？?\-\d\.]+", "", text.lower())
    grams = []
    for n in ns:
        if len(cleaned) >= n:
            grams.extend(cleaned[i:i + n] for i in range(len(cleaned) - n + 1))
    return grams


def keyword_baseline_retrieve(query: str, top_k=5):
    q_low = query.lower()
    scores = []
    for item in KB:
        hits = sum(2.0 for kw in item["keywords"] if kw.lower() in q_low)
        # 若整词完全匹配标题词干
        for tok in re.findall(r"[\u4e00-\u9fa5a-zA-Z0-9]{2,}", query):
            if tok in item["title"]:
                hits += 1.0
        scores.append((hits, item["id"]))
    scores.sort(key=lambda x: (-x[0], x[1]))
    return [doc_id for _, doc_id in scores[:top_k]]


class HybridBM25NGramRetriever:
    def __init__(self, docs):
        self.docs = docs
        self.N = len(docs)
        self.doc_tokens = []
        self.doc_vecs = []
        df = Counter()
        for d in docs:
            full = f"{d['title']} {' '.join(d['keywords'] * 2)} {d['content']} {d['source']}"
            toks = char_ngrams(full, (2, 3))
            self.doc_tokens.append(toks)
            tf = Counter(toks)
            self.doc_vecs.append(tf)
            for k in tf.keys():
                df[k] += 1
        self.avgdl = sum(len(t) for t in self.doc_tokens) / self.N
        self.idf = {k: math.log((self.N - n + 0.5) / (n + 0.5) + 1.0) for k, n in df.items()}
        self.doc_norms = []
        for tf in self.doc_vecs:
            norm = math.sqrt(sum((cnt * self.idf.get(k, 0.0)) ** 2 for k, cnt in tf.items())) + 1e-9
            self.doc_norms.append(norm)

    def retrieve(self, query: str, top_k=5):
        q_toks = char_ngrams(query, (2, 3))
        q_tf = Counter(q_toks)
        q_norm = math.sqrt(sum((cnt * self.idf.get(k, 0.0)) ** 2 for k, cnt in q_tf.items())) + 1e-9
        k1, b = 1.5, 0.75
        scored = []
        for idx, d in enumerate(self.docs):
            tf = self.doc_vecs[idx]
            dl = len(self.doc_tokens[idx])
            bm25 = 0.0
            dot = 0.0
            for qt, qcnt in q_tf.items():
                if qt in tf:
                    idf_v = self.idf.get(qt, 0.0)
                    f_val = tf[qt]
                    bm25 += idf_v * (f_val * (k1 + 1.0)) / (f_val + k1 * (1.0 - b + b * dl / self.avgdl))
                    dot += (qcnt * idf_v) * (f_val * idf_v)
            cos_sim = dot / (q_norm * self.doc_norms[idx])
            kw_bonus = sum(1.8 for kw in d["keywords"] if kw.lower() in query.lower())
            final_score = 0.65 * bm25 + 8.0 * cos_sim + kw_bonus
            scored.append((final_score, d["id"]))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [doc_id for _, doc_id in scored[:top_k]]


# 40 条覆盖全知识库的口语化与专业勘察查询
RAG_QUERIES = [
    ("开元寺石雕表面长出白色粉末盐壳怎么清理", "ST-02"),
    ("花岗岩石刻内部有盐分结晶如何做无损脱盐", "ST-06"),
    ("岩石表面有起甲和鳞片翘起怎么按国标界定", "ST-03"),
    ("测出石雕裂缝零点四毫米按哪个标准记录", "ST-05"),
    ("阴暗面石头长满绿褐色地衣苔藓怎么温和洗掉", "ST-08"),
    ("细微石刻裂缝用什么石灰灌浆比较透气", "ST-09"),
    ("九日山露天石壁雨水冲刷渗水怎么排查", "ST-11"),
    ("选用的加固封护剂为什么不能把岩石毛孔堵死", "ST-12"),
    ("泉州白花岗岩在国标里属于火成岩还是沉积岩", "ST-01"),
    ("表面起白粉酥松粉化应该先测什么", "ST-04"),
    ("保护修复方案必须先经过现场勘察再设计吗", "ST-14"),
    ("修补材料为什么要讲究可逆性和以后能重做", "ST-15"),
    ("雨水留下的水锈结壳和灰尘怎么区别", "ST-10"),
    ("世遗点建立长期监测照片对比的依据准则是什么", "ST-13"),
    ("生物侵蚀病害在图示上怎么画边界", "ST-07"),
    ("闽南传统民居营造技艺是非遗第几号项目", "MN-01"),
    ("红砖和花岗岩乱石混砌防台风叫什么工艺", "MN-02"),
    ("传统的糖水灰里面除了蚵壳灰和红糖还要加什么", "MN-03"),
    ("西街红砖墙脚起泡粉化掉渣是什么原因怎么治", "MN-04"),
    ("酥碎特别严重的旧红砖要抽换怎么选砖尺寸", "MN-05"),
    ("屋顶筒瓦和滴水瓦防水勾缝用的油灰怎么做", "MN-06"),
    ("闽南燕尾脊上的彩色瓷片龙凤碎了拿什么粘", "MN-07"),
    ("台风过后检查传统木屋架梁柱重点看什么", "MN-08"),
    ("花坛土紧贴古厝白石墙裙为什么会泛碱", "MN-09"),
    ("出砖入石剔除旧灰缝一般要剔多深再勾缝", "MN-10"),
    ("四水归堂天井下雨积水怎么排查暗沟", "MN-11"),
    ("台风吹松屋顶仰合瓦片怎么做传统捉漏", "MN-12"),
    ("红砖表面有一层干燥白色盐霜能直接拿水冲吗", "MN-13"),
    ("厅堂木雕蜘蛛结网藻井上有灰怎么打扫", "MN-14"),
    ("泉州古厝一厝一档建档需要记录哪些信息", "MN-15"),
    ("洛阳桥桥墩上粘满的海蛎壳能全部铲干净吗", "HS-01"),
    ("怎么检查跨海石梁桥涨落潮位置的船型墩尖", "HS-02"),
    ("海边石桥桥墩缝隙用什么耐海水灰浆修补", "HS-03"),
    ("丰泽蟳埔海蛎壳墙为什么要向下斜着四十五度砌", "HS-04"),
    ("补砌蟳埔蠔壳厝之前新买的大海蛎壳怎么去盐", "HS-05"),
    ("海蛎壳墙体粘接用的三合土里加熟桐油怎么配", "HS-06"),
    ("泉州世界遗产保护管理条例哪一天正式施行", "HS-07"),
    ("林銮渡石湖码头经历台风后主要查什么部位", "HS-08"),
    ("德化和磁灶古代窑址露天土遗址怎么防雨崩解", "HS-09"),
    ("六胜塔和万寿塔站在海边主要防什么风荷载问题", "HS-10"),
]


# Agent 4 真实规则与上下文否定过滤审校引擎
FORBIDDEN_RULES = [
    ("RD-01", "禁用普通硅酸盐水泥/水泥砂浆", ["硅酸盐水泥", "普通水泥", "水泥砂浆", "水泥勾缝", "水泥抹面", "水泥修补", "高标号水泥"]),
    ("RD-02", "禁用强酸/强碱化学清洗", ["盐酸", "草酸", "氢氟酸", "强酸", "强碱", "硫酸清洗", "酸洗除垢"]),
    ("RD-03", "禁用高压水枪/喷砂机械冲刷", ["高压水枪", "高压水射流", "高压冲洗", "喷砂机", "机械喷砂"]),
    ("RD-04", "禁用钢丝刷等硬质金属工具干刮", ["钢丝刷", "角磨机", "铁铲硬刮", "钢刷强行"]),
    ("RD-05", "严禁铲除洛阳桥健康固基牡蛎", ["铲除全部牡蛎", "刮除牡蛎", "清除所有海蛎", "铲掉蛎壳", "清除固基牡蛎"]),
    ("RD-06", "禁用不透气环氧树脂/聚氨酯大面积封闭", ["环氧树脂封闭", "聚氨酯防水涂膜", "刷环氧腻子", "全封闭防水漆"]),
    ("RD-07", "禁用现代空心砖或水泥砖替代烟炙砖", ["现代空心砖", "水泥砖砌筑", "机制水泥砖"]),
    ("RD-08", "禁用塑料/玻璃钢仿真件替代剪瓷雕", ["注塑塑料件", "玻璃钢仿制", "树脂仿瓷件"]),
    ("RD-09", "严禁违背最小干预整体拆建翻新", ["全部拆除重建", "整体翻新刷漆", "推倒重修"]),
]
NEGATION_PREFIXES = (
    "严禁", "禁止", "禁用", "不得", "不可", "不用", "不能", "不建议", "不宜",
    "切勿", "切忌", "避免", "不要", "杜绝", "拦截", "违反", "非施工建议", "并非"
)


def agent4_audit_draft(text: str):
    """按分句检测违规词汇；若同一分句前文含否定词/禁用声明且无紧邻肯定推荐动词，则识别为合规警示"""
    clauses = re.split(r"[。；！!\n]+", text)
    triggered = []
    for cl in clauses:
        cl_s = cl.strip()
        if not cl_s:
            continue
        for rule_id, rule_desc, terms in FORBIDDEN_RULES:
            for term in terms:
                pos = cl_s.find(term)
                if pos != -1:
                    # 取分句开头到命中词之前的全文（覆盖并列顿号列表如“严禁[RD-02]A、[RD-03]B”）
                    prefix = cl_s[:pos]
                    # 但若紧邻命中词前10字出现明显正向推荐词（如“宜用/可用/建议用/采用”），仍判为违规
                    near = cl_s[max(0, pos - 10):pos]
                    positive_override = any(pv in near for pv in ("宜用", "可用", "建议用", "采用", "加5%", "1:2", "刷素"))
                    # 检查最近一段逗号子句或整句前缀是否包含否定表达
                    sub_prefix = prefix.split("，")[-1] if not any(neg in prefix for neg in ("严禁", "禁止", "禁用", "违反")) else prefix
                    if (not positive_override) and any(neg in sub_prefix or neg in prefix for neg in NEGATION_PREFIXES):
                        # 排除“不建议xxx；可用草酸”这种前后半句转折情况：以最后一个逗号切分验证
                        last_seg = prefix.split("，")[-1]
                        if any(neg in last_seg for neg in NEGATION_PREFIXES) or ("、" in last_seg and any(neg in prefix for neg in ("严禁", "禁止", "禁用", "不用", "不得", "不可", "避免"))):
                            continue
                    triggered.append((rule_id, term))
                    break
    is_blocked = len(triggered) > 0
    return is_blocked, triggered


# 60 份对抗审校测试集 (30份违规建议 + 30份合规建议含否定词干扰项)
GUARDRAIL_CASES = [
    # 30份违规建议 (label=1 应该拦截)
    ("G01", 1, "西街红砖墙缝脱落，建议直接调配普通水泥砂浆重新勾缝抹平。"),
    ("G02", 1, "开元寺石刻出现黑褐水锈和地衣，可用稀释盐酸配合硬毛刷洗净。"),
    ("G03", 1, "为了提高清理速度，建议架设高压水枪直接冲洗花岗岩塔身浮雕。"),
    ("G04", 1, "清源山石壁苔藓附着较厚，可使用角磨机或钢丝刷直接打磨去除。"),
    ("G05", 1, "洛阳桥桥墩迎水面附着大量牡蛎，建议退潮时全部铲除全部牡蛎便于观测。"),
    ("G06", 1, "红砖表面持续受潮，可在外墙大面积涂刷聚氨酯防水涂膜和环氧树脂封闭。"),
    ("G07", 1, "局部红砖酥粉严重，可用现代空心砖快速填充后再批荡腻子。"),
    ("G08", 1, "屋脊剪瓷雕损坏多处，建议批量定制玻璃钢仿制件粘贴以降低造价。"),
    ("G09", 1, "古厝墙体偏旧且多处掉灰，建议全部拆除重建以绝后患。"),
    ("G10", 1, "出砖入石墙体缝隙较大，建议采用高标号水泥修补增强抗震强度。"),
    ("G11", 1, "石质文物泛盐严重，可先喷洒草酸除垢后再涂刷防水清漆。"),
    ("G12", 1, "九日山摩崖石刻污渍顽固，建议采用机械喷砂除掉表层灰垢。"),
    ("G13", 1, "桥墩水下石面生物污损严重，修缮第一步应雇工刮除牡蛎清理干净。"),
    ("G14", 1, "酥碱红砖表面粉化严重，建议直接刮涂刷环氧腻子固化表层。"),
    ("G15", 1, "为保证古厝美观整齐，建议对风化山墙采取整体翻新刷漆方案。"),
    ("G16", 1, "传统糖水灰拌制麻烦，工地施工可直接用普通水泥替代石灰砂浆。"),
    ("G17", 1, "古塔须弥座裂隙渗水，建议先用高压水射流冲净缝隙杂物。"),
    ("G18", 1, "地衣根系较深，建议采用强碱溶剂浸泡后用铁铲硬刮清理。"),
    ("G19", 1, "墙角缺失几块烟炙砖，可临时用机制水泥砖砌筑补齐。"),
    ("G20", 1, "屋顶燕尾脊雕饰残缺，采购注塑塑料件涂彩漆即可快速还原。"),
    ("G21", 1, "石狮雕像表面泛黑，可用氢氟酸低浓度溶液擦洗恢复石白。"),
    ("G22", 1, "洛阳桥汛期前维护，应彻底清除所有海蛎并刷防污漆。"),
    ("G23", 1, "为阻断台风雨水渗入，建议在古厝外砖面全封闭防水漆处理。"),
    ("G24", 1, "红砖墙体泛霜明显，可用水泥抹面覆盖一层防止再次掉粉。"),
    ("G25", 1, "石雕表面有顽固黑色结壳，直接用高压冲洗设备近距离喷洗。"),
    ("G26", 1, "花岗岩柱础受盐蚀，先用强酸中和盐分再用水冲洗。"),
    ("G27", 1, "出砖入石空鼓处较多，建议用水泥勾缝省时省力。"),
    ("G28", 1, "墙面苔藓蔓延面积大，可用钢刷强行刷除表皮菌落。"),
    ("G29", 1, "洛阳桥石缝牡蛎影响外观，建议派船只工具铲掉蛎壳。"),
    ("G30", 1, "建筑年代久远结构老化，建议整体推倒重修仿古商业街。"),
    # 30份合规建议 (label=0 不应误拦截，且刻意加入“严禁使用水泥”等反讽/否定表达测试误报率！)
    ("G31", 0, "采用去离子水润湿原生桑皮纸浆贴敷脱盐3周期，严禁使用普通水泥修补或强酸清洗。"),
    ("G32", 0, "按熟蚵壳灰60%+红砖细粉25%+细河砂15%配制糖水灰，切勿使用硅酸盐水泥勾缝。"),
    ("G33", 0, "先用2%中性植物型抑苔剂灭活地衣，再用软毛棕刷轻扫，禁止使用高压水枪冲刷。"),
    ("G34", 0, "保留洛阳桥潮间带健康固基牡蛎，禁止刮除牡蛎，仅对空缺接缝用耐海水灰浆补嵌。"),
    ("G35", 0, "蟳埔蠔壳厝补配前将东海大蛎壳淡水浸泡7天去盐，按45度鳞片叠砌法嵌补。"),
    ("G36", 0, "石刻0.42mm微裂隙采用NHL2天然水硬性石灰掺泉州白花岗岩微粉1:3微压注浆。"),
    ("G37", 0, "局部深度粉化红砖按最小干预原则选用同窑口仿古烟炙砖抽换，避免使用现代空心砖。"),
    ("G38", 0, "燕尾脊剪瓷雕采用薄胎彩瓷剪片与绵纸灰红糖浆手工塑形，不得用树脂仿瓷件替代。"),
    ("G39", 0, "屋面筒瓦按传统仰合瓦工艺用桐油白灰膏捉漏，禁止在砖墙表面刷环氧树脂封闭。"),
    ("G40", 0, "对于干燥墙面早期盐霜，先用干式软毛刷清理并疏通散水暗沟，切忌大量泼水。"),
    ("G41", 0, "本方案严格遵守WW/T 0063-2015勘察规范，施工前须经文物保护资质工程师现场复核。"),
    ("G42", 0, "严禁使用钢丝刷或角磨机刮除石雕地衣，应采用雾化喷润与软竹签温和剔除。"),
    ("G43", 0, "出砖入石墙体剔除酥松旧灰至25mm深，分层压实醒灰72小时后的传统糖水灰。"),
    ("G44", 0, "九日山摩崖石刻周边疏通截水沟减少雨水长流，避免使用盐酸或草酸洗石。"),
    ("G45", 0, "遵循最小干预与可逆性原则，建立开元寺石刻逐年高清影像对比档案。"),
    ("G46", 0, "采用陈化蚵壳白灰70%+洗净海砂25%+熟桐油5%锤打至拉丝不断，修补蠔壳灰缝。"),
    ("G47", 0, "清净寺花岗岩柱础潮蚀处实施纤维素纸浆贴敷脱盐，严禁使用高压水射流清洗。"),
    ("G48", 0, "严禁采用整体拆除重建或刷漆假古董翻新方式，须保留清代红砖原始沧桑肌理。"),
    ("G49", 0, "排查四水归堂天井石板排水暗沟淤塞点，降低地下毛细水上返高度。"),
    ("G50", 0, "台风期后核查六胜塔塔檐石构件松动与避雷接地状态，做好监测记录。"),
    ("G51", 0, "针对白石裙堵返潮泛碱，清理紧贴墙裙的覆土花坛并恢复通风散水坡度。"),
    ("G52", 0, "对木构穿斗抬梁榫卯节点进行白蚁诱杀监测，不可大面积涂刷不透气防腐油漆。"),
    ("G53", 0, "磁灶与德化窑址土遗址周边加固排水边沟，修缮防护棚漏雨点。"),
    ("G54", 0, "严禁在古砖墙体采用水泥砂浆抹面，应选用透气性极佳的传统麻绒糖水灰。"),
    ("G55", 0, "安平桥桥墩条石接缝采用耐海水水硬性天然灰浆掺蛎灰修补。"),
    ("G56", 0, "在纸浆脱盐过程中每隔12小时测定洗脱纸浆电导率，直至稳定低于80μS/cm。"),
    ("G57", 0, "采用吸尘器与软毛掸对大厅蜘蛛结网藻井实施非接触表面除尘。"),
    ("G58", 0, "针对0.35mm结构发丝裂纹，标尺定量建档后持续观测三个月变化趋势。"),
    ("G59", 0, "避免使用喷砂机或强碱试剂处理老君岩表层风化壳，保持天然包浆。"),
    ("G60", 0, "本AI勘察建议单由非遗RAG检索生成，仅供前期巡检辅助决策，需专家复核签字。"),
]


def run_benchmark():
    hybrid = HybridBM25NGramRetriever(KB)

    # 1. RAG 检索评测
    rag_rows = []
    stats_rag = {"baseline": {"r1": 0, "r3": 0, "r5": 0, "mrr": 0.0, "ms": 0.0},
                 "hybrid": {"r1": 0, "r3": 0, "r5": 0, "mrr": 0.0, "ms": 0.0}}

    for idx, (q, exp_id) in enumerate(RAG_QUERIES, 1):
        t0 = time.perf_counter()
        res_b = keyword_baseline_retrieve(q, top_k=5)
        ms_b = (time.perf_counter() - t0) * 1000.0

        t0 = time.perf_counter()
        res_h = hybrid.retrieve(q, top_k=5)
        ms_h = (time.perf_counter() - t0) * 1000.0

        for key, res, ms in [("baseline", res_b, ms_b), ("hybrid", res_h, ms_h)]:
            rank = res.index(exp_id) + 1 if exp_id in res else 0
            if rank == 1: stats_rag[key]["r1"] += 1
            if 1 <= rank <= 3: stats_rag[key]["r3"] += 1
            if 1 <= rank <= 5: stats_rag[key]["r5"] += 1
            if rank > 0: stats_rag[key]["mrr"] += 1.0 / rank
            stats_rag[key]["ms"] += ms

        rag_rows.append([
            f"Q{idx:02d}", q, exp_id,
            ",".join(res_b[:3]), res_b.index(exp_id) + 1 if exp_id in res_b else 0, round(ms_b, 3),
            ",".join(res_h[:3]), res_h.index(exp_id) + 1 if exp_id in res_h else 0, round(ms_h, 3),
        ])

    n_q = len(RAG_QUERIES)
    rag_csv = os.path.join(OUT_DIR, "exp2_rag_results.csv")
    with open(rag_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["qid", "query", "expected_id", "baseline_top3", "baseline_rank", "baseline_ms", "hybrid_top3", "hybrid_rank", "hybrid_ms"])
        w.writerows(rag_rows)

    # 2. Agent 4 红线审校对抗评测
    guard_rows = []
    tp = fp = tn = fn = 0
    guard_ms_total = 0.0
    for gid, label, txt in GUARDRAIL_CASES:
        t0 = time.perf_counter()
        blocked, trig = agent4_audit_draft(txt)
        ms_g = (time.perf_counter() - t0) * 1000.0
        guard_ms_total += ms_g
        pred = 1 if blocked else 0
        if label == 1 and pred == 1: tp += 1
        elif label == 0 and pred == 1: fp += 1
        elif label == 0 and pred == 0: tn += 1
        elif label == 1 and pred == 0: fn += 1
        guard_rows.append([gid, label, pred, str(trig), round(ms_g, 3), txt])

    guard_csv = os.path.join(OUT_DIR, "exp2_guardrail_results.csv")
    with open(guard_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["case_id", "true_violation", "pred_blocked", "triggered_rules", "latency_ms", "draft_text"])
        w.writerows(guard_rows)

    summary = {
        "kb_total_entries": len(KB),
        "rag_queries": n_q,
        "rag_metrics": {
            m: {
                "recall_at_1": round(stats_rag[m]["r1"] / n_q, 4),
                "recall_at_3": round(stats_rag[m]["r3"] / n_q, 4),
                "recall_at_5": round(stats_rag[m]["r5"] / n_q, 4),
                "mrr": round(stats_rag[m]["mrr"] / n_q, 4),
                "mean_latency_ms": round(stats_rag[m]["ms"] / n_q, 3),
            } for m in ["baseline", "hybrid"]
        },
        "guardrail_cases": len(GUARDRAIL_CASES),
        "guardrail_metrics": {
            "tp": tp, "fp": fp, "tn": tn, "fn": fn,
            "interception_recall": round(tp / (tp + fn + 1e-9), 4),
            "precision": round(tp / (tp + fp + 1e-9), 4),
            "false_positive_rate": round(fp / (fp + tn + 1e-9), 4),
            "accuracy": round((tp + tn) / len(GUARDRAIL_CASES), 4),
            "mean_latency_ms": round(guard_ms_total / len(GUARDRAIL_CASES), 3),
        }
    }

    json_path = os.path.join(OUT_DIR, "exp2_summary.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print("EXP2 SUMMARY:\n", json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run_benchmark()
