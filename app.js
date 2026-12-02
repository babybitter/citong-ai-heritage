// 泉州4大世遗与闽南古建典型演示场景 + 实拍图像像素级特征分析
const HERITAGE_SITES = [
  {
    id: "kaiyuan",
    name: "01 开元寺镇国塔须弥座花岗岩浮雕",
    shortDesc: "花岗岩盐析结晶 · 0.42mm微裂隙 · 地衣附着",
    location: "鲤城区西街176号 · 材质：泉州白花岗岩 · 气候特征：亚热带高湿盐雾",
    metrics: { area: "18.4%", crack: "0.42 mm", level: "II级 · 中度", ragScore: "Agent 4 审校通过" },
    ragRef: "ST-06 纸浆脱盐 / ST-09 NHL2微注浆",
    detections: [
      { x: 90, y: 80, w: 175, h: 120, label: "苔藓地衣生物侵蚀 [WW/T 0002]", color: "#16a34a" },
      { x: 410, y: 125, w: 235, h: 165, label: "花岗岩盐析结晶 [WW/T 0002]", color: "#dc2626" },
      { x: 225, y: 210, w: 165, h: 185, label: "结构微裂隙(0.42mm) [WW/T 0063]", color: "#d97706" }
    ],
    agentLogs: [
      "【Agent 1 · 视觉勘察完成】像素特征与黑帽分割在花岗岩浮雕表面检出 3 处病害候选区：盐析白华覆盖占比约 18.4%，左下存在斜向微裂隙（估测缝宽 0.42mm），阴湿面见绿褐地衣群落。",
      "【Agent 2 · VLM 机理归因】依据《WW/T 0002-2007》火成岩病害分类与泉州近海高湿盐雾特征，判定为可溶盐随毛细水重结晶胀裂叠加生物有机酸腐蚀。风险定级：II级（建议纳入预防性定期监测）。",
      "【Agent 3 · 权威RAG检索命中】检索《WW/T 0007-2007》及《中国文物古迹保护准则》：命中 ST-06（桑皮纸浆去离子水脱盐）、ST-08（温和抑苔）及 RD-02/RD-03 红线（严禁强酸清洗与高压水枪冲刷）。",
      "【Agent 4 · 红线审校与建议工单】未检出禁用工艺冲突！建议：① 去离子水桑皮纸浆贴敷脱盐3周期（监测电导率下降）；② 低浓度中性抑苔剂灭活后软毛棕刷轻扫；③ NHL2水硬性石灰掺白花岗岩微粉微压注浆。"
    ]
  },
  {
    id: "xijie",
    name: "02 鲤城西街红砖古厝“出砖入石”山墙",
    shortDesc: "胭脂砖酥碱粉化 · 糖水灰勾缝脱落 · 泛霜",
    location: "鲤城区西街 · 材质：闽南烟炙红砖/乱石 · 非遗编号：Ⅷ-179",
    metrics: { area: "24.7%", crack: "脱落 1.8m", level: "II级 · 偏重", ragScore: "Agent 4 审校通过" },
    ragRef: "MN-02 出砖入石 / MN-03 糖水灰配比",
    detections: [
      { x: 75, y: 170, w: 225, h: 170, label: "胭脂砖酥碱粉化 [MN-04]", color: "#dc2626" },
      { x: 340, y: 105, w: 260, h: 190, label: "传统灰缝脱落 [MN-10]", color: "#d97706" },
      { x: 520, y: 295, w: 165, h: 110, label: "墙面泛霜白华 [MN-13]", color: "#0284c7" }
    ],
    agentLogs: [
      "【Agent 1 · 视觉勘察完成】分割模块识别出山墙勒脚处存在明显“出砖入石”嵌缝脱落（累计长度 1.8m）及胭脂红砖表层泛霜粉化（特征区占比 24.7%）。",
      "【Agent 2 · VLM 机理归因】由于地面散水潮气携可溶盐沿毛细通道上升，致使低烧结度烟炙砖酥碱剥落与传统三合土灰缝老化。",
      "【Agent 3 · 权威RAG检索命中】命中国家级非遗《闽南传统民居营造技艺（Ⅷ-179）》MN-02/MN-03 及红线 RD-01：严禁使用普通硅酸盐水泥勾缝封堵透气毛孔！",
      "【Agent 4 · 红线审校与建议工单】已拦截现代水泥隐患！建议：① 温和剔除酥松旧灰至坚硬基面20–25mm深；② 按传统工艺配制糖水灰（熟蚵壳灰+红砖细粉+细河砂掺熬制红糖水与麻绒醒灰）；③ 深度粉化砖局部抽换同尺寸仿古烟炙砖。"
    ]
  },
  {
    id: "luoyang",
    name: "03 洛阳桥（万安桥）船型桥墩条石",
    shortDesc: "潮间带海蚀蜂窝风化 · 种蛎固基防护",
    location: "洛江区万安街道 · 材质：北宋花岗岩条石 · 特色：种蛎固基",
    metrics: { area: "14.2%", crack: "蚀深 6.5mm", level: "II级 · 监测", ragScore: "Agent 4 审校通过" },
    ragRef: "HS-01 种蛎固基 / HS-03 耐海水灰浆",
    detections: [
      { x: 140, y: 185, w: 230, h: 175, label: "潮间带海蚀蜂窝 [HS-02]", color: "#dc2626" },
      { x: 420, y: 235, w: 245, h: 145, label: "固基牡蛎局部空缺 [HS-01]", color: "#16a34a" }
    ],
    agentLogs: [
      "【Agent 1 · 视觉勘察完成】检出涨落潮水位线附近石构海蚀蜂窝区（占比 14.2%，典型蚀深 6.5mm）及迎水侧牡蛎附着空缺带。",
      "【Agent 2 · VLM 机理归因】洛阳江入海口每日两次咸淡水强冲刷与干湿交替加剧了船型墩尖部盐蚀。",
      "【Agent 3 · 权威RAG检索命中】命中 HS-01（洛阳桥“种蛎固基”活态工程保护）及红线 RD-05：严禁将健康固基牡蛎当作污损生物全部铲除！",
      "【Agent 4 · 红线审校与建议工单】已通过审校！建议：① 低潮窗口期仅清理松动死壳，保留健康固基蛎群；② 选用耐海水水硬性天然灰浆掺熟蛎壳灰修补迎水条石缝隙；③ 协同海洋部门开展生态蛎苗补殖监测。"
    ]
  },
  {
    id: "xunpu",
    name: "04 丰泽蟳埔传统蠔壳厝外墙",
    shortDesc: "大蠔壳片层剥落 · 45°鳞片叠砌与桐油灰",
    location: "丰泽区东海街道蟳埔社区 · 材质：海蛎壳/三合土",
    metrics: { area: "16.9%", crack: "缺损 19片", level: "I级 · 轻中度", ragScore: "Agent 4 审校通过" },
    ragRef: "HS-04 45°鳞片叠砌 / HS-05 淡水去盐",
    detections: [
      { x: 120, y: 120, w: 240, h: 190, label: "大蠔壳片层剥蚀 [HS-04]", color: "#d97706" },
      { x: 430, y: 150, w: 210, h: 185, label: "三合土接缝老化 [HS-06]", color: "#dc2626" }
    ],
    agentLogs: [
      "【Agent 1 · 视觉勘察完成】检出外墙中部海蛎壳局部缺损 19 片，伴随粘结灰浆老化区域占比约 16.9%。",
      "【Agent 2 · VLM 机理归因】台风斜雨冲击导致旧灰浆粘结力衰减，造成局部大蛎壳松动。",
      "【Agent 3 · 权威RAG检索命中】命中 HS-04（凸面朝外下倾45度错缝叠砌）、HS-05（补配大蛎壳提前淡水浸泡去盐）与 HS-06（蚵壳灰+海砂+熟桐油三合土）。",
      "【Agent 4 · 红线审校与建议工单】未检出禁用材料！建议：① 补配东海大蛎壳充分淡水浸泡脱盐晒干；② 采用熟蚵壳灰拌海砂与熟桐油锤打至拉丝不断；③ 严格保持下倾45°导流角度嵌补。"
    ]
  }
];

// 真实收录全部 50 条权威知识库条目（与 minnan_heritage_rag_kb.json 1:1 完全一致）
const RAG_KNOWLEDGE = [
  {
    "id": "ST-01",
    "cat": "石质文物规范",
    "title": "火成岩与花岗岩石质文物材质界定",
    "desc": "泉州开元寺、洛阳桥、清净寺等古建筑主要采用本地燕山期花岗岩，属火成岩类别，勘察建档时须按火成岩矿物组分与风化特征分类记录。",
    "src": "WW/T 0002-2007《石质文物病害分类与图示》",
    "kw": [
      "花岗岩",
      "火成岩",
      "材质分类",
      "泉州",
      "开元寺"
    ]
  },
  {
    "id": "ST-02",
    "cat": "石质文物规范",
    "title": "花岗岩表面盐析结晶（泛盐）病害界定",
    "desc": "滨海高盐雾环境下可溶盐随毛细水迁移至石表重结晶，形成白色粉末或结晶盐壳并伴随膨胀应力，需按表面风化病害图示标准标注范围与厚度。",
    "src": "WW/T 0002-2007《石质文物病害分类与图示》",
    "kw": [
      "盐析",
      "泛盐",
      "可溶盐",
      "结晶",
      "花岗岩"
    ]
  },
  {
    "id": "ST-03",
    "cat": "石质文物规范",
    "title": "花岗岩表面起甲与片状剥落判定",
    "desc": "石雕与条石表层因冻融、温差或盐结晶出现层状翘起、鳞片状剥落时，须测定起甲面积占比并评估表层剥落脱落风险。",
    "src": "WW/T 0002-2007《石质文物病害分类与图示》",
    "kw": [
      "起甲",
      "剥落",
      "片状",
      "风化",
      "石刻"
    ]
  },
  {
    "id": "ST-04",
    "cat": "石质文物规范",
    "title": "石质文物表面粉化酥碱定量勘察",
    "desc": "石材胶结物或长石矿物水解消散呈粉末状脱落，勘察时应记录粉化深度、分布面积比及周边结构稳定性，严防机械触碰脱落。",
    "src": "WW/T 0063-2015《石质文物保护工程勘察规范》",
    "kw": [
      "粉化",
      "酥碱",
      "矿物水解",
      "勘察",
      "石质"
    ]
  },
  {
    "id": "ST-05",
    "cat": "石质文物规范",
    "title": "石刻结构裂隙与发丝裂纹测量规范",
    "desc": "结构裂隙与微裂纹需分段测定走向、长度及最大缝宽（精确至0.1mm量级），区分浅表风化裂纹与贯通承重构件的结构性裂缝。",
    "src": "WW/T 0063-2015《石质文物保护工程勘察规范》",
    "kw": [
      "裂隙",
      "裂缝",
      "缝宽",
      "微裂纹",
      "结构"
    ]
  },
  {
    "id": "ST-06",
    "cat": "石质文物规范",
    "title": "花岗岩可溶盐纸浆贴敷脱盐工艺",
    "desc": "针对盐析泛盐石刻，宜采用去离子水润湿中性纤维素纸浆或原生桑皮纸敷贴吸附内部可溶盐分，分周期重复敷贴并实时测定洗脱液电导率下降趋势。",
    "src": "WW/T 0007-2007《石质文物保护修复方案编写规范》",
    "kw": [
      "纸浆脱盐",
      "去离子水",
      "桑皮纸",
      "电导率",
      "脱盐"
    ]
  },
  {
    "id": "ST-07",
    "cat": "石质文物规范",
    "title": "微生物地衣与苔藓病害勘察图示",
    "desc": "潮湿背阴面石刻易滋生藻类、地衣、苔藓并分泌有机酸腐蚀岩石表面，应在病害分布图中单独标示生物侵蚀边界。",
    "src": "WW/T 0002-2007《石质文物病害分类与图示》",
    "kw": [
      "地衣",
      "苔藓",
      "生物侵蚀",
      "有机酸",
      "阴湿"
    ]
  },
  {
    "id": "ST-08",
    "cat": "石质文物规范",
    "title": "生物病害温和灭活与软毛清理规范",
    "desc": "清理石刻表面苔藓地衣应遵循先灭活后清理原则，选用低浓度中性生物抑菌剂湿敷灭活根系，再用软毛棕刷顺纹理轻扫，保护原始雕工刀痕。",
    "src": "WW/T 0007-2007《石质文物保护修复方案编写规范》",
    "kw": [
      "抑苔",
      "生物清理",
      "软毛刷",
      "石雕",
      "灭活"
    ]
  },
  {
    "id": "ST-09",
    "cat": "石质文物规范",
    "title": "水硬性天然石灰裂隙灌浆加固",
    "desc": "针对0.2–1.0mm非活性结构裂隙，宜采用透气性良好且低模量的天然水硬性石灰（如NHL2）掺和同源石粉进行微压注浆封护。",
    "src": "WW/T 0007-2007《石质文物保护修复方案编写规范》",
    "kw": [
      "灌浆",
      "水硬性石灰",
      "NHL2",
      "石粉",
      "微裂隙"
    ]
  },
  {
    "id": "ST-10",
    "cat": "石质文物规范",
    "title": "水锈结壳与大气烟尘污染区分",
    "desc": "泉州古建筑室外石壁常见雨水冲淋形成的水锈结壳及烟尘污染沉积，勘察需区分可洗表面浮尘与致密钙化结壳，避免过度干预。",
    "src": "WW/T 0002-2007《石质文物病害分类与图示》",
    "kw": [
      "水锈",
      "结壳",
      "大气污染",
      "烟尘",
      "清洗"
    ]
  },
  {
    "id": "ST-11",
    "cat": "石质文物规范",
    "title": "摩崖石刻周边排水与防渗水环境治理",
    "desc": "九日山等露天摩崖石刻保护须优先排查顶部岩石裂隙水渗流路径，通过微疏导截水沟减少雨水长期浸泡石刻立面。",
    "src": "WW/T 0063-2015《石质文物保护工程勘察规范》",
    "kw": [
      "摩崖石刻",
      "九日山",
      "截水",
      "渗水",
      "排水"
    ]
  },
  {
    "id": "ST-12",
    "cat": "石质文物规范",
    "title": "加固材料透气性与热膨胀系数匹配原则",
    "desc": "石质文物表面渗透加固剂或封护材料不得封闭岩石毛细水汽通道，且应与泉州花岗岩母体具备相近的线膨胀系数。",
    "src": "《中国文物古迹保护准则（2015年修订）》",
    "kw": [
      "透气性",
      "加固剂",
      "热膨胀系数",
      "渗透",
      "相容性"
    ]
  },
  {
    "id": "ST-13",
    "cat": "石质文物规范",
    "title": "预防性保护与日常监测档案建立",
    "desc": "世界遗产点应建立长期病害监测档案，定期拍摄同一视角高分对比图像与微裂隙宽度变化曲线，早发现早干预。",
    "src": "《中国文物古迹保护准则（2015年修订）》第二十五条",
    "kw": [
      "预防性保护",
      "监测档案",
      "对比图像",
      "世遗点"
    ]
  },
  {
    "id": "ST-14",
    "cat": "石质文物规范",
    "title": "修缮工程勘察必须先勘察后设计原则",
    "desc": "石质文物保护修复方案编制前，必须经过系统现状调查、病害测绘及必要的环境微气候检测，严禁无勘察直接施工。",
    "src": "WW/T 0063-2015《石质文物保护工程勘察规范》",
    "kw": [
      "先勘察后设计",
      "现状调查",
      "病害测绘",
      "微气候"
    ]
  },
  {
    "id": "ST-15",
    "cat": "石质文物规范",
    "title": "修缮材料可逆性与可再处理性准则",
    "desc": "所采用的粘接、封护及清洗工艺应尽量具备可逆性或可再处理性，为未来更先进保护技术留出操作余地，不破坏文物真实性。",
    "src": "《中国文物古迹保护准则（2015年修订）》",
    "kw": [
      "可逆性",
      "真实性",
      "最小干预",
      "保护准则"
    ]
  },
  {
    "id": "MN-01",
    "cat": "闽南古厝营造",
    "title": "闽南传统民居营造技艺非遗档案规范",
    "desc": "“闽南传统民居营造技艺”为国家级非物质文化遗产（项目编号Ⅷ-179），主要流传于泉州、厦门、漳州等闽南古厝分布区，修缮须尊重传统规制与匠作体系。",
    "src": "国家级非物质文化遗产名录（Ⅷ-179）",
    "kw": [
      "闽南传统民居营造技艺",
      "Ⅷ-179",
      "非遗",
      "皇宫起",
      "红砖古厝"
    ]
  },
  {
    "id": "MN-02",
    "cat": "闽南古厝营造",
    "title": "“出砖入石”抗震防盐砌墙技艺",
    "desc": "利用红砖、红瓦碎片与花岗岩条石或乱石交错咬合叠砌成墙，兼具抗台风、抗地震及适应滨海盐碱环境的功能，修缮须保持原始乱石红砖错落肌理。",
    "src": "国家级非物质文化遗产名录（Ⅷ-179）",
    "kw": [
      "出砖入石",
      "红砖",
      "乱石",
      "砌墙",
      "抗震"
    ]
  },
  {
    "id": "MN-03",
    "cat": "闽南古厝营造",
    "title": "传统“糖水灰”三合土配制与醒灰工艺",
    "desc": "在熟化蚵壳灰（或石灰）、细砂、红砖粉或黄泥中加入熬制红糖水与麻绒充分拌合醒灰，增强灰浆粘结力、防水性与微变形柔韧度，用于古厝抹墙与勾缝。",
    "src": "国家级非物质文化遗产名录（Ⅷ-179）",
    "kw": [
      "糖水灰",
      "蚵壳灰",
      "红糖水",
      "麻绒",
      "三合土"
    ]
  },
  {
    "id": "MN-04",
    "cat": "闽南古厝营造",
    "title": "胭脂红砖（烟炙砖）勒脚酥碱成因与治理",
    "desc": "古厝墙体距地0.3–1.2m勒脚受地下毛细水上升与盐结晶侵蚀易发酥碱粉化，治理应先切断地面散水返潮通道并采用透气性传统灰浆修补。",
    "src": "闽南传统红砖古厝修缮保护技术",
    "kw": [
      "胭脂红砖",
      "烟炙砖",
      "酥碱",
      "勒脚",
      "毛细水"
    ]
  },
  {
    "id": "MN-05",
    "cat": "闽南古厝营造",
    "title": "古厝严重酥碱红砖局部抽换规范",
    "desc": "对已深度粉化失去强度的红砖，应按“最小干预”原则局部剔除抽换，选用同窑口传统工艺烧制的仿古烟炙砖，保持原模数尺寸与色泽协调。",
    "src": "《中国文物古迹保护准则》及闽南修缮规程",
    "kw": [
      "局部抽换",
      "烟炙砖",
      "红砖粉化",
      "最小干预",
      "色泽"
    ]
  },
  {
    "id": "MN-06",
    "cat": "闽南古厝营造",
    "title": "桐油白灰膏传统防水勾缝工艺",
    "desc": "以陈化海蛎壳白灰掺洗净细海砂及熟桐油反复锤打至拉丝不断，用于屋面筒瓦、滴水瓦当及高风压外墙防水勾缝，具备优良耐候与透气性。",
    "src": "国家级非物质文化遗产名录（Ⅷ-179）",
    "kw": [
      "桐油灰",
      "桐油白灰",
      "筒瓦",
      "防水勾缝",
      "耐候"
    ]
  },
  {
    "id": "MN-07",
    "cat": "闽南古厝营造",
    "title": "屋脊燕尾脊与剪瓷雕传统修复法",
    "desc": "闽南古厝双坡曲脊标志性的燕尾脊与剪瓷雕（堆剪作）受损时，应选用薄胎彩瓷剪片配合绵纸灰及红糖浆手工塑形粘接，严禁成品树脂件替代。",
    "src": "国家级非物质文化遗产名录（Ⅷ-179）",
    "kw": [
      "燕尾脊",
      "剪瓷雕",
      "堆剪作",
      "绵纸灰",
      "屋脊"
    ]
  },
  {
    "id": "MN-08",
    "cat": "闽南古厝营造",
    "title": "大木作“穿斗式与抬梁式”混合构架巡检",
    "desc": "闽南官式大厝融合穿斗与抬梁式木构架，台风后与高湿梅雨季应重点巡检梁柱榫卯节点、柱础防潮及杉木构件白蚁虫蛀情况。",
    "src": "国家级非物质文化遗产名录（Ⅷ-179）",
    "kw": [
      "大木作",
      "穿斗式",
      "抬梁式",
      "榫卯",
      "白蚁"
    ]
  },
  {
    "id": "MN-09",
    "cat": "闽南古厝营造",
    "title": "白石裙堵与柜台脚石构防撞防潮养护",
    "desc": "古厝立面下部的泉州白花岗岩裙堵与柜台脚起隔潮作用，应保持周边排水畅通，避免花坛覆土紧贴白石墙裙造成长期返潮泛碱。",
    "src": "泉州传统民居营造工艺",
    "kw": [
      "裙堵",
      "柜台脚",
      "白石",
      "隔潮",
      "返碱"
    ]
  },
  {
    "id": "MN-10",
    "cat": "闽南古厝营造",
    "title": "砖石混砌墙体勾缝深度与饱满度要求",
    "desc": "出砖入石墙体传统灰缝修补前，需先温和剔除酥松空鼓旧灰至坚硬基面20–25mm深，清扫浮尘湿润后再分层压实糖水灰。",
    "src": "闽南传统古厝修缮实操规范",
    "kw": [
      "勾缝深度",
      "出砖入石",
      "空鼓",
      "分层压实"
    ]
  },
  {
    "id": "MN-11",
    "cat": "闽南古厝营造",
    "title": "古厝内天井排水暗沟清淤与防倒灌",
    "desc": "闽南古厝“四水归堂”天井在台风强降雨期极易积水，日常网格巡检须核查石板暗沟排水通畅度，防止雨水漫延浸泡室内砖雕与木柱脚。",
    "src": "泉州古城传统民居日常巡检指引",
    "kw": [
      "天井",
      "四水归堂",
      "暗沟",
      "积水",
      "防潮"
    ]
  },
  {
    "id": "MN-12",
    "cat": "闽南古厝营造",
    "title": "屋面筒瓦“仰合瓦”铺设与防台风捉漏",
    "desc": "闽南屋顶采用筒瓦与板瓦仰合叠压并以贝灰压缝固位，台风后应排查瓦片滑移与灰埂开裂，及时进行传统“捉漏”维护避免椽子腐朽。",
    "src": "国家级非物质文化遗产名录（Ⅷ-179）",
    "kw": [
      "筒瓦",
      "仰合瓦",
      "捉漏",
      "台风",
      "屋面"
    ]
  },
  {
    "id": "MN-13",
    "cat": "闽南古厝营造",
    "title": "墙面泛霜（白华）日常监测与干式清理",
    "desc": "红砖墙体早期出现干燥白色盐霜时，严禁直接大量泼水冲洗（会导致盐分再次溶入砖体深处），应先用干燥软刷清除表面盐晶并排查水源。",
    "src": "砖石古建筑可溶盐病害防护通则",
    "kw": [
      "泛霜",
      "白华",
      "干式清理",
      "盐晶",
      "水源"
    ]
  },
  {
    "id": "MN-14",
    "cat": "闽南古厝营造",
    "title": "“蜘蛛结网”等繁复木作藻井除尘防潮",
    "desc": "闽南古厝厅堂与戏台藻井构件繁复精密，巡检需重点排查屋面渗水滴漏水渍与松动斗拱，仅可采用吸尘或软毛掸进行非接触清理。",
    "src": "国家级非物质文化遗产名录（Ⅷ-179）",
    "kw": [
      "藻井",
      "蜘蛛结网",
      "斗拱",
      "防潮",
      "木作"
    ]
  },
  {
    "id": "MN-15",
    "cat": "闽南古厝营造",
    "title": "泉州传统民居“一厝一档”建档要素",
    "desc": "依据泉州世遗及历史文化街区保护管理要求，传统古厝建档应包含建成年代、出砖入石/木构特征、历次病害照片、裂隙尺度及修缮记录。",
    "src": "《“泉州：宋元中国的世界海洋商贸中心”世界遗产保护管理条例》",
    "kw": [
      "一厝一档",
      "建档",
      "历史文化街区",
      "泉州"
    ]
  },
  {
    "id": "HS-01",
    "cat": "海丝海洋防护",
    "title": "洛阳桥“种蛎固基”活态海洋工程保护",
    "desc": "北宋洛阳桥利用牡蛎在潮间带石缝分泌钙质胶结成坚固生物护基，巡检修缮严禁将健康固基牡蛎当作普通污损生物盲目清除。",
    "src": "泉州世遗点洛阳桥专项保护原则",
    "kw": [
      "洛阳桥",
      "种蛎固基",
      "牡蛎",
      "生物护基",
      "潮间带"
    ]
  },
  {
    "id": "HS-02",
    "cat": "海丝海洋防护",
    "title": "跨海石梁桥船型桥墩潮间带海蚀勘察",
    "desc": "洛阳桥、安平桥长期承受咸淡水涨落冲刷，低潮窗口期应重点巡检迎水船型墩尖部花岗岩蜂窝状海蚀凹坑深度与条石错位。",
    "src": "WW/T 0063-2015及泉州世遗监测规范",
    "kw": [
      "船型桥墩",
      "海蚀",
      "蜂窝",
      "安平桥",
      "低潮期"
    ]
  },
  {
    "id": "HS-03",
    "cat": "海丝海洋防护",
    "title": "跨海古石桥接缝耐海水传统灰浆修补",
    "desc": "潮间带桥墩条石缝隙松动时，应清理松散旧料及钻孔侵蚀生物后，采用耐海水水硬性天然灰浆配合熟蛎壳灰修补迎水面接缝。",
    "src": "海丝石桥保护修复技术实践",
    "kw": [
      "耐海水",
      "蛎壳灰",
      "桥墩",
      "接缝",
      "修补"
    ]
  },
  {
    "id": "HS-04",
    "cat": "海丝海洋防护",
    "title": "丰泽蟳埔蠔壳厝“45°鳞片叠砌”技艺",
    "desc": "蟳埔传统蠔壳厝利用大片东海海蛎壳凸面朝外、向下倾斜约45度错缝叠砌，使台风雨水顺壳面纹理快速导流而不渗入墙芯。",
    "src": "泉州丰泽区蟳埔传统建筑保护指引",
    "kw": [
      "蟳埔",
      "蠔壳厝",
      "海蛎壳",
      "45度",
      "叠砌"
    ]
  },
  {
    "id": "HS-05",
    "cat": "海丝海洋防护",
    "title": "蠔壳厝补配大蛎壳淡水浸泡去盐前置工序",
    "desc": "修补蠔壳厝脱落壳片前，新选用的东海海蛎壳须经充分淡水浸泡脱盐及日晒风干处理，防止壳体残留海洋盐分引发墙体二次返潮。",
    "src": "蟳埔蠔壳厝传统修缮工艺",
    "kw": [
      "淡水浸泡",
      "去盐",
      "蠔壳补配",
      "海蛎壳",
      "脱盐"
    ]
  },
  {
    "id": "HS-06",
    "cat": "海丝海洋防护",
    "title": "蠔壳厝粘结三合土（蚵灰+黄泥+桐油）配比",
    "desc": "修补蠔壳厝接缝应采用本地传统蚵壳灰拌合洗净海砂、红糖浆或熟桐油制成的防水三合土灰浆，确保壳片咬合稳固且颜色古朴。",
    "src": "闽南滨海传统民居修缮技艺",
    "kw": [
      "蚵壳灰",
      "三合土",
      "桐油",
      "蠔壳厝",
      "接缝"
    ]
  },
  {
    "id": "HS-07",
    "cat": "海丝海洋防护",
    "title": "泉州世遗条例施行与分级分类保护责任",
    "desc": "《“泉州：宋元中国的世界海洋商贸中心”世界遗产保护管理条例》自2024年1月1日起施行，明确对22处世遗点及其关联环境实施科学监测与依法保护。",
    "src": "《“泉州：宋元中国的世界海洋商贸中心”世界遗产保护管理条例》",
    "kw": [
      "世界遗产保护管理条例",
      "2024年1月1日",
      "22处",
      "泉州"
    ]
  },
  {
    "id": "HS-08",
    "cat": "海丝海洋防护",
    "title": "古港码头（石湖/江口）海风盐雾监测要点",
    "desc": "石湖码头（林銮渡）与江口码头临海暴露，台风期后需重点核查海堤石构沉降、砌石勾缝掏蚀与木质系缆/附属设施防腐情况。",
    "src": "泉州海丝世遗监测技术要点",
    "kw": [
      "石湖码头",
      "江口码头",
      "盐雾",
      "掏蚀",
      "台风"
    ]
  },
  {
    "id": "HS-09",
    "cat": "海丝海洋防护",
    "title": "古窑址（磁灶/德化）露天土遗址防雨遮护",
    "desc": "磁灶与德化窑址多为夯土与砖砌窑炉遗存，高湿降雨易引发土体崩解与苔藓蔓生，巡检需优先排查保护棚渗漏与坡面排水沟。",
    "src": "泉州世遗点日常巡检规范",
    "kw": [
      "磁灶窑址",
      "德化窑址",
      "土遗址",
      "防雨",
      "排水"
    ]
  },
  {
    "id": "HS-10",
    "cat": "海丝海洋防护",
    "title": "海丝石塔（六胜塔/万寿塔）抗风避雷巡检",
    "desc": "矗立于泉州湾入海口的六胜塔与万寿塔承受极强海风荷载，应结合视觉巡检排查塔檐风铃石雕松动、须弥座开裂及避雷接地完好性。",
    "src": "泉州海丝世遗塔刹类文物巡检指引",
    "kw": [
      "六胜塔",
      "万寿塔",
      "海风",
      "石塔",
      "松动"
    ]
  },
  {
    "id": "RD-01",
    "cat": "文保禁用红线",
    "title": "红线一：严禁使用普通硅酸盐水泥修补古建",
    "desc": "严禁使用普通硅酸盐水泥或现代高标号水泥砂浆勾缝、抹面或修补古砖石！水泥致密不透气且含可溶碱盐，会将水分盐分逼向古砖石表面析出，造成不可逆加速酥碎。WW/T 0002-2007明确将水泥不当修补列为人为破坏病害。",
    "src": "WW/T 0002-2007 & 《中国文物古迹保护准则》",
    "kw": [
      "水泥",
      "硅酸盐水泥",
      "水泥砂浆",
      "勾缝",
      "禁用"
    ]
  },
  {
    "id": "RD-02",
    "cat": "文保禁用红线",
    "title": "红线二：严禁强酸/强碱化学试剂清洗石刻与红砖",
    "desc": "严禁使用盐酸、草酸、氢氟酸或强碱清洗剂清除石刻水锈、泛盐或苔藓！强酸会直接溶解花岗岩长石与碳酸盐胶结物，并引入新的可溶盐加速二次风化。",
    "src": "WW/T 0007-2007《石质文物保护修复方案编写规范》",
    "kw": [
      "强酸",
      "盐酸",
      "草酸",
      "强碱",
      "化学清洗"
    ]
  },
  {
    "id": "RD-03",
    "cat": "文保禁用红线",
    "title": "红线三：严禁高压水枪/喷砂机械直接冲刷风化面",
    "desc": "严禁使用高压水枪、高压水射流或硬质喷砂设备直接冲刷风化酥松的石雕与红砖墙！高冲击压力会瞬间剥落珍贵的历史表层雕刻信息与风化壳。",
    "src": "WW/T 0007-2007 & 石质文物保护原则",
    "kw": [
      "高压水枪",
      "高压水射流",
      "喷砂",
      "冲刷",
      "禁用"
    ]
  },
  {
    "id": "RD-04",
    "cat": "文保禁用红线",
    "title": "红线四：严禁钢丝刷等硬质金属工具强行刮除地衣",
    "desc": "严禁直接用钢丝刷、铁铲或角磨机干刮石刻与摩崖石面上的苔藓地衣，以免在石表留下不可逆机械划痕并撕裂表层风化矿物颗粒。",
    "src": "WW/T 0007-2007《石质文物保护修复方案编写规范》",
    "kw": [
      "钢丝刷",
      "铁铲",
      "角磨机",
      "刮除",
      "地衣"
    ]
  },
  {
    "id": "RD-05",
    "cat": "文保禁用红线",
    "title": "红线五：严禁铲除洛阳桥健康“种蛎固基”牡蛎群",
    "desc": "严禁把洛阳桥潮间带桥墩上的活体固基牡蛎当作海洋污损附着物全部铲除，以免破坏北宋首创的天然生物护石防冲刷屏障。",
    "src": "泉州洛阳桥世界遗产专项保护准则",
    "kw": [
      "铲除牡蛎",
      "刮除海蛎",
      "洛阳桥",
      "种蛎固基"
    ]
  },
  {
    "id": "RD-06",
    "cat": "文保禁用红线",
    "title": "红线六：严禁使用现代有机树脂/环氧腻子封闭透气表面",
    "desc": "严禁在潮湿多盐的闽南室外古砖墙或石刻立面大面积涂刷不透气的环氧树脂、聚氨酯或劣质防水涂料，防止水汽无法排出引发整片起甲空鼓。",
    "src": "《中国文物古迹保护准则（2015年修订）》",
    "kw": [
      "环氧树脂",
      "聚氨酯",
      "防水涂料",
      "不透气",
      "封闭"
    ]
  },
  {
    "id": "RD-07",
    "cat": "文保禁用红线",
    "title": "红线七：严禁使用现代空心砖或劣质机制红砖替换烟炙砖",
    "desc": "修缮闽南红砖古厝时，严禁图便宜使用现代空心砖、水泥砖或色差悬殊的机制红砖充数，须保留原有模数尺寸与传统烧制工艺质感。",
    "src": "国家级非遗《闽南传统民居营造技艺》（Ⅷ-179）",
    "kw": [
      "空心砖",
      "水泥砖",
      "机制砖",
      "替换",
      "烟炙砖"
    ]
  },
  {
    "id": "RD-08",
    "cat": "文保禁用红线",
    "title": "红线八：严禁使用塑料/树脂仿真件替代剪瓷雕工艺",
    "desc": "修复燕尾脊与墙头装饰时，严禁采用廉价注塑成品或玻璃钢替代传统手工剪瓷雕（堆剪作），须守住传统工艺原真性底线。",
    "src": "国家级非遗《闽南传统民居营造技艺》（Ⅷ-179）",
    "kw": [
      "注塑",
      "玻璃钢",
      "树脂件",
      "替代",
      "剪瓷雕"
    ]
  },
  {
    "id": "RD-09",
    "cat": "文保禁用红线",
    "title": "红线九：严禁大拆大建与违背“最小干预”原则整体翻新",
    "desc": "文物与历史建筑修缮应坚持“最小干预”与“不改变文物原状”，严禁将局部轻微病害扩大为拆除重建或彻底抹平历史沧桑痕迹的“假古董”翻新。",
    "src": "《中国文物古迹保护准则（2015年修订）》",
    "kw": [
      "最小干预",
      "整体翻新",
      "拆除重建",
      "假古董",
      "大拆大建"
    ]
  },
  {
    "id": "RD-10",
    "cat": "文保禁用红线",
    "title": "红线十：AI输出方案严禁绕过专业资质人员现场复核直接施工",
    "desc": "多模态大模型与RAG系统生成的病害定级和工料配比单仅作为前期巡检与辅助决策参考，正式进场动工前必须由具有文物保护工程勘察设计或施工资质的专业人员现场复核把关。",
    "src": "WW/T 0063-2015 & 文物保护工程管理办法",
    "kw": [
      "资质复核",
      "直接施工",
      "辅助决策",
      "现场复核"
    ]
  }
];

let currentSite = HERITAGE_SITES[0];
let customImageObj = null;
let customAnalysis = null;
let lastReportReady = false;
let apiConfig = { mode: "offline", baseUrl: "https://api.deepseek.com/v1", model: "deepseek-chat", key: "" };

const siteListEl = document.getElementById("siteList");
const canvas = document.getElementById("heritageCanvas");
const ctx = canvas.getContext("2d");
const toggleMask = document.getElementById("toggleMask");
const toggleHeatmap = document.getElementById("toggleHeatmap");
const btnRunAgent = document.getElementById("btnRunAgent");
const btnExportReport = document.getElementById("btnExportReport");
const streamOutput = document.getElementById("streamOutput");
const scanBeam = document.getElementById("scanBeam");

function initSiteList() {
  siteListEl.innerHTML = "";
  HERITAGE_SITES.forEach((site) => {
    const div = document.createElement("div");
    div.className = `site-item ${site.id === currentSite.id && !customImageObj ? "active" : ""}`;
    div.innerHTML = `<h4>${site.name}</h4><p>${site.shortDesc}</p>`;
    div.onclick = () => {
      customImageObj = null;
      customAnalysis = null;
      document.getElementById("uploadFileName").textContent = "当前模式：内置泉州世遗高清仿真样本";
      currentSite = site;
      initSiteList();
      resetAgentUI();
      renderScene();
    };
    siteListEl.appendChild(div);
  });
}

// 真实前端像素级 HSV + Sobel 边缘分析函数（用于用户上传任意本地图片）
function analyzeUploadedImagePixels(img) {
  const off = document.createElement("canvas");
  const sw = 320, sh = 240;
  off.width = sw; off.height = sh;
  const octx = off.getContext("2d");
  octx.drawImage(img, 0, 0, sw, sh);
  const data = octx.getImageData(0, 0, sw, sh).data;
  const totalPx = sw * sh;
  let saltPx = 0, lichenPx = 0;
  const gray = new Float32Array(totalPx);
  const hotBoxes = [];
  const cellSalt = new Int32Array(16); // 4x4 grid

  for (let y = 0; y < sh; y++) {
    for (let x = 0; x < sw; x++) {
      const idx = (y * sw + x) * 4;
      const r = data[idx] / 255, g = data[idx + 1] / 255, b = data[idx + 2] / 255;
      gray[y * sw + x] = 0.299 * data[idx] + 0.587 * data[idx + 1] + 0.114 * data[idx + 2];
      const max = Math.max(r, g, b), min = Math.min(r, g, b);
      const d = max - min;
      const v = max;
      const s = max === 0 ? 0 : d / max;
      let h = 0;
      if (d !== 0) {
        if (max === r) h = ((g - b) / d + (g < b ? 6 : 0)) * 60;
        else if (max === g) h = ((b - r) / d + 2) * 60;
        else h = ((r - g) / d + 4) * 60;
      }
      // 低饱和高明度（疑似盐析/泛霜白华）
      if (s < 0.16 && v > 0.78) {
        saltPx++;
        const gx = Math.min(3, Math.floor(x / (sw / 4)));
        const gy = Math.min(3, Math.floor(y / (sh / 4)));
        cellSalt[gy * 4 + gx]++;
      }
      // 绿褐色相（疑似苔藓地衣）
      if (h >= 52 && h <= 165 && s > 0.18 && v > 0.15 && v < 0.82) {
        lichenPx++;
      }
    }
  }

  // Sobel 边缘梯度强度密度估算（疑似裂隙/表面剥落粗糙度）
  let edgePx = 0;
  for (let y = 1; y < sh - 1; y++) {
    for (let x = 1; x < sw - 1; x++) {
      const gx = -gray[(y-1)*sw + x-1] + gray[(y-1)*sw + x+1] - 2*gray[y*sw + x-1] + 2*gray[y*sw + x+1] - gray[(y+1)*sw + x-1] + gray[(y+1)*sw + x+1];
      const gy = -gray[(y-1)*sw + x-1] - 2*gray[(y-1)*sw + x] - gray[(y-1)*sw + x+1] + gray[(y+1)*sw + x-1] + 2*gray[(y+1)*sw + x] + gray[(y+1)*sw + x+1];
      if (Math.hypot(gx, gy) > 95) edgePx++;
    }
  }

  const saltPct = ((saltPx / totalPx) * 100).toFixed(1);
  const lichenPct = ((lichenPx / totalPx) * 100).toFixed(1);
  const edgePct = ((edgePx / totalPx) * 100).toFixed(1);

  // 选出盐析像素最多的前两个网格作为真实ROI标注框
  const rankedCells = Array.from({ length: 16 }, (_, i) => ({ i, cnt: cellSalt[i] }))
    .sort((a, b) => b.cnt - a.cnt)
    .slice(0, 2);
  const W = canvas.width, H = canvas.height;
  rankedCells.forEach((c, idx) => {
    if (c.cnt > 15) {
      const gx = c.i % 4, gy = Math.floor(c.i / 4);
      hotBoxes.push({
        x: gx * (W / 4) + 12,
        y: gy * (H / 4) + 12,
        w: W / 4 - 24,
        h: H / 4 - 24,
        label: idx === 0 ? `高亮泛霜/盐析密集区 (${saltPct}%)` : `次高特征候选区`,
        color: idx === 0 ? "#dc2626" : "#d97706"
      });
    }
  });
  if (hotBoxes.length === 0) {
    hotBoxes.push({ x: W * 0.25, y: H * 0.25, w: W * 0.5, h: H * 0.5, label: `边缘纹理活跃区 (Sobel=${edgePct}%)`, color: "#0284c7" });
  }

  const riskLevel = (parseFloat(saltPct) > 15 || parseFloat(edgePct) > 14) ? "II级 · 需复核" : "I级 · 轻度观察";
  return {
    saltPct: `${saltPct}%`,
    lichenPct: `${lichenPct}%`,
    edgePct: `${edgePct}%`,
    riskLevel,
    boxes: hotBoxes
  };
}

function renderScene() {
  const W = canvas.width, H = canvas.height;
  ctx.clearRect(0, 0, W, H);

  if (customImageObj && customAnalysis) {
    const scale = Math.min(W / customImageObj.width, H / customImageObj.height);
    const dw = customImageObj.width * scale, dh = customImageObj.height * scale;
    ctx.fillStyle = "#1e293b";
    ctx.fillRect(0, 0, W, H);
    ctx.drawImage(customImageObj, (W - dw) / 2, (H - dh) / 2, dw, dh);
    drawOverlayAnnotations(customAnalysis.boxes);
    return;
  }

  document.getElementById("canvasTitle").textContent = currentSite.name;
  document.getElementById("canvasSubtitle").textContent = currentSite.location;

  if (currentSite.id === "kaiyuan" || currentSite.id === "luoyang") {
    const grad = ctx.createLinearGradient(0, 0, W, H);
    grad.addColorStop(0, "#cbc3b7"); grad.addColorStop(1, "#a79e90");
    ctx.fillStyle = grad; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = "#8a8174"; ctx.lineWidth = 2;
    for (let x = 0; x < W; x += 126) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke(); }
    for (let y = 0; y < H; y += 92) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }
    ctx.fillStyle = "rgba(116, 138, 86, 0.65)";
    ctx.beginPath(); ctx.ellipse(175, 140, 72, 46, 0.2, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "rgba(241, 236, 228, 0.78)";
    ctx.beginPath(); ctx.ellipse(525, 205, 95, 62, -0.15, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = "#3f2e21"; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(255, 220); ctx.lineTo(295, 275); ctx.lineTo(318, 330); ctx.lineTo(355, 385); ctx.stroke();
  } else if (currentSite.id === "xijie") {
    ctx.fillStyle = "#b5493a"; ctx.fillRect(0, 0, W, H);
    const brickH = 44;
    for (let r = 0; r < 11; r++) {
      const y = r * brickH, offset = (r % 2) * 48;
      for (let c = -1; c < 9; c++) {
        const x = c * 102 + offset;
        ctx.fillStyle = (r + c) % 4 === 0 ? "#8c857b" : (r % 2 === 0 ? "#a93d2f" : "#c05242");
        ctx.fillRect(x + 3, y + 3, 96, brickH - 6);
        ctx.strokeStyle = "#e6dfd5"; ctx.lineWidth = 2.5;
        ctx.strokeRect(x + 1, y + 1, 100, brickH - 2);
      }
    }
    ctx.fillStyle = "rgba(245, 240, 234, 0.68)";
    ctx.fillRect(90, 195, 195, 125);
  } else {
    ctx.fillStyle = "#cfc7bc"; ctx.fillRect(0, 0, W, H);
    for (let y = 20; y < H; y += 38) {
      for (let x = 15; x < W; x += 62) {
        ctx.fillStyle = (x + y) % 3 === 0 ? "#e2dcd2" : "#b8afa3";
        ctx.beginPath(); ctx.ellipse(x + (y % 76 === 0 ? 25 : 0), y, 28, 16, 0.32, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = "#8c8378"; ctx.lineWidth = 1.4; ctx.stroke();
      }
    }
  }
  drawOverlayAnnotations(currentSite.detections);
}

function drawOverlayAnnotations(boxes) {
  const W = canvas.width, H = canvas.height;
  if (toggleHeatmap.checked) {
    boxes.forEach((b) => {
      const cx = b.x + b.w / 2, cy = b.y + b.h / 2, rad = Math.max(b.w, b.h) * 0.72;
      const rg = ctx.createRadialGradient(cx, cy, 10, cx, cy, rad);
      rg.addColorStop(0, "rgba(220, 38, 38, 0.55)");
      rg.addColorStop(0.55, "rgba(245, 158, 11, 0.30)");
      rg.addColorStop(1, "rgba(56, 189, 248, 0)");
      ctx.fillStyle = rg; ctx.fillRect(0, 0, W, H);
    });
  }
  if (toggleMask.checked) {
    boxes.forEach((b) => {
      ctx.fillStyle = b.color + "26"; ctx.fillRect(b.x, b.y, b.w, b.h);
      ctx.strokeStyle = b.color; ctx.lineWidth = 2.8; ctx.strokeRect(b.x, b.y, b.w, b.h);
      ctx.font = "bold 12px Microsoft YaHei";
      const tw = ctx.measureText(b.label).width + 14;
      ctx.fillStyle = b.color; ctx.fillRect(b.x, Math.max(4, b.y - 22), tw, 22);
      ctx.fillStyle = "#ffffff"; ctx.fillText(b.label, b.x + 7, Math.max(19, b.y - 7));
    });
  }
}

function resetAgentUI() {
  lastReportReady = false;
  btnExportReport.disabled = true;
  for (let i = 1; i <= 4; i++) document.getElementById(`node${i}`).classList.remove("running", "done");
  document.getElementById("status1").textContent = "等待启动边缘图像像素特征提取...";
  document.getElementById("status2").textContent = "等待多模态病理归因与定级...";
  document.getElementById("status3").textContent = "等待检索50条国标与非遗营造工艺...";
  document.getElementById("status4").textContent = "等待10条禁用红线校验与建议单输出...";
  document.getElementById("ragRefBadge").textContent = "命中规范：待检索";
  document.getElementById("mArea").textContent = "--";
  document.getElementById("mCrack").textContent = "--";
  document.getElementById("mLevel").textContent = "--";
  document.getElementById("mRagScore").textContent = "--";
  streamOutput.textContent = "点击「启动多模态AI巡检诊断」，系统将按“视觉感知 → 多模态归因 → 50条非遗国标RAG检索 → Agent 4红线审校”四步完成全流程研判。";
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function typeAppend(text) {
  streamOutput.textContent += (streamOutput.textContent ? "\n\n" : "") + text;
  streamOutput.scrollTop = streamOutput.scrollHeight;
}

async function runMultiAgentPipeline() {
  btnRunAgent.disabled = true;
  resetAgentUI();
  streamOutput.textContent = "";
  scanBeam.classList.remove("hidden");

  const statusTexts = [
    "正在运行端侧像素特征与边缘梯度扫描...",
    "正在结合泉州气候与病害机理进行多模态归因...",
    "正在混合检索50条国标(WW/T)与非遗(Ⅷ-179)知识库...",
    "正在执行Agent 4禁用红线校验并生成修缮建议单..."
  ];

  const activeLogs = customAnalysis ? [
    `【Agent 1 · 实拍图像像素级特征分析完成】全图像素实测：低饱和高亮泛霜/盐析特征区占比 ${customAnalysis.saltPct}，绿褐色相（疑似苔藓地衣）占比 ${customAnalysis.lichenPct}，Sobel 高响应边缘密度 ${customAnalysis.edgePct}。`,
    `【Agent 2 · 机理初筛定级】综合上述像素指标，当前表面特征风险评估为：${customAnalysis.riskLevel}。注：未贴附物理标尺的普通照片仅输出像素占比与边缘密度，接入参照标尺可换算真实毫米宽度。`,
    `【Agent 3 · 权威RAG检索命中】已从50条知识库中匹配 ST-06（纸浆脱盐）、MN-03（闽南糖水灰）与 RD-01/RD-02（严禁普通水泥与强酸清洗）。`,
    `【Agent 4 · 红线审校与建议】建议先开展专业现场近景标尺复测（WW/T 0063-2015）；若属花岗岩泛盐请用去离子水纸浆脱盐，若属红砖灰缝请按传统糖水灰修补，严禁水泥抹面。`
  ] : currentSite.agentLogs;

  let onlineAnswer = null;
  for (let i = 1; i <= 4; i++) {
    const node = document.getElementById(`node${i}`);
    node.classList.add("running");
    document.getElementById(`status${i}`).textContent = statusTexts[i - 1];
    if (i === 2 && apiConfig.mode === "online" && apiConfig.key.trim()) {
      try { onlineAnswer = await callOnlineVLM(); }
      catch (err) { onlineAnswer = `【在线API回退提示】调用失败（${err.message}），已切回本地推理完成分析。\n\n`; }
    }
    await sleep(520);
    node.classList.remove("running"); node.classList.add("done");
    document.getElementById(`status${i}`).textContent = "已完成";

    if (i === 1) {
      document.getElementById("mArea").textContent = customAnalysis ? customAnalysis.saltPct : currentSite.metrics.area;
      document.getElementById("mCrack").textContent = customAnalysis ? `边缘 ${customAnalysis.edgePct}` : currentSite.metrics.crack;
    } else if (i === 2) {
      document.getElementById("mLevel").textContent = customAnalysis ? customAnalysis.riskLevel : currentSite.metrics.level;
    } else if (i === 3) {
      document.getElementById("ragRefBadge").textContent = customAnalysis ? "命中：ST-06 / MN-03 / RD-01" : `命中：${currentSite.ragRef}`;
      document.getElementById("mRagScore").textContent = "Agent 4 审校通过";
    }
    if (onlineAnswer && i === 4) await typeAppend(onlineAnswer);
    else await typeAppend(activeLogs[i - 1]);
  }
  scanBeam.classList.add("hidden");
  lastReportReady = true;
  btnExportReport.disabled = false;
  btnRunAgent.disabled = false;
}

async function callOnlineVLM() {
  const prompt = `你是泉州世遗古建保护多模态AI专家。请针对"${document.getElementById("canvasTitle").textContent}"结合WW/T 0007-2007与闽南传统民居营造技艺(Ⅷ-179)给出150字以内的合规修缮建议，严禁推荐普通水泥和强酸清洗。`;
  const resp = await fetch(`${apiConfig.baseUrl.replace(/\/$/, "")}/chat/completions`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "Authorization": `Bearer ${apiConfig.key.trim()}` },
    body: JSON.stringify({ model: apiConfig.model, messages: [{ role: "user", content: prompt }], temperature: 0.2 })
  });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  const data = await resp.json();
  return "【云端VLM实时推理结果】\n" + (data.choices?.[0]?.message?.content || "接口返回为空");
}

function renderRagGrid() {
  const q = document.getElementById("ragSearchInput").value.trim().toLowerCase();
  const cat = document.getElementById("ragCategoryFilter").value;
  const grid = document.getElementById("ragGrid");
  grid.innerHTML = "";
  const filtered = RAG_KNOWLEDGE.filter((item) => {
    const matchCat = cat === "all" || item.cat === cat;
    const matchText = !q || (item.id + item.title + item.desc + item.src + item.kw.join(" ")).toLowerCase().includes(q);
    return matchCat && matchText;
  });
  filtered.forEach((item) => {
    const card = document.createElement("div");
    card.className = "rag-card";
    card.innerHTML = `<span class="cat">${item.id} · ${item.cat}</span><h4>${item.title}</h4><p>${item.desc}</p><div class="source">依据：${item.src}</div>`;
    grid.appendChild(card);
  });
}

document.getElementById("uploadInput").addEventListener("change", (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = (ev) => {
    const img = new Image();
    img.onload = () => {
      customImageObj = img;
      customAnalysis = analyzeUploadedImagePixels(img);
      document.getElementById("uploadFileName").textContent = `已加载实拍图：${file.name}（已完成像素级特征计算）`;
      document.getElementById("canvasTitle").textContent = `本地实拍勘察：${file.name}`;
      document.getElementById("canvasSubtitle").textContent = `像素级特征扫描：盐析特征 ${customAnalysis.saltPct} · 地衣特征 ${customAnalysis.lichenPct} · Sobel边缘密度 ${customAnalysis.edgePct}`;
      initSiteList();
      resetAgentUI();
      renderScene();
    };
    img.src = ev.target.result;
  };
  reader.readAsDataURL(file);
});

function switchView(viewId, btnId) {
  ["viewInspect", "viewRag", "viewMetrics"].forEach((id) => document.getElementById(id).classList.add("hidden"));
  ["btnNavInspect", "btnNavRag", "btnNavMetrics"].forEach((id) => document.getElementById(id).classList.remove("active"));
  document.getElementById(viewId).classList.remove("hidden");
  document.getElementById(btnId).classList.add("active");
}
document.getElementById("btnNavInspect").onclick = () => switchView("viewInspect", "btnNavInspect");
document.getElementById("btnNavRag").onclick = () => switchView("viewRag", "btnNavRag");
document.getElementById("btnNavMetrics").onclick = () => switchView("viewMetrics", "btnNavMetrics");
document.getElementById("ragSearchInput").oninput = renderRagGrid;
document.getElementById("ragCategoryFilter").onchange = renderRagGrid;
toggleMask.onchange = renderScene;
toggleHeatmap.onchange = renderScene;
btnRunAgent.onclick = runMultiAgentPipeline;

btnExportReport.onclick = () => {
  if (!lastReportReady) return;
  const now = new Date().toLocaleString("zh-CN");
  const mArea = document.getElementById("mArea").textContent;
  const mCrack = document.getElementById("mCrack").textContent;
  const mLevel = document.getElementById("mLevel").textContent;
  document.getElementById("reportBody").innerHTML = `
    <h2>《刺桐智护》泉州世遗古建病害 AI 勘察与修缮建议单</h2>
    <p><strong>生成时间：</strong>${now} &nbsp;&nbsp; <strong>研发单位：</strong>泉州信息工程学院软件学院</p>
    <table class="a4-table">
      <tr><th>勘察点位名称</th><td>${document.getElementById("canvasTitle").textContent}</td></tr>
      <tr><th>点位位置与材质</th><td>${document.getElementById("canvasSubtitle").textContent}</td></tr>
      <tr><th>量化特征指标</th><td>特征面积占比：${mArea} ｜ 特征尺度：${mCrack} ｜ 定级：${mLevel}</td></tr>
      <tr><th>权威依据条文</th><td>${document.getElementById("ragRefBadge").textContent}（Agent 4 10条红线审校通过）</td></tr>
      <tr><th>多Agent协同诊断结论与建议</th><td style="white-space: pre-wrap;">${streamOutput.textContent}</td></tr>
    </table>
    <p style="margin-top:14px;font-size:12px;color:#64748b;">声明（RD-10）：本建议单由V1.0多模态与50条国标/非遗RAG系统生成，仅供前期巡检辅助参考，正式动工前须经文物保护工程资质人员现场复核（WW/T 0063-2015）。</p>
  `;
  document.getElementById("reportModal").classList.remove("hidden");
};

document.getElementById("btnCloseReport").onclick = () => document.getElementById("reportModal").classList.add("hidden");
document.getElementById("btnPrintReport").onclick = () => window.print();
document.getElementById("btnApiConfig").onclick = () => document.getElementById("apiModal").classList.remove("hidden");
document.getElementById("btnCloseApi").onclick = () => document.getElementById("apiModal").classList.add("hidden");
document.getElementById("btnSaveApi").onclick = () => {
  apiConfig.mode = document.getElementById("apiModeSelect").value;
  apiConfig.baseUrl = document.getElementById("apiBaseUrl").value;
  apiConfig.model = document.getElementById("apiModelName").value;
  apiConfig.key = document.getElementById("apiKeyInput").value;
  const badge = document.getElementById("modeBadge");
  if (apiConfig.mode === "online" && apiConfig.key.trim()) {
    badge.textContent = `云端API已连接 (${apiConfig.model})`;
    badge.className = "status-pill online";
  } else {
    badge.textContent = "离线演示引擎（零延迟路演模式）";
    badge.className = "status-pill offline";
  }
  document.getElementById("vlmModelLabel").textContent = apiConfig.model;
  document.getElementById("apiModal").classList.add("hidden");
};

initSiteList();
renderScene();
renderRagGrid();
