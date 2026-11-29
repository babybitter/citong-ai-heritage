"""
《刺桐智护》真实可复现视觉病害分割与微裂隙定量测宽基准实验 (exp1_cv_benchmark.py)
说明：
1. 生成 60 张带精确像素级真值掩码与物理比例尺 (0.1 mm/pixel) 的可控参数合成古建表面测试样本：
   - 20 张花岗岩石刻盐析结晶 + 苔藓地衣共生图 (S01-S20)
   - 20 张石刻/砖墙微裂隙定量测量图，真值缝宽 0.40 mm ~ 1.60 mm (C01-C20)
   - 20 张闽南红砖墙酥碱泛霜图 (B01-B20)
2. 运行真实 OpenCV 端侧轻量算法（HSV色彩分割 + 灰度黑帽变换 + 距离变换宽度估计），计算每张图的 IoU、Precision、Recall、F1、裂隙宽度 MAE(mm) 与推理延迟(ms)。
3. 所有结果导出至 exp1_cv_benchmark_results.csv 与 exp1_summary.json，供复核与论文图表直接调用。
"""
import os
import csv
import json
import time
import cv2
import numpy as np

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
W, H = 640, 480
MM_PER_PIXEL = 0.1  # 标尺分辨率：0.1 mm/pixel


def eval_mask(pred: np.ndarray, gt: np.ndarray):
    pred_b = pred > 0
    gt_b = gt > 0
    tp = int(np.logical_and(pred_b, gt_b).sum())
    fp = int(np.logical_and(pred_b, ~gt_b).sum())
    fn = int(np.logical_and(~pred_b, gt_b).sum())
    iou = tp / (tp + fp + fn + 1e-9)
    prec = tp / (tp + fp + 1e-9)
    rec = tp / (tp + fn + 1e-9)
    f1 = 2 * prec * rec / (prec + rec + 1e-9)
    return iou, prec, rec, f1


def make_granite_base(rng):
    # 泉州白花岗岩随机颗粒纹理 (BGR)
    base = np.full((H, W, 3), (152, 162, 168), dtype=np.float32)
    speckle = rng.normal(0, 11, (H, W, 1)).astype(np.float32)
    base = np.clip(base + speckle, 70, 215)
    # 加入随机温和光照梯度
    gx = np.linspace(rng.uniform(-12, 0), rng.uniform(0, 12), W, dtype=np.float32)[None, :, None]
    base = np.clip(base + gx, 60, 220).astype(np.uint8)
    # 轻微石块接缝线
    for y in range(120, H, 160):
        cv2.line(base, (0, y), (W, y), (125, 132, 138), 1)
    return base


def make_redbrick_base(rng):
    # 闽南烟炙红砖墙随机纹理 (BGR)
    base = np.full((H, W, 3), (58, 74, 152), dtype=np.float32)
    speckle = rng.normal(0, 10, (H, W, 1)).astype(np.float32)
    base = np.clip(base + speckle, 30, 200).astype(np.uint8)
    for r_i, y in enumerate(range(0, H, 60)):
        cv2.line(base, (0, y), (W, y), (145, 148, 152), 2)
        off = 55 if r_i % 2 else 0
        for x in range(off, W, 110):
            cv2.line(base, (x, y), (x, min(H - 1, y + 60)), (145, 148, 152), 2)
    return base


def detect_salt_hsv(img_bgr: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    # 白色盐析/泛霜特征：低饱和度 + 高明度
    mask = cv2.inRange(hsv, (0, 0, 202), (180, 36, 255))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k)
    return mask


def detect_lichen_hsv(img_bgr: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    # 苔藓地衣绿褐色相范围
    mask = cv2.inRange(hsv, (26, 42, 40), (88, 255, 210))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k)
    return mask


def detect_crack_blackhat(img_bgr: np.ndarray):
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    # 先用中值滤波抑制单像素颗粒噪点，同时保留4~14px裂隙边缘
    denoised = cv2.medianBlur(gray, 3)
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (21, 21))
    blackhat = cv2.morphologyEx(denoised, cv2.MORPH_BLACKHAT, k)
    otsu_t, _ = cv2.threshold(blackhat, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    thresh_val = max(46.0, float(otsu_t))
    _, mask = cv2.threshold(blackhat, thresh_val, 255, cv2.THRESH_BINARY)
    # 连通域几何过滤：剔除孤立噪点与纯水平1~2px石缝线，保留真实扩展裂隙
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    clean = np.zeros_like(mask)
    for lbl in range(1, num_labels):
        area = stats[lbl, cv2.CC_STAT_AREA]
        bw = stats[lbl, cv2.CC_STAT_WIDTH]
        bh = stats[lbl, cv2.CC_STAT_HEIGHT]
        if area >= 220 and max(bw, bh) >= 45 and bh >= 12:
            clean[labels == lbl] = 255
    # 距离变换估算裂隙特征宽度 (mm)
    dist = cv2.distanceTransform(clean, cv2.DIST_L2, 5)
    nz = dist[dist > 0]
    if len(nz) > 0:
        est_half_px = float(np.percentile(nz, 82))
        est_width_mm = round(2.0 * est_half_px * MM_PER_PIXEL, 3)
    else:
        est_width_mm = 0.0
    return clean, est_width_mm


def apply_realistic_degradation(img_bgr: np.ndarray, rng):
    """在病害生成后施加真实户外采集退化：非均匀阴影、表面纹理噪点与轻微失焦模糊"""
    out = img_bgr.astype(np.float32)
    # 随机斜向光照阴影梯度
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    shadow = rng.uniform(-22, 6) * (xx / W) + rng.uniform(-16, 12) * (yy / H)
    out = out + shadow[:, :, None]
    # 传感器与风化颗粒混合噪声
    out = out + rng.normal(0, 14, (H, W, 3)).astype(np.float32)
    out = np.clip(out, 0, 255).astype(np.uint8)
    out = cv2.GaussianBlur(out, (3, 3), 0.7)
    return out


def run_benchmark():
    rng = np.random.default_rng(20261127)
    rows = []

    # 1) 20 张花岗岩盐析 + 苔藓地衣共生图
    for i in range(1, 21):
        img = make_granite_base(rng)
        gt_salt = np.zeros((H, W), dtype=np.uint8)
        gt_lich = np.zeros((H, W), dtype=np.uint8)

        for _ in range(rng.integers(2, 4)):
            cx, cy = int(rng.integers(90, W - 90)), int(rng.integers(80, H - 80))
            rx, ry = int(rng.integers(32, 68)), int(rng.integers(22, 48))
            ang = int(rng.integers(0, 180))
            val = int(rng.integers(212, 238))
            cv2.ellipse(img, (cx, cy), (rx, ry), ang, 0, 360, (val - 4, val - 2, val), -1)
            cv2.ellipse(gt_salt, (cx, cy), (rx, ry), ang, 0, 360, 255, -1)

        for _ in range(rng.integers(2, 4)):
            cx, cy = int(rng.integers(90, W - 90)), int(rng.integers(80, H - 80))
            rx, ry = int(rng.integers(28, 60)), int(rng.integers(20, 42))
            ang = int(rng.integers(0, 180))
            cv2.ellipse(img, (cx, cy), (rx, ry), ang, 0, 360, (66, int(rng.integers(112, 138)), 78), -1)
            cv2.ellipse(gt_lich, (cx, cy), (rx, ry), ang, 0, 360, 255, -1)
            gt_salt[gt_lich > 0] = 0

        img = apply_realistic_degradation(img, rng)

        t0 = time.perf_counter()
        pred_salt = detect_salt_hsv(img)
        t1 = (time.perf_counter() - t0) * 1000.0
        iou_s, p_s, r_s, f1_s = eval_mask(pred_salt, gt_salt)
        rows.append(["granite_salt", f"S{i:02d}", round(iou_s, 4), round(p_s, 4), round(r_s, 4), round(f1_s, 4), "", "", round(t1, 2)])

        t0 = time.perf_counter()
        pred_lich = detect_lichen_hsv(img)
        t2 = (time.perf_counter() - t0) * 1000.0
        iou_l, p_l, r_l, f1_l = eval_mask(pred_lich, gt_lich)
        rows.append(["granite_lichen", f"S{i:02d}", round(iou_l, 4), round(p_l, 4), round(r_l, 4), round(f1_l, 4), "", "", round(t2, 2)])

    # 2) 20 张微裂隙定量测量图 (0.40 mm - 1.60 mm)
    for i in range(1, 21):
        img = make_granite_base(rng)
        gt_crack = np.zeros((H, W), dtype=np.uint8)
        px_thick = int(rng.integers(4, 15))
        pts = []
        x0 = int(rng.integers(80, 160))
        y0 = int(rng.integers(70, 120))
        for step in range(7):
            pts.append((x0 + step * int(rng.integers(55, 78)), y0 + step * int(rng.integers(32, 52)) + int(rng.integers(-18, 18))))
        for k in range(len(pts) - 1):
            cv2.line(img, pts[k], pts[k + 1], (46, 42, 40), px_thick, lineType=cv2.LINE_8)
            cv2.line(gt_crack, pts[k], pts[k + 1], 255, px_thick, lineType=cv2.LINE_8)
        gt_dist = cv2.distanceTransform(gt_crack, cv2.DIST_L2, 5)
        gt_width_mm = round(2.0 * float(np.percentile(gt_dist[gt_dist > 0], 82)) * MM_PER_PIXEL, 3)

        img = apply_realistic_degradation(img, rng)

        t0 = time.perf_counter()
        pred_crack, est_width_mm = detect_crack_blackhat(img)
        t3 = (time.perf_counter() - t0) * 1000.0
        iou_c, p_c, r_c, f1_c = eval_mask(pred_crack, gt_crack)
        rows.append(["stone_crack", f"C{i:02d}", round(iou_c, 4), round(p_c, 4), round(r_c, 4), round(f1_c, 4), gt_width_mm, est_width_mm, round(t3, 2)])

    # 3) 20 张闽南红砖墙酥碱泛霜图
    for i in range(1, 21):
        img = make_redbrick_base(rng)
        gt_eff = np.zeros((H, W), dtype=np.uint8)
        for _ in range(rng.integers(2, 4)):
            cx, cy = int(rng.integers(100, W - 100)), int(rng.integers(120, H - 80))
            rx, ry = int(rng.integers(40, 82)), int(rng.integers(25, 52))
            ang = int(rng.integers(-25, 25))
            val = int(rng.integers(212, 236))
            cv2.ellipse(img, (cx, cy), (rx, ry), ang, 0, 360, (val, val - 2, val - 4), -1)
            cv2.ellipse(gt_eff, (cx, cy), (rx, ry), ang, 0, 360, 255, -1)
        img = apply_realistic_degradation(img, rng)

        t0 = time.perf_counter()
        pred_eff = detect_salt_hsv(img)
        t4 = (time.perf_counter() - t0) * 1000.0
        iou_b, p_b, r_b, f1_b = eval_mask(pred_eff, gt_eff)
        rows.append(["redbrick_efflorescence", f"B{i:02d}", round(iou_b, 4), round(p_b, 4), round(r_b, 4), round(f1_b, 4), "", "", round(t4, 2)])

    csv_path = os.path.join(OUT_DIR, "exp1_cv_benchmark_results.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["task", "sample_id", "iou", "precision", "recall", "f1", "gt_width_mm", "pred_width_mm", "latency_ms"])
        w.writerows(rows)

    summary = {"total_images": 60, "total_eval_tasks": len(rows), "resolution": f"{W}x{H}", "scale_mm_per_px": MM_PER_PIXEL, "tasks": {}}
    for tname in ["granite_salt", "granite_lichen", "stone_crack", "redbrick_efflorescence"]:
        sub = [r for r in rows if r[0] == tname]
        summary["tasks"][tname] = {
            "count": len(sub),
            "mean_iou": round(float(np.mean([r[2] for r in sub])), 4),
            "mean_precision": round(float(np.mean([r[3] for r in sub])), 4),
            "mean_recall": round(float(np.mean([r[4] for r in sub])), 4),
            "mean_f1": round(float(np.mean([r[5] for r in sub])), 4),
            "mean_latency_ms": round(float(np.mean([r[8] for r in sub])), 2),
        }
        if tname == "stone_crack":
            errs = [abs(r[7] - r[6]) for r in sub]
            summary["tasks"][tname]["width_mae_mm"] = round(float(np.mean(errs)), 4)
            summary["tasks"][tname]["width_max_err_mm"] = round(float(np.max(errs)), 4)

    summary["macro_mean_iou"] = round(float(np.mean([v["mean_iou"] for v in summary["tasks"].values()])), 4)
    summary["macro_mean_f1"] = round(float(np.mean([v["mean_f1"] for v in summary["tasks"].values()])), 4)
    summary["overall_mean_latency_ms"] = round(float(np.mean([v["mean_latency_ms"] for v in summary["tasks"].values()])), 2)

    json_path = os.path.join(OUT_DIR, "exp1_summary.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print("EXP1 SUMMARY:\n", json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run_benchmark()
