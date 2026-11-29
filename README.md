# 刺桐智护（Citong-AI Heritage）

> 面向泉州世遗石刻与闽南红砖古厝病害的多模态大模型智能巡检与修缮辅助平台  
> 泉州信息工程学院 · 软件学院（2026 年“挑战杯”人工智能+应用赛）

## 项目简介

针对“泉州：宋元中国的世界海洋商贸中心”22处世界遗产及全域 5,300 余处不可移动文物在滨海高湿高盐雾环境下易发花岗岩盐析结晶、结构微裂隙、生物地衣侵蚀与闽南红砖酥碱等问题，以及通用多模态大模型在古建修缮场景中容易输出违背文物保护规范（如普通硅酸盐水泥勾缝、强酸洗石、高压水枪冲刷）等风险，团队设计并实现了端云协同、Multi-Agent 闭环审校的智能巡检平台《刺桐智护》。

系统严格对标国家文物局行业标准 **WW/T 0002-2007**、**WW/T 0007-2007**、**WW/T 0063-2015**、《中国文物古迹保护准则（2015年修订）》、国家级非物质文化遗产 **《闽南传统民居营造技艺》（项目编号 Ⅷ-179）** 及《“泉州：宋元中国的世界海洋商贸中心”世界遗产保护管理条例》（2024年1月1日施行）。

## 核心架构与功能

1. **端侧轻量化视觉感知**：基于 HSV 色彩空间约束与灰度黑帽变换（Black-Hat）+ Euclidean 距离变换，实现盐析泛霜、苔藓地衣、微裂隙毫米级定量测宽与红砖酥碱像素级特征提取。
2. **50 条权威国标与非遗（Ⅷ-179）混合 RAG 引擎**：人工校对构建 [minnan_heritage_rag_kb.json](benchmarks/minnan_heritage_rag_kb.json)（`ST-01~15`、`MN-01~15`、`HS-01~10`、`RD-01~10`），采用 BM25 稀疏检索与中文 2/3-gram 字符余弦融合，消除现场口语描述与规范条文间的词汇鸿沟。
3. **Agent 4 文保禁用红线上下文审校**：结合分句切片、9 类违规工艺词表与前向否定上下文过滤，拦截未否定的破坏性施工建议并强制嵌入 `RD-10` 专业资质人员现场复核声明。
4. **免安装 Web 交互工作台**：根目录即静态站点，支持四大典型泉州世遗/古厝点位演示、本地实拍图像逐像素 HSV/Sobel 扫描、离线/云端 OpenAI 兼容大模型（DeepSeek / Qwen-VL）热切换与标准 A4 勘察建议单 PDF 导出。

## 基准评测与试点调研实测结果

| 评测维度 | 测试集 / 规模 | 核心实测指标 | 复现脚本与日志 |
| :--- | :--- | :--- | :--- |
| **实验一：端侧视觉分割与测宽** | 60 张可控退化图像（80 独立任务） | 宏平均 IoU **97.20%**，F1 **98.47%**，裂隙 MAE **0.0019 mm**，均值延迟 **1.27 ms** | [exp1_cv_benchmark.py](benchmarks/exp1_cv_benchmark.py) |
| **实验二：混合 RAG 检索** | 50 条知识库 · 40 组勘察查询 | Recall@1 `65.0% →` **87.5%**，Recall@3 **97.5%**，Recall@5 **100.0%**，MRR **0.9258**（`0.160 ms`） | [exp2_rag_guardrail_benchmark.py](benchmarks/exp2_rag_guardrail_benchmark.py) |
| **实验二：Agent 4 红线对抗审校** | 60 例含否定陷阱修缮草案 | 拦截召回率 **100.0%**，精确率 **96.8%**，准确率 **98.3%**（`TP=30, FP=1, TN=29, FN=0`） | [exp2_guardrail_results.csv](benchmarks/exp2_guardrail_results.csv) |
| **实验三：DeepSeek-Chat 实时消融** | 在线 API · 20 组泉州古建场景 | 国标引用率 `5.0% →` **100.0%**；核心工艺覆盖率 `41.2% →` **77.9%**；红线无冲突合规率 `70.0% →` **95.0%** | [exp3_raw_transcripts.json](benchmarks/exp3_raw_transcripts.json) |
| **首期试点用户调研** | 问卷星回收有效样本 **N=12** | 痛点前二：测宽难（`3.00` 分）与工艺缺（`2.83` 分）；75.0% 认可非遗红线与 A4 建议单，91.7% 认可离线免安装 | [survey_pilot_summary.json](benchmarks/survey_pilot_summary.json) |

## 快速运行与复现

### 1. 运行 Web 交互演示原型

- **本地预览**：直接在浏览器打开根目录 `index.html`，或运行：
  ```bash
  python -m http.server 8080
  ```
- **GitHub Pages 在线发布**：在 GitHub 仓库的 `Settings -> Pages` 中将 `Source` 设为 `Deploy from a branch`（`main` 分支 `/ (root)` 目录）即可直接在线体验。
- 支持零密钥离线演示；如需实时联网推理，可在页面右上角「大模型API配置」中临时填入个人 API Key（仅存于浏览器当前会话内存，不写入磁盘或代码）。

### 2. 复现基准实验

```bash
pip install numpy opencv-python
python benchmarks/exp1_cv_benchmark.py
python benchmarks/exp2_rag_guardrail_benchmark.py
```

如需运行实验三在线大模型消融对照（需自行配置 `DEEPSEEK_API_KEY` 环境变量）：

```bash
export DEEPSEEK_API_KEY="your-api-key"
python benchmarks/exp3_deepseek_ablation_benchmark.py
```

## 目录结构

```text
.
├── index.html                                  # Web 多模态交互巡检工作台入口
├── app.js                                      # 像素特征提取、50条RAG与Multi-Agent演示引擎
├── styles.css                                  # 新中式数字文保界面样式
└── benchmarks/
    ├── minnan_heritage_rag_kb.json             # 50条WW/T国标与非遗(Ⅷ-179)结构化知识库
    ├── exp1_cv_benchmark.py                    # 实验一：OpenCV 视觉感知基准评测脚本
    ├── exp2_rag_guardrail_benchmark.py         # 实验二：混合RAG与Agent 4红线对抗评测脚本
    ├── exp3_deepseek_ablation_benchmark.py     # 实验三：DeepSeek 在线 API 消融评测脚本
    ├── exp*_summary.json / *.csv               # 实测结果摘要与明细记录
    ├── exp3_raw_transcripts.json               # 20组在线 API 对照原文与官方 request_id
    ├── official_data_sources.md                # 官方文旅/文物普查数据与学术文献出处清单
    └── survey_pilot_summary.json               # 首期试点问卷调研脱敏汇总结果
```
