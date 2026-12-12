#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic self-tests for compare_offers.py.

Run from the skill root:

    python scripts/run_evals.py

Exits 0 when all tests pass, 1 otherwise. Standard library only.
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "compare_offers.py"
spec = importlib.util.spec_from_file_location("compare_offers", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

PASS = 0
FAIL = 0
errors = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        errors.append("%s  %s" % (name, detail))


# 1. 中文数量词解析
q, u = mod.parse_spec("十只装")
check("parse_spec 十只装", q == 10.0 and u == "只", "got %r %r" % (q, u))
q, u = mod.parse_spec("二十四瓶装")
check("parse_spec 二十四瓶装", q == 24.0 and u == "瓶", "got %r %r" % (q, u))
q, u = mod.parse_spec("500ml*24")
check("parse_spec 500ml*24", q == 12000.0 and u == "ml", "got %r %r" % (q, u))

# 2. 受监管品类拦截：豁免词与命中词
check("restricted 保险丝豁免", mod.restricted_category_hits("保险丝 家用") == [])
hits = mod.restricted_category_hits("处方药 比价")
check("restricted 处方药命中", "处方药" in hits, "got %r" % hits)

# 3. riskFlags 字符串被当作单个条目，而非逐字符
check("flag_list 字符串", mod.flag_list("预售") == ["预售"], "got %r" % mod.flag_list("预售"))

# 4. 评测来源清洗：丢弃非 http(s) 链接并截断长文
src = mod.normalize_review_source({
    "site": "X", "title": "t", "url": "javascript:alert(1)",
    "keyConclusion": "x" * 600,
})
check("reviewSource 丢弃 js 链接", src["url"] == "", "url=%r" % src["url"])
check("reviewSource 截断", len(src["keyConclusion"]) <= 500, "len=%d" % len(src["keyConclusion"]))

# 5. LCC 贴现率非法值被 clamp，避免除零
raw = {"platform": "京东", "price": 100, "spec": "1个", "ship": 0}
row = mod.prepare_offer(raw, mod.parse_date("2026-12-11"),
                        {"enabled": True, "years": 3, "discountRate": -1}, "daily")
check("LCC rate clamp 不崩溃", row is not None and row["lcc"] is not None,
      "lcc=%r" % (row and row.get("lcc")))
check("LCC rate 标记", row is not None and any(f["code"] == "LCC_RATE_INVALID" for f in row["flags"]),
      "flags=%r" % (row and row.get("flags")))

# 6. 低评测证据强制降级为"暂定"
def mk(rid, conf, level, price):
    return {
        "id": rid, "platform": "京东", "rank": 1, "evidenceConfidence": conf,
        "unitPrice": price, "effectivePrice": price, "weightedScore": 90,
        "scores": {"price": 90, "quality": 80, "reputation": 70, "aftersales": 60,
                   "speed": 60, "risk": 60, "sustainability": 50},
        "topsis": 0.9, "reviewEvidence": {"level": level},
    }

elig = [mk("a", 80, "低", 10.0)]
weights = dict(zip(mod.DIMENSIONS, [0.30, 0.25, 0.15, 0.12, 0.08, 0.06, 0.04]))
summary = mod.build_summary(elig, elig, weights, {"stable": True})
check("build_summary 低证据→暂定",
      summary["tentative"] is True and summary["lowReviewEvidence"] is True,
      "summary=%r" % summary)

# 7. 端到端：HTML 输出 + 受监管品类拒绝
def run(args, data):
    fd, path = tempfile.mkstemp(suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        return subprocess.run([sys.executable, str(SCRIPT), "--data", path] + args,
                              capture_output=True, text=True, encoding="utf-8")
    finally:
        os.unlink(path)

data = json.dumps({
    "item": "保温杯", "category": "daily", "asOf": "2026-12-11",
    "offers": [
        {"id": "a", "platform": "京东", "title": "保温杯 500ml", "spec": "500ml",
         "price": 59, "ship": 0, "observedAt": "2026-12-11", "rating": 4.8, "reviews": 2000},
        {"id": "b", "platform": "淘宝", "title": "保温杯 500ml", "spec": "500ml",
         "price": 49, "ship": 0, "observedAt": "2026-12-11", "rating": 4.6, "reviews": 1000},
    ],
})
p = run(["--format", "html"], data)
check("端到端 HTML 输出", p.returncode == 0 and "采购比价报告" in p.stdout,
      "rc=%d stderr=%s" % (p.returncode, p.stderr[:120]))

data2 = json.dumps({
    "item": "某处方药", "category": "",
    "offers": [{"platform": "京东", "title": "处方药", "price": 10, "spec": "1盒"}],
})
p2 = run(["--format", "json"], data2)
check("受监管品类拒绝", p2.returncode == 2 and "受监管品类" in p2.stderr,
      "rc=%d stderr=%s" % (p2.returncode, p2.stderr[:120]))

# 8. 唯品会平台识别与权重
check("platform_key 唯品会", mod.platform_key("唯品会自营") == "唯品会")
w, _ = mod.resolve_platform_weights({"唯品会": 0.20})
check("resolve_platform_weights 唯品会", "唯品会" in w and w["唯品会"] > 0, "weights=%r" % w)

# 8.1 得物平台识别与权重
check("platform_key 得物", mod.platform_key("得物 鉴定") == "得物")
check("platform_key Dewu", mod.platform_key("Dewu") == "得物")
w2, _ = mod.resolve_platform_weights({"得物": 0.10})
check("resolve_platform_weights 得物", "得物" in w2 and w2["得物"] > 0, "weights=%r" % w2)

# 9. 历史价锚点：解析为整单到手价 + 单位价，并压低价格分、输出价格水位
raw_hist = {"platform": "京东", "price": 129, "ship": 0, "coupon": 10,
            "couponCondition": "无门槛", "spec": "500ml", "needQty": 1,
            "historicalPrice": 99, "observedAt": "2026-12-11"}
row_hist = mod.prepare_offer(raw_hist, mod.parse_date("2026-12-11"), {}, "daily")
check("prepare_offer historicalPrice 整单",
      row_hist["historicalPrice"] == 99.0 and abs(row_hist["historicalUnitPrice"] - 0.198) < 1e-6,
      "hist=%r unit=%r" % (row_hist["historicalPrice"], row_hist["historicalUnitPrice"]))


def mkscore(rid, unit_price, hist_unit):
    return {"id": rid, "platform": "京东", "blocked": False, "rank": 1,
            "unitPrice": unit_price, "effectivePrice": unit_price, "unitLcc": None,
            "historicalPrice": 99.0, "historicalUnitPrice": hist_unit,
            "raw": {}, "scores": {}, "flags": []}

score_rows = [mkscore("a", 0.238, 0.198), mkscore("b", 0.218, 0.198)]
mod.score_rows(score_rows, weights, "daily")
by_id = {r["id"]: r for r in score_rows}
check("历史价锚点压价分", by_id["b"]["scores"]["price"] < 100,
      "price=%r" % by_id["b"]["scores"]["price"])
check("价格水位标签",
      by_id["b"]["priceLevel"] and by_id["b"]["priceLevel"]["label"] == "高于历史低位",
      "level=%r" % by_id["b"]["priceLevel"])

# 10. SKU/model 精确同款判定
def mkflag(rid, sku, title):
    return {"id": rid, "sku": sku, "model": "", "unit": "个", "spec": "1个",
            "effectivePrice": 100, "title": title, "blocked": False, "flags": []}

mm_rows = [mkflag("a", "sku-A", "商品A"), mkflag("b", "sku-B", "商品A")]
mod.mark_group_checks(mm_rows)
check("SKU 不一致标 POSSIBLE_MISMATCH",
      all(any(f["code"] == "POSSIBLE_MISMATCH" for f in r["flags"]) for r in mm_rows),
      "flags=%r" % [r["flags"] for r in mm_rows])
ok_rows = [mkflag("a", "sku-A", "商品A"), mkflag("b", "sku-A", "商品A")]
mod.mark_group_checks(ok_rows)
check("SKU 一致不误报",
      all(not any(f["code"] == "POSSIBLE_MISMATCH" for f in r["flags"]) for r in ok_rows),
      "flags=%r" % [r["flags"] for r in ok_rows])

print("")
print("PASS %d  FAIL %d" % (PASS, FAIL))
for line in errors:
    print("  FAIL:", line)
sys.exit(1 if FAIL else 0)
