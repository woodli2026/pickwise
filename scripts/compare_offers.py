#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic multi-criteria price comparison.

Standard library only. Input is a JSON object with an offers array. Output is
JSON or Markdown. The script never fetches prices and never invents evidence.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import math
import re
import statistics
import sys
from pathlib import Path

DIMENSIONS = ["price", "quality", "reputation", "aftersales", "speed", "risk", "sustainability"]

DIM_LABELS = {
    "price": "价格",
    "quality": "品质",
    "reputation": "口碑销量",
    "aftersales": "售后",
    "speed": "时效",
    "risk": "风险",
    "sustainability": "可持续",
}

PROFILES = {
    "balanced":     [0.30, 0.25, 0.15, 0.12, 0.08, 0.06, 0.04],
    "price_first":  [0.45, 0.20, 0.10, 0.10, 0.08, 0.05, 0.02],
    "quality_first":[0.20, 0.35, 0.15, 0.15, 0.07, 0.06, 0.02],
    "digital":      [0.24, 0.29, 0.13, 0.14, 0.08, 0.10, 0.02],
    "appliance":    [0.24, 0.27, 0.12, 0.16, 0.09, 0.08, 0.04],
    "daily":        [0.38, 0.20, 0.12, 0.08, 0.10, 0.08, 0.04],
    "food":         [0.33, 0.25, 0.13, 0.07, 0.10, 0.10, 0.02],
    "apparel":      [0.30, 0.24, 0.18, 0.16, 0.07, 0.03, 0.02],
    "office":       [0.28, 0.25, 0.12, 0.15, 0.10, 0.07, 0.03],
}

DEFAULT_PLATFORM_WEIGHTS = {"京东": 0.30, "淘宝": 0.30, "拼多多": 0.20, "抖音": 0.20, "唯品会": 0.0, "得物": 0.0}

RESTRICTED_CATEGORY_TOKENS = [
    "处方药", "非处方药", "药品", "医用", "医疗器械", "血糖仪", "血压计", "胰岛素", "疫苗",
    "贷款", "放贷", "借贷", "理财", "保险", "基金", "股票", "证券", "期货", "投资产品",
]
RESTRICTED_CATEGORY_EXEMPTIONS = ["保险丝", "保险箱", "保险柜", "保险杠"]


def restricted_category_hits(text):
    """Return restricted-category tokens found in text, ignoring exempt terms.

    The exempt list keeps everyday goods such as 保险丝 (fuse) or 保险箱 (safe)
    from being misclassified by the substring token 保险.
    """
    normalized = str(text or "")
    for exempt in RESTRICTED_CATEGORY_EXEMPTIONS:
        normalized = normalized.replace(exempt, "")
    return [token for token in RESTRICTED_CATEGORY_TOKENS if token in normalized]

CERT_REQUIREMENTS = {
    "digital": ["CCC"],
    "appliance": ["CCC", "能效标识"],
    "food": ["SC"],
    "baby": ["CCC"],
    "母婴": ["CCC"],
    "office": [],
}

EVIDENCE_FIELDS = {
    "quality": ["returnRate", "certifications", "authenticity", "sellerType"],
    "reputation": ["rating", "reviews", "sales30d", "shopRating", "shopReviews", "complaints90d"],
    "aftersales": ["warrantyMonths", "returnDays", "shipDays", "priceProtectionDays"],
    "speed": ["shipDays"],
    "risk": ["riskFlags", "authenticity", "couponCondition"],
    "sustainability": ["sustainability"],
}

CN_DIGITS = str.maketrans({
    "零": "0", "一": "1", "二": "2", "两": "2", "三": "3", "四": "4",
    "五": "5", "六": "6", "七": "7", "八": "8", "九": "9", "．": ".",
})

UNIT_ALIAS = {
    "毫升": "ml", "ML": "ml", "ml": "ml",
    "升": "ml", "L": "ml", "l": "ml",
    "克": "g", "G": "g", "g": "g",
    "千克": "g", "公斤": "g", "KG": "g", "kg": "g",
    "斤": "g",
}

COUNT_UNITS = {
    "包", "抽", "张", "提", "片", "枚", "卷", "条", "双", "只",
    "个", "支", "盒", "袋", "瓶", "罐", "听", "筒", "箱", "组", "套", "件",
}

VOLUME_UNITS = {"ml", "g"}

SOURCE_GRADE_WEIGHT = {"A": 1.0, "B": 0.85, "C": 0.70, "D": 0.45, "E": 0.10}

SOURCE_TYPE_BONUS = {
    "专业评测": 0.20,
    "消协比较试验": 0.25,
    "众测": 0.10,
    "长期使用": 0.15,
    "横评": 0.10,
    "好价情报": 0.05,
    "新闻稿": -0.20,
    "软文": -0.40,
}


def num(value, default=None):
    if value is None:
        return default
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        v = float(value)
        return v if math.isfinite(v) else default
    s = str(value).strip().translate(CN_DIGITS).replace(",", "").replace("，", "")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return default
    try:
        v = float(m.group(0))
    except ValueError:
        return default
    return v if math.isfinite(v) else default


def as_int(value, default=1):
    v = num(value, None)
    if v is None:
        return default
    n = int(v)
    return n if n >= 1 else default


def flag_list(value):
    """Normalise riskFlags to a list, so a bare string is one item, not chars."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [item for item in value]
    return [value]


DEFAULT_SHORTLIST_SIZE = 10
REPUTATION_METHODS = ("wilson", "bayes")


def wilson_lower(p, n, z=1.96):
    """Wilson score interval lower bound for a proportion p with n samples.

    This is the industry-standard way to combine a rating score with its review
    count: a 5.0 rating backed by 3 reviews is penalised, while a 4.8 rating
    backed by 20,000 reviews stays high. Returns a value in [0, 1].
    """
    if n <= 0:
        return 0.0
    p = max(0.0, min(1.0, float(p)))
    z2 = z * z
    denominator = 1.0 + z2 / n
    centre = p + z2 / (2.0 * n)
    margin = z * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n))
    return max(0.0, min(1.0, (centre - margin) / denominator))


def bayesian_average(p, n, prior=0.8, m=50.0):
    """IMDb-style Bayesian average of a rating proportion p with n samples.

    Shrinks toward a pool prior when n is small. Returns a value in [0, 1].
    """
    p = max(0.0, min(1.0, float(p)))
    n = max(0.0, float(n))
    return (n / (n + m)) * p + (m / (n + m)) * prior


def reputation_point(p, n, method, prior=0.8):
    """Single reputation point in [0, 1] from a rating proportion and count."""
    if method == "bayes":
        return bayesian_average(p, n, prior=prior)
    return wilson_lower(p, n)


def effective_sales(raw):
    """Return (sales_value, scope) using the most specific available field."""
    for key, scope in (("sales30d", "30d"), ("salesTotal", "total"), ("salesMonthly", "monthly")):
        value = num(raw.get(key), None)
        if value is not None and value >= 0:
            return value, scope
    return None, None


def compute_sales_context(rows):
    """Per-platform p90 sales denominator so cross-platform volumes compare fairly.

    Sales counts across JD/Tmall/PDD/Douyin have different scales, so a raw
    10,000 vs 30,000 comparison is meaningless. Each offer is normalised against
    its own platform's p90, making the top sellers on each platform comparable.
    """
    by_platform = {}
    for row in rows:
        sales, _scope = effective_sales(row["raw"])
        if sales is not None and sales > 0:
            by_platform.setdefault(row["platform"], []).append(sales)
    context = {}
    for platform, values in by_platform.items():
        if len(values) < 2:
            context[platform] = None
            continue
        ordered = sorted(values)
        idx = max(0, int(math.ceil(len(ordered) * 0.90)) - 1)
        context[platform] = ordered[idx]
    return context


def compute_reputation_prior(rows):
    """Pool mean rating in [0, 1], used as the Bayesian prior; 0.8 if unknown."""
    ratings = [num(row["raw"].get("rating"), None) for row in rows]
    ratings = [r / 5.0 for r in ratings if r is not None and 0 <= r <= 5]
    if not ratings:
        return 0.8
    prior = sum(ratings) / len(ratings)
    return prior if prior > 0 else 0.8


def parse_date(value):
    if isinstance(value, dt.date):
        return value
    if not value:
        return None
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def normalize_unit(unit):
    if not unit:
        return None
    u = str(unit).strip()
    if u in UNIT_ALIAS:
        return UNIT_ALIAS[u]
    low = u.lower()
    if low in UNIT_ALIAS:
        return UNIT_ALIAS[low]
    if u in COUNT_UNITS:
        return u
    if low in COUNT_UNITS:
        return low
    return low or None


CN_NUM_CHARS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
                "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
CN_UNIT_CHARS = {"十": 10, "百": 100, "千": 1000}


def cn_numeral_to_arabic(text):
    """Convert runs of Chinese numerals (十/百/千) to Arabic digits.

    Handles common quantity words such as 十(10)、二十(20)、十二(12)、
    一百二十三(123). Unrecognised characters are left untouched.
    """
    def convert(run):
        section = 0
        number = 0
        for ch in run:
            if ch in CN_NUM_CHARS:
                number = CN_NUM_CHARS[ch]
            elif ch in CN_UNIT_CHARS:
                unit = CN_UNIT_CHARS[ch]
                section += (number if number else 1) * unit
                number = 0
        return str(section + number)

    out = []
    run = []
    for ch in text:
        if ch in CN_NUM_CHARS or ch in CN_UNIT_CHARS:
            run.append(ch)
        else:
            if run:
                out.append(convert(run))
                run = []
            out.append(ch)
    if run:
        out.append(convert(run))
    return "".join(out)


def parse_spec(spec, explicit_qty=None, explicit_unit=None):
    if explicit_qty is not None and explicit_unit:
        q = num(explicit_qty, None)
        u = normalize_unit(explicit_unit)
        if q and q > 0 and u:
            return q, u
    s = cn_numeral_to_arabic(str(spec or "").strip()).translate(CN_DIGITS).replace(" ", "")
    if not s:
        return None, None

    # 存储容量（GB/MB/TB/KB）是数码产品的规格标识，不是质量单位。
    # 若不提前拦截，正则会把 "256GB" 中的 G 当成克（g），得出错误的单位价。
    # 此类规格归一为计数单位「台」；needQty 仍参与单位价分母。
    _has_storage = re.search(r"\d\s*(?:TB|GB|MB|KB)(?![A-Za-z])", s, re.I)
    _has_weight_or_volume = re.search(r"(?:ml|毫升|升|克|kg|千克|公斤|斤)", s, re.I)
    if _has_storage and not _has_weight_or_volume:
        return 1.0, "台"

    patterns = [
        (r"(\d+(?:\.\d+)?)\s*(?:ml|毫升|l|升|g|克|kg|千克|公斤)\s*[x×*]\s*(\d+)", "val_count"),
        (r"(\d+)\s*(?:瓶|包|盒|袋|罐|箱|提|件|筒|支)\s*装\s*(\d+(?:\.\d+)?)\s*(ml|毫升|l|升|g|克|kg|千克|公斤)", "count_val"),
        (r"(\d+(?:\.\d+)?)\s*斤\s*[x×*]\s*(\d+)", "jin_count"),
        (r"(\d+(?:\.\d+)?)\s*(ml|毫升|l|升|g|克|kg|千克|公斤)", "single"),
        (r"(\d+(?:\.\d+)?)\s*斤", "jin"),
        (r"(\d+)\s*(包|抽|张|提|片|枚|卷|条|双|只|个|支|盒|袋|瓶|罐|听|筒|箱|组|套|件)", "count"),
    ]
    for pattern, kind in patterns:
        m = re.search(pattern, s, re.I)
        if not m:
            continue
        try:
            if kind == "val_count":
                raw_unit = re.sub(r"[\d.x×*]", "", m.group(0)).lower()
                found = re.search(r"(ml|毫升|l|升|g|克|kg|千克|公斤)", raw_unit, re.I)
                u = normalize_unit(found.group(1) if found else None)
                factor = 1000 if u == "ml" and found and found.group(1).lower() in ("l", "升") else 1
                if u == "g" and found and found.group(1).lower() in ("kg", "千克", "公斤"):
                    factor = 1000
                return float(m.group(1)) * as_int(m.group(2)) * factor, u
            if kind == "count_val":
                u = normalize_unit(m.group(3))
                factor = 1000 if u == "ml" and m.group(3).lower() in ("l", "升") else 1
                if u == "g" and m.group(3).lower() in ("kg", "千克", "公斤"):
                    factor = 1000
                return as_int(m.group(1)) * float(m.group(2)) * factor, u
            if kind == "jin_count":
                return float(m.group(1)) * 500 * as_int(m.group(2)), "g"
            if kind == "jin":
                return float(m.group(1)) * 500, "g"
            if kind == "single":
                u = normalize_unit(m.group(2))
                factor = 1000 if u == "ml" and m.group(2).lower() in ("l", "升") else 1
                if u == "g" and m.group(2).lower() in ("kg", "千克", "公斤"):
                    factor = 1000
                return float(m.group(1)) * factor, u
            if kind == "count":
                return float(m.group(1)), normalize_unit(m.group(2))
        except (ValueError, AttributeError):
            continue
    return None, None


def resolve_weights(profile, custom):
    base = PROFILES.get(profile or "balanced")
    if not base:
        base = PROFILES["balanced"]
    weights = dict(zip(DIMENSIONS, base))
    notes = []
    if isinstance(custom, dict) and custom:
        unknown = [k for k in custom if k not in DIMENSIONS]
        if unknown:
            notes.append("忽略未知权重字段：" + ", ".join(unknown))
        for key in DIMENSIONS:
            if key in custom:
                value = num(custom[key], None)
                if value is not None and value >= 0:
                    weights[key] = value
    total = sum(weights.values())
    if total <= 0:
        weights = dict(zip(DIMENSIONS, PROFILES["balanced"]))
        total = 1.0
        notes.append("权重总和非法，已回退默认权重")
    for key in weights:
        weights[key] = round(weights[key] / total, 6)
    if weights["price"] < 0.20:
        notes.append("价格权重低于20%，已偏离价格敏感场景")
    return weights, notes


def platform_key(name):
    text = str(name or "")
    if "京东" in text:
        return "京东"
    if "天猫" in text or "淘宝" in text:
        return "淘宝"
    if "拼多多" in text or text == "PDD":
        return "拼多多"
    if "抖音" in text:
        return "抖音"
    if "唯品会" in text:
        return "唯品会"
    if "得物" in text or "dewu" in text.lower() or "poizon" in text.lower():
        return "得物"
    return text.strip() or "其他"


def resolve_platform_weights(custom):
    weights = dict(DEFAULT_PLATFORM_WEIGHTS)
    notes = []
    if isinstance(custom, dict) and custom:
        for key, value in custom.items():
            name = platform_key(key)
            parsed = num(value, None)
            if name in weights and parsed is not None and parsed >= 0:
                weights[name] = parsed
            elif name not in weights:
                notes.append("忽略非默认平台占比字段：" + str(key))
    total = sum(weights.values())
    if total <= 0:
        weights = dict(DEFAULT_PLATFORM_WEIGHTS)
        total = 1.0
        notes.append("平台占比总和非法，已回退默认值")
    for key in weights:
        weights[key] = round(weights[key] / total, 6)
    return weights, notes


def build_search_quota(weights, sample_size):
    """按选购平台占比把目标候选数分配到各平台（最大余数法）。"""
    total = max(int(sample_size or 10), 1)
    exact = {name: value * total for name, value in weights.items()}
    quota = {name: int(value) for name, value in exact.items()}
    left = total - sum(quota.values())
    for name, _value in sorted(exact.items(), key=lambda x: (x[1] - int(x[1])), reverse=True)[:max(left, 0)]:
        quota[name] += 1
    return {"sampleSize": total, "quota": quota}


def build_data_platforms(payload, rows):
    configured = payload.get("dataPlatforms")
    sources = []
    if isinstance(configured, list):
        for item in configured:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                if name:
                    sources.append({
                        "name": name,
                        "type": str(item.get("type") or "声明来源"),
                        "offerCount": int(max(0, num(item.get("offerCount"), 0) or 0)),
                        "sourceCount": int(max(0, num(item.get("sourceCount"), 0) or 0)),
                    })
    if not sources:
        price_counts = {}
        review_counts = {}
        for row in rows:
            key = row["platform"]
            price_counts[key] = price_counts.get(key, 0) + 1
            for source in row.get("reviewSources") or []:
                site = source.get("site") or "未注明评测来源"
                review_counts[site] = review_counts.get(site, 0) + 1
        sources = [
            {"name": k, "type": "价格平台", "offerCount": v, "sourceCount": 0}
            for k, v in sorted(price_counts.items(), key=lambda x: (-x[1], x[0]))
        ]
        sources += [
            {"name": k, "type": "评测来源", "offerCount": 0, "sourceCount": v}
            for k, v in sorted(review_counts.items(), key=lambda x: (-x[1], x[0]))
        ]
    return sources


def has_value(value):
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return True


def evidence_confidence(offer):
    coverage = {"price": 1.0}
    for dim, fields in EVIDENCE_FIELDS.items():
        present = sum(1 for f in fields if has_value(offer.get(f)))
        coverage[dim] = present / len(fields) if fields else 1.0
    return coverage


def score_quality(offer, category):
    certs = [str(x).lower() for x in (offer.get("certifications") or [])]
    required = CERT_REQUIREMENTS.get(category, [])
    if required:
        hits = sum(1 for r in required if any(r.lower() in c for c in certs))
        cert_score = 40 if hits >= len(required) else (20 if hits else 0)
    else:
        cert_score = 24 if certs else 12
    seller_map = {"官方直营": 30, "官方旗舰店": 30, "自营": 29, "授权店": 25, "第三方": 12}
    auth = str(offer.get("authenticity") or "")
    seller_type = str(offer.get("sellerType") or "")
    channel = seller_map.get(auth, seller_map.get(seller_type, 0))
    rr = num(offer.get("returnRate"), None)
    return_score = max(0.0, min(1.0, 1 - (rr / 0.15 if rr is not None else 0.5))) * 30
    penalty = 10 * sum(1 for f in flag_list(offer.get("riskFlags"))
                       if str(f) in ("临期", "拆机", "二手", "非同款"))
    return max(0.0, min(100.0, cert_score + channel + return_score - penalty))


def score_shop(offer, method):
    shop_rating = num(offer.get("shopRating"), None)
    shop_reviews = num(offer.get("shopReviews"), 0) or 0
    if shop_rating is not None and shop_reviews > 0:
        return reputation_point(shop_rating / 5.0, shop_reviews, method) * 100
    if shop_rating is not None:
        return min(100.0, shop_rating / 5.0 * 100)
    channel = str(offer.get("authenticity") or offer.get("sellerType") or "")
    if channel in ("官方直营", "官方旗舰店", "自营"):
        return 70.0
    if "授权" in channel:
        return 55.0
    if channel == "第三方":
        return 40.0
    return 35.0


def reputation_components(offer, sales_context=None, method="wilson", prior=0.8):
    rating = num(offer.get("rating"), None)
    reviews = num(offer.get("reviews"), 0) or 0
    if rating is not None and reviews > 0:
        wom = reputation_point(rating / 5.0, reviews, method, prior) * 40
    elif rating is not None:
        wom = min(40.0, rating / 5.0 * 40 * 0.6)
    else:
        wom = 20.0
    sales, scope = effective_sales(offer)
    if sales is not None and sales > 0:
        denominator = (sales_context or {}).get(str(offer.get("platform") or ""))
        if denominator and denominator > 0:
            sales_score = min(100.0, max(0.0, math.log10(sales + 1) / math.log10(denominator + 1) * 100))
        else:
            sales_score = 50.0
    else:
        sales_score = 50.0
    shop_score = score_shop(offer, method)
    complaints = num(offer.get("complaints90d"), None)
    complaint_score = max(0.0, 1 - (complaints or 0) / 20) * 10 if complaints is not None else 5.0
    return {
        "wordOfMouth": round(wom, 2),
        "sales": round(sales_score, 2),
        "salesScope": scope,
        "shop": round(shop_score, 2),
        "complaints": round(complaint_score, 2),
    }


def score_reputation(offer, sales_context=None, method="wilson", prior=0.8):
    c = reputation_components(offer, sales_context, method, prior)
    return max(0.0, min(100.0, c["wordOfMouth"] + c["sales"] * 0.30 + c["shop"] * 0.20 + c["complaints"]))


def score_aftersales(offer):
    rdays = num(offer.get("returnDays"), None)
    warranty = num(offer.get("warrantyMonths"), None)
    pdays = num(offer.get("priceProtectionDays"), None)
    r = min(1.0, (rdays or 7) / 15) * 25 if rdays is not None else 12.5
    w = min(1.0, (warranty or 12) / 24) * 35 if warranty is not None else 17.5
    p = min(1.0, (pdays or 0) / 30) * 20 if pdays is not None else 10
    seller_map = {"官方直营": 20, "官方旗舰店": 20, "自营": 20, "授权店": 16, "第三方": 8}
    auth = str(offer.get("authenticity") or "")
    seller_type = str(offer.get("sellerType") or "")
    service = seller_map.get(auth, seller_map.get(seller_type, 8))
    return max(0.0, min(100.0, r + w + p + service))


def score_speed(offer):
    days = num(offer.get("shipDays"), None)
    if days is None:
        return 60.0
    return max(0.0, min(100.0, (1 - days / 10) * 100))


def score_risk(offer, flags):
    codes = {f.get("code") for f in flags}
    value = 100.0
    deductions = {
        "PREORDER_DEPOSIT": 20, "NEAR_EXPIRY": 20, "USED_OR_OPENED": 20,
        "UNAUTHORIZED": 15, "COUPON_THRESHOLD": 10, "STALE_QUOTE": 25,
        "ABNORMAL_LOW": 25, "POSSIBLE_MISMATCH": 15, "COUPON_ABNORMAL": 25,
    }
    for code, cost in deductions.items():
        if code in codes:
            value -= cost
    for flag in flag_list(offer.get("riskFlags")):
        value -= 8
    return max(0.0, min(100.0, value))


def score_sustainability(offer):
    data = offer.get("sustainability") or {}
    if not isinstance(data, dict):
        return 50.0
    value = 50.0
    grade = num(data.get("energyGrade"), 0) or 0
    if 1 <= grade <= 2:
        value += 20
    elif grade == 3:
        value += 10
    value += 10 if data.get("recyclable") else 0
    value += 10 if data.get("takeBack") else 0
    value += 10 if data.get("ecoCertified") else 0
    return max(0.0, min(100.0, value))


def build_search_name(data):
    explicit = str(data.get("searchName") or "").strip()
    if explicit:
        return explicit
    title = str(data.get("title") or "").strip()
    spec = str(data.get("spec") or "").strip()
    seller = str(data.get("seller") or "").strip()
    parts = []
    if title:
        parts.append(title)
    if spec and spec not in title:
        parts.append(spec)
    if seller and seller not in " ".join(parts):
        parts.append(seller)
    return " ".join(parts) or str(data.get("id") or "商品")


def build_product_name(data):
    platform = str(data.get("platform") or "").strip()
    search = build_search_name(data)
    return "%s · %s" % (platform, search) if platform else search


def product_ref(row):
    url = str(row.get("detailUrl") or row.get("url") or "").strip()
    name = build_search_name(row)
    if url.startswith("http://") or url.startswith("https://"):
        return "[原链接](%s)" % url.replace("(", "%28").replace(")", "%29"), name
    return name, name


def as_list(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    text = str(value).strip()
    if not text:
        return []
    return [part.strip() for part in re.split(r"[\n;；]+", text) if part.strip()]


def sanitize_text(value, limit=500):
    """Strip control chars and truncate untrusted text before it reaches output."""
    text = str(value if value is not None else "")
    text = "".join(ch for ch in text if ch >= " " or ch in "\n\t")
    return text.strip()[:limit]


def normalize_review_source(raw):
    if not isinstance(raw, dict):
        return None
    url = str(raw.get("url") or "").strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        url = ""
    published = parse_date(raw.get("publishedAt"))
    grade = str(raw.get("grade") or "D").strip().upper()
    if grade not in SOURCE_GRADE_WEIGHT:
        grade = "D"
    return {
        "site": sanitize_text(raw.get("site"), 80) or "未注明来源",
        "title": sanitize_text(raw.get("title"), 200) or "未注明标题",
        "url": url,
        "publishedAt": str(published) if published else None,
        "author": sanitize_text(raw.get("author"), 80),
        "sourceType": sanitize_text(raw.get("sourceType"), 40) or "长期使用",
        "grade": grade,
        "upvotes": int(max(0, num(raw.get("upvotes"), 0) or 0)),
        "comments": int(max(0, num(raw.get("comments"), 0) or 0)),
        "keyConclusion": sanitize_text(raw.get("keyConclusion"), 500),
        "pros": [sanitize_text(x, 200) for x in as_list(raw.get("pros"))],
        "cons": [sanitize_text(x, 200) for x in as_list(raw.get("cons"))],
        "recommendedFor": [sanitize_text(x, 200) for x in as_list(raw.get("recommendedFor"))],
        "notRecommendedFor": [sanitize_text(x, 200) for x in as_list(raw.get("notRecommendedFor"))],
    }


def review_evidence(sources, as_of):
    if not sources:
        return {
            "score": 0,
            "level": "无",
            "sourceCount": 0,
            "independentSites": 0,
            "gradeSummary": {},
            "sharedCons": [],
            "note": "未提供评测资料，定性维度不得当作已验证结论",
        }
    total = 0.0
    grades = {}
    cons_counter = {}
    for source in sources:
        grade = source["grade"]
        grades[grade] = grades.get(grade, 0) + 1
        value = SOURCE_GRADE_WEIGHT[grade]
        value += SOURCE_TYPE_BONUS.get(source["sourceType"], 0)
        value += min(1.0, math.log10(source["upvotes"] + 1) / 3.0) * 0.15
        if source["publishedAt"] and as_of:
            published = parse_date(source["publishedAt"])
            if published and 0 <= (as_of - published).days <= 365:
                value += 0.10
        total += max(0.05, min(1.3, value))
    sites = {s["site"] for s in sources if s["site"]}
    for source in sources:
        for con in source["cons"]:
            key = con[:12]
            cons_counter.setdefault(key, {"text": con, "sites": set()})
            cons_counter[key]["sites"].add(source["site"])
    shared = [v["text"] for v in cons_counter.values() if len(v["sites"]) >= 2]
    score = min(100.0, total / len(sources) * 70 + min(len(sites), 4) * 7.5)
    level = "高" if score >= 75 and len(sites) >= 2 else ("中" if score >= 50 else "低")
    return {
        "score": round(score, 1),
        "level": level,
        "sourceCount": len(sources),
        "independentSites": len(sites),
        "gradeSummary": grades,
        "sharedCons": shared,
        "note": "高赞不等于高质量；共性缺点取多来源复现项",
    }


def prepare_offer(raw, as_of, lcc_cfg, category):
    flags = []

    def flag(code, message, severity="warning"):
        flags.append({"code": code, "message": message, "severity": severity})

    price = num(raw.get("price"), None)
    if price is None or price < 0:
        flag("INVALID_PRICE", "标价缺失或非法，已排除", "block")
        return None
    ship = max(0.0, num(raw.get("ship"), 0) or 0)
    need = as_int(raw.get("needQty", 1), 1)
    gross = price * need + ship

    condition = str(raw.get("couponCondition") or "")
    certain = (not condition) or any(k in condition for k in ("无门槛", "可确权", "无", "直接"))
    coupon = max(0.0, num(raw.get("coupon"), 0) or 0) if certain else 0.0
    if coupon and not certain:
        flag("COUPON_THRESHOLD", "优惠有条件，未计入主价：" + condition)
    if coupon >= gross and coupon > 0:
        flag("COUPON_ABNORMAL", "券额不低于应付款，券已剔除", "block")
        coupon = 0.0
        gross = price * need + ship
    effective = max(0.0, gross - coupon)

    qty, unit = parse_spec(raw.get("spec"), raw.get("qty"), raw.get("unit"))
    if not qty or not unit:
        flag("MISSING_SPEC", "规格缺失或无法解析，未进入主排名", "block")

    observed = parse_date(raw.get("observedAt") or as_of)
    age_days = None
    if observed and as_of:
        age_days = (as_of - observed).days
        if age_days > 3:
            flag("STALE_QUOTE", "报价距决策日 %d 天，已超过3天" % age_days, "block")
        elif age_days < 0:
            flag("FUTURE_QUOTE", "报价日期晚于决策日，请核对")

    lcc_value = None
    if isinstance(lcc_cfg, dict) and lcc_cfg.get("enabled"):
        years = max(1, as_int(lcc_cfg.get("years"), 3))
        rate = num(lcc_cfg.get("discountRate"), 0) or 0
        if rate <= -1.0 or rate > 2.0:
            flag("LCC_RATE_INVALID", "贴现率需在 (-1, 2] 区间，已按 0 处理")
            rate = 0.0
        annual = sum(num(lcc_cfg.get(k), 0) or 0 for k in
                     ("energyPerYear", "maintenancePerYear", "consumablesPerYear"))
        pv = sum(annual / ((1 + rate) ** n) for n in range(1, years + 1))
        disposal = num(lcc_cfg.get("disposal"), 0) or 0
        residual = num(lcc_cfg.get("residual"), 0) or 0
        lcc_value = effective + pv + disposal - residual

    unit_price = effective / (qty * need) if qty and qty > 0 else None
    unit_lcc = lcc_value / (qty * need) if lcc_value is not None and qty and qty > 0 else None

    historical_price = num(raw.get("historicalPrice"), None)
    if historical_price is not None and historical_price <= 0:
        historical_price = None
    historical_unit = historical_price / (qty * need) if historical_price is not None and qty and qty > 0 else None

    for text_flag in flag_list(raw.get("riskFlags")):
        t = str(text_flag)
        if "定金" in t or "预售" in t:
            flag("PREORDER_DEPOSIT", "预售价不是到手价")
        if "临期" in t:
            flag("NEAR_EXPIRY", "临期商品需核验保质期")
        if "拆机" in t or "二手" in t:
            flag("USED_OR_OPENED", "拆机或二手风险")
        if "授权" in t:
            flag("UNAUTHORIZED", "授权状态不明")
        if "凑单" in t:
            flag("COUPON_THRESHOLD", "优惠需凑单，未计入主价")

    coverage = evidence_confidence(raw)
    confidence = sum(coverage[d] * (PROFILES.get(category or "balanced", PROFILES["balanced"])[i])
                     for i, d in enumerate(DIMENSIONS)) * 100
    review_sources = [s for s in (normalize_review_source(x) for x in (raw.get("reviewSources") or [])) if s]
    review = review_evidence(review_sources, as_of)

    return {
        "id": str(raw.get("id") or raw.get("platform") or "offer"),
        "platform": str(raw.get("platform") or "未知平台"),
        "seller": str(raw.get("seller") or ""),
        "title": str(raw.get("title") or ""),
        "spec": str(raw.get("spec") or ""),
        "sku": str(raw.get("sku") or "").strip(),
        "model": str(raw.get("model") or "").strip(),
        "url": str(raw.get("detailUrl") or raw.get("url") or "").strip(),
        "detailUrl": str(raw.get("detailUrl") or raw.get("url") or "").strip(),
        "detailNote": str(raw.get("detailNote") or "").strip(),
        "searchName": build_search_name(raw),
        "productName": build_product_name(raw),
        "highlights": as_list(raw.get("highlights")),
        "pros": as_list(raw.get("pros")),
        "cons": as_list(raw.get("cons")),
        "recommendedFor": as_list(raw.get("recommendedFor")),
        "notRecommendedFor": as_list(raw.get("notRecommendedFor")),
        "reviewSources": review_sources,
        "reviewEvidence": review,
        "qty": qty,
        "unit": unit,
        "price": price,
        "ship": ship,
        "coupon": coupon,
        "couponCondition": condition,
        "needQty": need,
        "gross": round(gross, 4),
        "effectivePrice": round(effective, 4),
        "unitPrice": round(unit_price, 6) if unit_price is not None else None,
        "lcc": round(lcc_value, 4) if lcc_value is not None else None,
        "unitLcc": round(unit_lcc, 6) if unit_lcc is not None else None,
        "historicalPrice": round(historical_price, 4) if historical_price is not None else None,
        "historicalUnitPrice": round(historical_unit, 6) if historical_unit is not None else None,
        "observedAt": str(observed) if observed else None,
        "ageDays": age_days,
        "sourceType": str(raw.get("sourceType") or "未注明"),
        "shipDays": num(raw.get("shipDays"), None),
        "authenticity": str(raw.get("authenticity") or ""),
        "sellerType": str(raw.get("sellerType") or ""),
        "rating": num(raw.get("rating"), None),
        "reviews": num(raw.get("reviews"), None),
        "sales30d": num(raw.get("sales30d"), None),
        "salesTotal": num(raw.get("salesTotal"), None),
        "shopRating": num(raw.get("shopRating"), None),
        "shopReviews": num(raw.get("shopReviews"), None),
        "complaints90d": num(raw.get("complaints90d"), None),
        "flags": flags,
        "blocked": any(f["severity"] == "block" for f in flags),
        "coverage": coverage,
        "evidenceConfidence": round(confidence, 1),
        "raw": raw,
    }


def _same_key(row):
    """Return a normalised identity key from sku/model, or empty string."""
    sku = str(row.get("sku") or "").strip().lower()
    model = str(row.get("model") or "").strip().lower()
    key = sku or model
    return re.sub(r"\s+", "", key) if key else ""


def mark_group_checks(rows):
    for row in rows:
        flags = row["flags"]
        codes = {f["code"] for f in flags}
        if "MISSING_SPEC" in codes or "STALE_QUOTE" in codes or "INVALID_PRICE" in codes:
            continue
        prices = [r["effectivePrice"] for r in rows
                  if not r["blocked"] and r["unit"] == row["unit"]
                  and r["spec"] == row["spec"]]
        if len(prices) >= 3:
            med = statistics.median(prices)
            if med > 0 and row["effectivePrice"] < 0.5 * med:
                flags.append({"code": "ABNORMAL_LOW",
                              "message": "低于同组中位价50%，需核验同款与活动真实性",
                              "severity": "block"})
        key = _same_key(row)
        peers = [r for r in rows if r is not row and not r["blocked"] and r["unit"] == row["unit"]]
        if key:
            peer_keys = [_same_key(r) for r in peers]
            peer_keys = [k for k in peer_keys if k]
            if peer_keys and key not in peer_keys:
                flags.append({"code": "POSSIBLE_MISMATCH",
                              "message": "型号/SKU 与其他报价不一致，可能不是同一商品",
                              "severity": "warning"})
        else:
            titles = [r["title"] for r in rows if not r["blocked"] and r["unit"] == row["unit"] and r["title"]]
            if row["title"] and len(titles) >= 2:
                tokens = set(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]{2,}", row["title"]))
                best = 0.0
                for other in titles:
                    if other == row["title"]:
                        continue
                    otokens = set(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]{2,}", other))
                    if not tokens or not otokens:
                        continue
                    similarity = len(tokens & otokens) / len(tokens | otokens)
                    best = max(best, similarity)
                if best and best < 0.20:
                    flags.append({"code": "POSSIBLE_MISMATCH",
                                  "message": "标题差异较大，可能不是同一商品",
                                  "severity": "warning"})
        row["blocked"] = any(f["severity"] == "block" for f in row["flags"])


def determine_comparable(rows):
    """Apply the unit/group comparability gate and return comparable rows."""
    eligible = [r for r in rows if not r["blocked"]]
    groups = {}
    for row in eligible:
        if row["unit"]:
            groups.setdefault(row["unit"], []).append(row)
    main_unit = None
    if groups:
        main_unit = sorted(groups, key=lambda u: (-len(groups[u]), u))[0]
    main_group = groups.get(main_unit, [])
    for row in eligible:
        if row not in main_group:
            row["flags"].append({"code": "NOT_COMPARABLE",
                                 "message": "单位与主可比组不同，未参与价格排名",
                                 "severity": "block"})
            row["blocked"] = True
    eligible = [r for r in rows if not r["blocked"]]
    return eligible, main_unit, groups


def select_shortlist(rows, size, sales_context, rep_method, rep_prior):
    """Shortlist top-N by market validation (口碑 + 销量 + 店铺), before full scoring."""
    for row in rows:
        row["shortlistScore"] = score_reputation(row["raw"], sales_context, rep_method, rep_prior)
        row["reputationBreakdown"] = reputation_components(row["raw"], sales_context, rep_method, rep_prior)
    ordered = sorted(rows, key=lambda r: -r["shortlistScore"])
    total = len(ordered)
    size = total if size <= 0 or size >= total else int(size)
    for row in ordered[size:]:
        row["shortlisted"] = False
        row["flags"].append({"code": "NOT_IN_SHORTLIST",
                             "message": "销量口碑短名单未进入前 %d 名，未参与精排" % size,
                             "severity": "info"})
    for row in ordered[:size]:
        row["shortlisted"] = True
    return ordered[:size]


def score_rows(rows, weights, category, sales_context=None, rep_method="wilson", rep_prior=0.8):
    eligible = [r for r in rows if not r["blocked"]]
    basis_values = [r["unitLcc"] if r["unitLcc"] is not None else r["unitPrice"]
                    for r in eligible]
    basis_values = [v for v in basis_values if v is not None and v > 0]
    best_basis = min(basis_values) if basis_values else None
    anchor_values = [r.get("historicalUnitPrice") for r in eligible]
    anchor_values = [v for v in anchor_values if v is not None and v > 0]
    anchor_basis = min(anchor_values) if anchor_values else None
    if best_basis is not None and anchor_basis is not None:
        price_basis = min(best_basis, anchor_basis)
    else:
        price_basis = best_basis if best_basis is not None else anchor_basis

    for row in eligible:
        raw = row["raw"]
        basis = row["unitLcc"] if row["unitLcc"] is not None else row["unitPrice"]
        price_score = 100.0 if basis is None or price_basis is None or not basis else \
            max(0.0, min(100.0, price_basis / basis * 100))
        if anchor_basis and anchor_basis > 0 and basis and basis > 0:
            ratio = basis / anchor_basis
            if ratio <= 1.0:
                level = "历史低位"
            elif ratio <= 1.10:
                level = "接近历史低位"
            elif ratio <= 1.25:
                level = "高于历史低位"
            else:
                level = "明显高于历史低位"
            row["priceLevel"] = {"label": level, "ratio": round(ratio, 3)}
        else:
            row["priceLevel"] = None
        scores = {
            "price": round(price_score, 2),
            "quality": round(score_quality(raw, category), 2),
            "reputation": round(score_reputation(raw, sales_context, rep_method, rep_prior), 2),
            "aftersales": round(score_aftersales(raw), 2),
            "speed": round(score_speed(raw), 2),
            "risk": round(score_risk(raw, row["flags"]), 2),
            "sustainability": round(score_sustainability(raw), 2),
        }
        row["scores"] = scores
        row["weightedScore"] = round(sum(scores[d] * weights[d] for d in DIMENSIONS), 2)

    if eligible:
        matrix = [[r["scores"][d] for d in DIMENSIONS] for r in eligible]
        norms = [math.sqrt(sum(row[i] ** 2 for row in matrix)) or 1.0 for i in range(len(DIMENSIONS))]
        weighted = [[row[i] / norms[i] * weights[d] for i, d in enumerate(DIMENSIONS)]
                    for row in matrix]
        ideal = [max(col) for col in zip(*weighted)]
        nadir = [min(col) for col in zip(*weighted)]
        for row, vec in zip(eligible, weighted):
            d_pos = math.sqrt(sum((v - ideal[i]) ** 2 for i, v in enumerate(vec)))
            d_neg = math.sqrt(sum((v - nadir[i]) ** 2 for i, v in enumerate(vec)))
            row["topsis"] = round(d_neg / (d_pos + d_neg), 4) if (d_pos + d_neg) else 1.0
    else:
        for row in rows:
            row["topsis"] = None

    ordered = sorted(eligible, key=lambda r: (-r["weightedScore"], -r.get("topsis", 0)))
    for idx, row in enumerate(ordered, 1):
        row["rank"] = idx
    for row in rows:
        if row not in eligible:
            row["rank"] = 0

    return eligible


def sensitivity(eligible, weights):
    if not eligible:
        return {"stable": None, "details": []}
    details = []
    for delta in (-0.05, 0.05):
        new_price = min(0.95, max(0.01, weights["price"] + delta))
        scale = (1 - new_price) / max(1e-9, 1 - weights["price"])
        trial = dict(weights)
        trial["price"] = new_price
        for d in DIMENSIONS:
            if d != "price":
                trial[d] = weights[d] * scale
        top = max(eligible, key=lambda r: sum(r["scores"][d] * trial[d] for d in DIMENSIONS))
        details.append({"priceWeight": round(new_price, 3), "top": top["id"], "platform": top["platform"]})
    tops = {d["top"] for d in details}
    return {"stable": len(tops) == 1, "details": details}


def build_summary(eligible, rows, weights, sens):
    if not eligible:
        return {
            "bestOverall": None,
            "bestPrice": None,
            "bestQuality": None,
            "tentative": True,
            "methodDisagreement": False,
            "note": "没有可比对象，暂不能判定谁最优",
        }
    ranked = sorted(eligible, key=lambda r: r["rank"])
    topsis_top = max(eligible, key=lambda r: r.get("topsis", 0))
    price_top = min(eligible, key=lambda r: (r["unitPrice"] if r["unitPrice"] is not None else r["effectivePrice"]))
    quality_top = max(eligible, key=lambda r: r["scores"]["quality"])
    top_evidence = ranked[0].get("reviewEvidence") or {}
    low_evidence = top_evidence.get("level") in ("无", "低")
    anchor_values = [r.get("historicalUnitPrice") for r in eligible]
    anchor_values = [v for v in anchor_values if v is not None and v > 0]
    anchor_basis = min(anchor_values) if anchor_values else None
    current_low = price_top["unitPrice"] if price_top["unitPrice"] is not None else price_top["effectivePrice"]
    above_anchor = anchor_basis is not None and current_low is not None and current_low > anchor_basis * 1.05
    return {
        "bestOverall": ranked[0]["id"],
        "bestPlatform": ranked[0]["platform"],
        "bestPrice": price_top["id"],
        "bestQuality": quality_top["id"],
        "tentative": ranked[0]["evidenceConfidence"] < 60 or not sens["stable"] or low_evidence,
        "lowReviewEvidence": low_evidence,
        "priceAnchor": round(anchor_basis, 4) if anchor_basis is not None else None,
        "currentLowAboveAnchor": above_anchor,
        "methodDisagreement": topsis_top["id"] != ranked[0]["id"],
        "topsisTop": topsis_top["id"],
        "note": "价格分使用可比组最低单位价（有历史锚点时取两者更低）；销量高不能抵消质量或风险问题",
    }


def recommendation_reason(row):
    reasons = []
    scores = row.get("scores") or {}
    if scores.get("price", 0) >= 90:
        reasons.append("价格优势明显")
    elif scores.get("price", 0) >= 70:
        reasons.append("价格在可比组中较有竞争力")
    if scores.get("quality", 0) >= 45:
        reasons.append("品质与渠道证据相对更好")
    highlights = row.get("highlights") or []
    if highlights:
        reasons.append(highlights[0])
    if row.get("reviewEvidence", {}).get("level") in ("高", "中"):
        reasons.append("有%d条评测资料支撑" % row["reviewEvidence"].get("sourceCount", 0))
    return "；".join(reasons[:3]) or "综合得分较高"


def soft_profile(label):
    """把画像标签末尾的“优先”去掉，便于口语化表达。"""
    return re.sub(r"优先$", "", str(label or "")).strip() or str(label or "")


def conclusion_paragraphs(result):
    """生成口语化结论段落（MD/HTML 共用）。返回结构化段落，避免两处文案分叉。"""
    summary = result["summary"]
    rows = result["rows"]
    ranked = sorted([r for r in rows if r.get("rank")], key=lambda r: r["rank"])
    by_id = {r["id"]: r for r in rows}
    recs = summary.get("profileRecommendations") or []
    short = summary.get("shortlist") or {}
    candidates = short.get("candidates", len(rows))
    item_label = str(result.get("item") or "商品")

    overview = "这次一共看了 %d 款「%s」，其中 %d 款规格口径一致，先按销量口碑短名单取了前 %d 名精排。" % (
        len(rows), item_label, candidates, len(ranked))
    if not ranked:
        return {"overview": overview, "lead": None, "profileLines": [], "caveats": [
            "不过这些报价口径不一致或没有可比对象，暂时没法判定谁更值得买，建议先补齐规格和时点再比。"]}

    lead = ""
    if summary.get("bestOverall"):
        top = by_id[summary["bestOverall"]]
        lead_word = "暂时领先" if summary["tentative"] else "综合下来最值得买"
        lead = ("按价格、品质、口碑这些维度权衡，%s的是「%s」——到手 %s，加权总分 %.2f，%s。"
                % (lead_word, top["productName"], money(top["effectivePrice"]),
                   top["weightedScore"], recommendation_reason(top)))

    profile_lines = []
    for rec in recs:
        profile_lines.append({
            "profile": rec["profile"],
            "text": "如果你更在意%s，可以选「%s」（到手 %s）——%s。" % (
                soft_profile(rec["profile"]), rec["productName"],
                money(rec["effectivePrice"]), rec["reason"]),
        })

    caveats = ["最后提醒一句：价格随时会变，上面是 %s 的参考价，下单前一定以平台页面和最终结算价为准。"
               % result["asOf"]]
    if summary.get("lowReviewEvidence"):
        caveats.append("而且排名第一的商品评测证据不足（无或低等级），只能先当候选，下单前务必自行核对评测与口碑。")
    if summary.get("methodDisagreement"):
        caveats.append("另外，加权总分和另一种算法（TOPSIS）排第一的不一样，说明领先得不算特别稳，别只盯着第一名。")
    if not summary.get("sensitivity", {}).get("stable", True):
        caveats.append("还有，价格权重上下浮动 5 个百分点后首选就变了，这份排序对价格权重比较敏感，选的时候按自己取舍来。")
    if summary.get("currentLowAboveAnchor"):
        caveats.append("还有，当前最低到手价仍高于历史低位（%.2f 元/单位），整体价格偏高，不急用可以等回落。" % summary["priceAnchor"])
    return {"overview": overview, "lead": lead, "profileLines": profile_lines, "caveats": caveats}


def dim_compact(row):
    """维度分紧凑串，用于综合排名表（顺序同 DIMENSIONS）。"""
    return "/".join("%.0f" % max(0, min(100, row["scores"][d])) for d in DIMENSIONS)


def build_profile_recommendations(eligible, summary):
    if not eligible:
        return []
    ordered = sorted(eligible, key=lambda r: (-r["weightedScore"], -r.get("topsis", 0)))

    def price_key(r):
        return r["unitPrice"] if r["unitPrice"] is not None else r["effectivePrice"]

    picks = [
        ("综合均衡", ordered[0]),
        ("价格实惠", min(eligible, key=price_key)),
        ("品质与口碑", max(eligible, key=lambda r: (r["scores"]["quality"], r["scores"]["reputation"]))),
        ("售后与时效", max(eligible, key=lambda r: (r["scores"]["aftersales"], r["scores"]["speed"]))),
    ]
    chosen = []
    used = set()
    for label, row in picks:
        if row["id"] in used:
            continue
        chosen.append({"label": label, "row": row})
        used.add(row["id"])
        if len(chosen) >= 4:
            break
    while len(chosen) < 3 and len(used) < len(ordered):
        row = next(r for r in ordered if r["id"] not in used)
        chosen.append({"label": "其他偏好", "row": row})
        used.add(row["id"])

    results = []
    for item in chosen:
        row = item["row"]
        backup = next((r for r in ordered if r["id"] != row["id"] and r["id"] not in used), None)
        if backup is None:
            backup = next((r for r in ordered if r["id"] != row["id"]), None)
        results.append({
            "profile": item["label"],
            "productId": row["id"],
            "productName": row["productName"],
            "effectivePrice": row["effectivePrice"],
            "weightedScore": row["weightedScore"],
            "reason": recommendation_reason(row),
            "backupProduct": backup["productName"] if backup else "无其他可比对象",
            "backupPrice": backup["effectivePrice"] if backup else None,
            "backupReason": recommendation_reason(backup) if backup else "—",
        })
    return results


def money(value):
    if value is None:
        return "—"
    return "¥%.2f" % value


def short(value):
    if value is None:
        return "—"
    return "%.3f" % value


def join_list(items, fallback="—"):
    return "；".join(str(x) for x in (items or [])) or fallback


def review_link(source):
    url = str(source.get("url") or "").strip()
    label = source.get("title") or source.get("site") or "评测来源"
    if url.startswith("http://") or url.startswith("https://"):
        return "[%s](%s)" % (label, url.replace("(", "%28").replace(")", "%29"))
    return label


DISCLAIMER = (
    "口径与免责声明：以上为搜索或用户提供时点的参考价，价格、库存与活动随时变化，"
    "以平台实时页面与最终结算页为准。产品链接仅为用户提供的原始链接，用于复核；"
    "不生成、猜测或推广链接，不代表商业合作或效果背书。产品画像来自公开评测资料摘要，"
    "高赞不等于高质量，定性结论不参与加权总分；本内容不代表最低价承诺，不代购、不代付、"
    "不参与交易。选购平台占比表示实际从各平台选购商品的比例，并作为搜索采样规则；" 
    "不参与商品评分，用户可按自身习惯调整。"
    "本内容由 AI 辅助生成，仅供采购决策参考，涉及安全、医疗或合规事项请另询专业人士。"
)


def safe_href(url):
    text = str(url or "").strip()
    if text.startswith("http://") or text.startswith("https://"):
        return text.replace('"', "%22").replace("(", "%28").replace(")", "%29")
    return ""


def h(value):
    return html.escape(str(value if value is not None else ""), quote=True)


def ranked_rows(rows):
    return sorted([r for r in rows if r.get("rank")], key=lambda r: r["rank"])


def excluded_rows(rows):
    return [r for r in rows if not r["blocked"] and not r.get("rank")]


def to_markdown(result):
    lines = []
    summary = result["summary"]
    rows = result["rows"]
    eligible = ranked_rows(rows)
    shortlist_excluded = excluded_rows(rows)
    by_id = {r["id"]: r for r in rows}
    lines.append("# 采购比价结果：%s" % result["item"])
    lines.append("")

    lines.append("## 1. 结论")
    lines.append("")
    lines.append("- 数据时点：%s ｜ 可比单位：%s ｜ %d 款候选 · %d 款入榜" % (
        result["asOf"], result["comparability"]["mainUnit"] or "无", len(rows), len(eligible)))
    lines.append("")
    conclusion = conclusion_paragraphs(result)
    lines.append(conclusion["overview"])
    lines.append("")
    if conclusion["lead"]:
        lines.append(conclusion["lead"])
        lines.append("")
    for item in conclusion["profileLines"]:
        lines.append("- " + item["text"])
    lines.append("")
    for caveat in conclusion["caveats"]:
        lines.append("> " + caveat)
    lines.append("")
    recs = summary.get("profileRecommendations") or []

    lines.append("## 2. 综合排名")
    lines.append("")
    lines.append("加权总分与七个维度分放在一起看，方便判断“为什么是它”；评分权重与维度定义见表下。")
    lines.append("")
    lines.append("| 排名 | 商品 | 产品链接/搜索名称 | 加权总分 | TOPSIS | 维度分（价/品/口/售/时/险/续） | 为什么推荐 | 置信度 | 主要风险 |")
    lines.append("|---:|---|---|---:|---:|---|---|---:|---|")
    for r in sorted(eligible, key=lambda x: x["rank"]):
        risks = "；".join(f["message"] for f in r["flags"] if f["severity"] == "warning") or "无"
        ref, _ = product_ref(r)
        lines.append("| %d | %s | %s | %.2f | %.3f | %s | %s | %.0f%% | %s |" % (
            r["rank"], r["productName"], ref, r["weightedScore"],
            r.get("topsis") or 0, dim_compact(r), recommendation_reason(r),
            r["evidenceConfidence"], risks[:60]))
    blockers = [r for r in rows if r["blocked"]]
    if blockers:
        lines.append("")
        lines.append("未进入主排名：" + "；".join(
            "%s（%s）" % (r["productName"], "；".join(f["message"] for f in r["flags"])) for r in blockers
        ))
    if shortlist_excluded:
        lines.append("")
        lines.append("未进入销量口碑短名单：" + "；".join(
            "%s（口碑销量 %.1f）" % (r["productName"], r.get("shortlistScore") or 0) for r in shortlist_excluded
        ))
    lines.append("")
    lines.append("- 评分权重：%s" % " / ".join("%s %.0f%%" % (DIM_LABELS[d], result["weights"][d] * 100) for d in DIMENSIONS))
    lines.append("")
    lines.append("> 维度定义：产品亮点=具体差异；已验证优点=高等级或多来源支持；主要缺点=共性限制优先；推荐/不推荐人群=人群+场景；评测证据不参与加权总分。维度分顺序为价格/品质/口碑销量/售后/时效/风险/可持续，满分 100。口碑销量分=商品口碑 40%（Wilson 置信区间或贝叶斯均值，综合评分与评价次数）+ 跨平台销量 30%（平台内对数归一）+ 店铺评价 20% + 投诉 10%。")
    lines.append("")

    lines.append("## 3. 推荐产品明细说明")
    lines.append("")
    lines.append("以下明细把产品参数、价格与产品画像放在一起，便于逐项复核；维度分与加权总分见上方综合排名表。")
    lines.append("")
    detail_ids = []
    for rec in recs:
        for key in ("productId",):
            rid = rec.get(key)
            if rid and rid in by_id and rid not in detail_ids:
                detail_ids.append(rid)
    if not detail_ids:
        detail_ids = [r["id"] for r in sorted(eligible, key=lambda x: x["rank"])[:3]]
    for rid in detail_ids:
        r = by_id[rid]
        ev = r.get("reviewEvidence") or {}
        lines.append("### %s" % r["productName"])
        lines.append("")
        param_line = "规格 %s ｜ 平台 %s ｜ 店铺 %s ｜ 渠道 %s ｜ 发货时效 %s 天" % (
            r["spec"], r["platform"], r.get("seller") or "—",
            r.get("authenticity") or r.get("sellerType") or "—",
            ("%g" % r["shipDays"]) if r.get("shipDays") is not None else "—")
        if r.get("sku") or r.get("model"):
            param_line += " ｜ 型号/SKU %s" % (r.get("model") or r.get("sku") or "—")
        lines.append("**产品参数**：" + param_line)
        price_line = "门槛 %d 件 ｜ 标价 %s ｜ 运费 %s ｜ 优惠 %s ｜ 整单到手 %s ｜ 单位价 %s%s" % (
            r["needQty"], money(r["price"]), money(r["ship"]), money(r["coupon"]),
            money(r["effectivePrice"]), short(r["unitPrice"]), "/%s" % r["unit"] if r["unit"] else "")
        if r.get("historicalPrice") is not None:
            price_line += " ｜ 历史锚点 %s" % money(r["historicalPrice"])
            if r.get("priceLevel"):
                price_line += "（%s）" % r["priceLevel"]["label"]
        lines.append("**价格明细**：" + price_line)
        detail = safe_href(r.get("detailUrl") or r.get("url"))
        if detail:
            lines.append("**产品详细地址**：[查看商品详情](%s)%s" % (detail, ("（%s）" % r["detailNote"]) if r.get("detailNote") else ""))
        else:
            lines.append("**产品详细地址**：%s" % (r.get("detailNote") or "未获取到可稳定访问的商品详情页；请按搜索名称在平台内核对，不提供推广或猜测链接。"))
        lines.append("")
        lines.append("- 产品亮点：%s" % join_list(r.get("highlights")))
        lines.append("- 已验证优点：%s" % join_list(r.get("pros")))
        lines.append("- 主要缺点：%s" % join_list(ev.get("sharedCons") or r.get("cons")))
        lines.append("- 推荐人群：%s" % join_list(r.get("recommendedFor")))
        lines.append("- 不推荐人群：%s" % join_list(r.get("notRecommendedFor")))
        lines.append("- 证据说明：%d 条来源、%d 个独立站点，等级分布 %s；%s。" % (
            ev.get("sourceCount") or 0, ev.get("independentSites") or 0,
            "、".join("%s=%d" % (k, v) for k, v in sorted((ev.get("gradeSummary") or {}).items())) or "无",
            ev.get("note") or "无评测依据",
        ))
        lines.append("")

    lines.append("## 4. 数据来源")
    lines.append("")
    lines.append("| 平台/站点 | 类型 | 报价数 | 评测资料数 |")
    lines.append("|---|---|---:|---:|")
    for source in result.get("dataPlatforms") or []:
        lines.append("| %s | %s | %d | %d |" % (
            source.get("name") or "—", source.get("type") or "—",
            source.get("offerCount") or 0, source.get("sourceCount") or 0,
        ))
    lines.append("")

    lines.append("## 5. 选购平台对比")
    lines.append("")
    lines.append("| 平台 | 本次占比 | 默认占比 |")
    lines.append("|---|---:|---:|")
    for name, value in (result.get("platformWeights") or {}).items():
        lines.append("| %s | %.0f%% | %.0f%% |" % (
            name, value * 100, DEFAULT_PLATFORM_WEIGHTS.get(name, 0) * 100,
        ))
    lines.append("")
    quota = result.get("searchQuota") or {}
    quota_text = "、".join("%s %d 条" % (k, v) for k, v in (quota.get("quota") or {}).items())
    lines.append("**搜索规则**：平台占比表示实际从该平台选购商品的比例，同时也是搜索采样规则——按占比分配各平台的候选报价采集量，本次目标共 %d 条：%s。用户常用拼多多可调至 50%%，京东会员可提高京东占比；占比不参与商品评分，实际价格以平台页面为准。" % (quota.get("sampleSize") or 10, quota_text))
    lines.append("")

    source_rows = [r for r in rows if r.get("reviewSources")]
    if source_rows:
        lines.append("## 6. 评测资料来源")
        lines.append("")
        lines.append("| 商品 | 等级 | 站点 | 来源 | 类型 | 互动 | 发布日期 | 关键结论 |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for r in source_rows:
            for source in r["reviewSources"]:
                lines.append("| %s | %s | %s | %s | %s | 赞%d/评%d | %s | %s |" % (
                    r["productName"], source.get("grade") or "—", source.get("site") or "—",
                    review_link(source), source.get("sourceType") or "—",
                    source.get("upvotes") or 0, source.get("comments") or 0,
                    source.get("publishedAt") or "—", source.get("keyConclusion") or "—",
                ))
        lines.append("")

    lines.append("## 7. 口径与免责声明")
    lines.append("")
    lines.append(DISCLAIMER)
    return "\n".join(lines)


def to_html(result):
    out = []
    out.append("<!DOCTYPE html>")
    out.append('<html lang="zh-CN"><head><meta charset="utf-8">')
    out.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    out.append("<title>%s - 采购比价报告</title>" % h(result["item"]))
    out.append("""<style>
:root{--paper:#faf9f5;--card:#fff;--ink:#243330;--muted:#6a7672;--line:#e7e4db;--accent:#0e6f5c;--accent-ink:#0a5446;--accent-soft:#e6f0eb;--good:#157a52;--warn:#a05e00;--bad:#b03024;--serif:Georgia,"Songti SC","STSong","SimSun",serif;--sans:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Segoe UI",sans-serif}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font-family:var(--sans);line-height:1.7;padding:40px 24px;font-size:15px}
.wrap{max-width:1120px;margin:0 auto}
h2{font-family:var(--serif);font-size:21px;font-weight:700;margin:36px 0 14px;display:flex;align-items:baseline;gap:12px;border-bottom:1px solid var(--line);padding-bottom:6px}
h2 .no{font-family:var(--sans);font-size:13px;color:var(--accent);font-weight:700}
h3{font-size:16px;margin:20px 0 8px}
.tw{overflow-x:auto;background:var(--card);border:1px solid var(--line)}
table{width:100%;border-collapse:collapse;font-size:14px;min-width:660px}
th,td{padding:10px 12px;border-bottom:1px solid var(--line);text-align:left;vertical-align:middle}
th{background:var(--paper);color:var(--muted);font-size:12.5px;font-weight:600;letter-spacing:.4px;white-space:nowrap}
tbody tr:nth-child(even){background:#fdfcfa}
tbody tr:last-child td{border-bottom:none}
tbody tr.toprank{background:var(--accent-soft)}
.rankbadge{display:inline-flex;width:22px;height:22px;border-radius:50%;align-items:center;justify-content:center;background:var(--ink);color:#fff;font-size:12px;font-weight:700;font-family:var(--serif)}
tr.toprank .rankbadge{background:var(--accent)}
.num{font-family:var(--serif);font-variant-numeric:tabular-nums}.score{font-variant-numeric:tabular-nums}
a{color:var(--accent-ink);text-decoration:underline;text-underline-offset:3px;text-decoration-color:#b9d4cb}
a:hover{color:var(--accent)}
.note{color:var(--muted);font-size:13px;margin:10px 0;max-width:72ch}
.card{background:var(--card);border:1px solid var(--line);padding:16px 18px;margin:12px 0}
.lead{font-size:15.5px}.lead p{margin:0 0 10px}.lead p:last-child{margin-bottom:0}.lead strong{font-family:var(--serif)}
.recs{margin:6px 0 0;padding-left:20px}.recs li{margin:5px 0;line-height:1.7}
.dimgrid{display:grid;grid-template-columns:repeat(2,minmax(78px,1fr));gap:3px 12px;min-width:210px}
.dimgrid .cellbar{min-width:0;gap:6px}.dimgrid .cellbar .track{min-width:26px}
.cellbar{display:flex;align-items:center;gap:8px;min-width:92px}
.cellbar .track{flex:1;height:6px;background:#eeece4;border-radius:3px;overflow:hidden;min-width:48px}
.cellbar .fill{height:100%;border-radius:3px}
.cellbar b{font-family:var(--serif);font-weight:600;font-size:13px;min-width:20px;text-align:right}
.stack{display:flex;height:28px;border:1px solid var(--line);background:var(--card);margin:12px 0 6px}
.stack div{display:flex;align-items:center;justify-content:center;font-size:11.5px;white-space:nowrap;overflow:hidden}
.legend{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:12.5px;color:var(--muted);margin:4px 0 12px}
.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.kv{margin:4px 0}.kv b{color:var(--muted);font-weight:600}
.ok{color:var(--good)}.warn{color:var(--warn)}.bad{color:var(--bad)}
.disclaimer{background:#f7f2e6;border:1px solid #e7dcbe;color:#6a531d;padding:14px 18px;font-size:13px;line-height:1.8}
@media(max-width:760px){body{padding:20px 14px}}
@media print{body{background:#fff;padding:0}.tw{overflow:visible}h2{page-break-after:avoid}tbody tr.toprank{background:#eef4f0}}
</style></head><body><div class="wrap">""")
    DIM_COLORS = [("#0e6f5c", "#fff"), ("#2f6f8f", "#fff"), ("#8a6fb0", "#fff"),
                  ("#c08a3e", "#fff"), ("#5b8c5a", "#fff"), ("#b0654a", "#fff"), ("#7d8a3f", "#fff")]
    PLATFORM_COLOR_MAP = {"京东": "#a5281b", "淘宝": "#c2570d", "天猫": "#c2570d", "拼多多": "#a52a20",
                          "抖音": "#4a3b6b", "苏宁": "#4a6fa5", "唯品会": "#8f4a78", "得物": "#0a9fd8"}
    PLATFORM_FALLBACK = ["#5d7a6a", "#7a6a5d", "#5d6a7a", "#6a5d7a", "#4a5d6a"]

    def render_table(headers, rows, row_classes=None):
        out.append("<table><thead><tr>%s</tr></thead><tbody>" % "".join("<th>%s</th>" % h(x) for x in headers))
        for i, row in enumerate(rows):
            cls = ' class="%s"' % row_classes[i] if row_classes and row_classes[i] else ""
            out.append("<tr%s>%s</tr>" % (cls, "".join("<td>%s</td>" % cell for cell in row)))
        out.append("</tbody></table>")

    def stack_bar(items):
        # items: (label, fraction, color, text_color)
        out.append('<div class="stack">')
        for label, frac, color, tcolor in items:
            pct = max(frac * 100, 0.0)
            show = pct >= 8
            out.append('<div style="width:%.2f%%;background:%s;color:%s" title="%s %.0f%%">%s</div>' % (
                pct, color, tcolor, h(label), pct, h("%s %.0f%%" % (label, pct)) if show else ""))
        out.append("</div>")

    def legend(items):
        out.append('<div class="legend">')
        for label, frac, color, _t in items:
            out.append("<span><i style=\"background:%s\"></i>%s %.0f%%</span>" % (color, h(label), frac * 100))
        out.append("</div>")

    summary = result["summary"]
    rows = result["rows"]
    eligible = ranked_rows(rows)
    shortlist_excluded = excluded_rows(rows)
    by_id = {r["id"]: r for r in rows}
    recs = summary.get("profileRecommendations") or []

    # 1. 结论（口语化段落，不用表格）
    out.append("<h2><span class=\"no\">1</span>结论</h2>")
    out.append('<p class="note">数据时点 %s ｜ 可比单位 %s ｜ %d 款候选 · %d 款入榜</p>' % (
        h(result["asOf"]), h(result["comparability"]["mainUnit"] or "无"), len(rows), len(eligible)))
    conclusion = conclusion_paragraphs(result)
    out.append('<div class="card lead">')
    out.append('<p>%s</p>' % h(conclusion["overview"]))
    if conclusion["lead"]:
        out.append('<p><strong>%s</strong></p>' % h(conclusion["lead"]))
    if conclusion["profileLines"]:
        out.append('<ul class="recs">')
        for item in conclusion["profileLines"]:
            out.append('<li>%s</li>' % h(item["text"]))
        out.append('</ul>')
    elif eligible:
        for r in sorted(eligible, key=lambda x: x["rank"])[:3]:
            out.append('<p>%s，%s，%s。</p>' % (h(r["productName"]), money(r["effectivePrice"]), h(recommendation_reason(r))))
    out.append('</div>')
    for caveat in conclusion["caveats"]:
        out.append('<p class="warn">%s</p>' % h(caveat))

    # 2. 综合排名
    out.append("<h2><span class=\"no\">2</span>综合排名</h2>")
    out.append('<p class="note">加权总分与七个维度分放在一起看，方便判断“为什么是它”；评分权重与维度定义见表下。</p>')
    rank_rows = []
    rank_cls = []
    for i, r in enumerate(sorted(eligible, key=lambda x: x["rank"])):
        detail = safe_href(r.get("detailUrl") or r.get("url"))
        ref = '<a href="%s" target="_blank" rel="noopener noreferrer">%s</a>' % (h(detail), h(r["productName"])) if detail else h(r.get("searchName") or r["productName"])
        risks = "；".join(f["message"] for f in r["flags"] if f["severity"] == "warning") or "无"
        dim_cells = []
        for j, d in enumerate(DIMENSIONS):
            score = max(0.0, min(100.0, r["scores"][d]))
            color, _tcolor = DIM_COLORS[j % len(DIM_COLORS)]
            dim_cells.append('<div class="cellbar"><div class="track"><div class="fill" style="width:%.0f%%;background:%s"></div></div><b>%.0f</b></div>'
                             % (score, color, score))
        rank_rows.append(['<span class="rankbadge">%d</span>' % r["rank"], h(r["productName"]), ref,
                          '<span class="score num">%.2f</span>' % r["weightedScore"],
                          '<span class="num">%.3f</span>' % (r.get("topsis") or 0),
                          '<div class="dimgrid">%s</div>' % "".join(dim_cells),
                          h(recommendation_reason(r)),
                          "%.0f%%" % r["evidenceConfidence"], h(risks[:60])])
        rank_cls.append("toprank" if i == 0 else "")
    out.append('<div class="tw">')
    render_table(["排名", "商品", "产品链接/搜索名称", "加权总分", "TOPSIS", "维度分（价/品/口/售/时/险/续）", "为什么推荐", "置信度", "主要风险"], rank_rows, rank_cls)
    out.append('</div>')
    blockers = [r for r in rows if r["blocked"]]
    if blockers:
        out.append('<p class="note">未进入主排名：%s</p>' % h("；".join(
            "%s（%s）" % (r["productName"], "；".join(f["message"] for f in r["flags"])) for r in blockers)))
    if shortlist_excluded:
        out.append('<p class="note">未进入销量口碑短名单：%s</p>' % h("；".join(
            "%s（口碑销量 %.1f）" % (r["productName"], r.get("shortlistScore") or 0) for r in shortlist_excluded)))
    weight_items = [(DIM_LABELS[d], result["weights"][d]) + DIM_COLORS[i]
                    for i, d in enumerate(DIMENSIONS)]
    out.append('<p class="kv" style="margin-top:16px"><b>评分权重构成</b></p>')
    stack_bar(weight_items)
    legend(weight_items)
    out.append('<p class="note">维度定义：产品亮点=具体差异；已验证优点=高等级或多来源支持；主要缺点=共性限制优先；推荐/不推荐人群=人群+场景；评测证据不参与加权总分。维度分顺序为价格/品质/口碑销量/售后/时效/风险/可持续，满分 100，条越长分越高。口碑销量分=商品口碑 40%（Wilson 置信区间或贝叶斯均值，综合评分与评价次数）+ 跨平台销量 30%（平台内对数归一）+ 店铺评价 20% + 投诉 10%。</p>')

    # 3. 推荐产品明细说明
    out.append("<h2><span class=\"no\">3</span>推荐产品明细说明</h2>")
    out.append('<p class="note">以下明细把产品参数、价格与产品画像放在一起，便于逐项复核；维度分与加权总分见上方综合排名表。</p>')
    detail_ids = []
    for rec in recs:
        rid = rec.get("productId")
        if rid and rid in by_id and rid not in detail_ids:
            detail_ids.append(rid)
    if not detail_ids:
        detail_ids = [r["id"] for r in sorted(eligible, key=lambda x: x["rank"])[:3]]
    for rid in detail_ids:
        r = by_id[rid]
        ev = r.get("reviewEvidence") or {}
        out.append("<h3>%s</h3>" % h(r["productName"]))
        out.append('<div class="card">')
        param_line = ("规格 %s ｜ 平台 %s ｜ 店铺 %s ｜ 渠道 %s ｜ 发货时效 %s 天"
                      % (h(r["spec"]), h(r["platform"]), h(r.get("seller") or "—"),
                         h(r.get("authenticity") or r.get("sellerType") or "—"),
                         h(("%g" % r["shipDays"]) if r.get("shipDays") is not None else "—")))
        if r.get("sku") or r.get("model"):
            param_line += " ｜ 型号/SKU %s" % h(r.get("model") or r.get("sku") or "—")
        out.append('<p class="kv"><b>产品参数：</b>%s</p>' % param_line)
        price_line = ("门槛 %d 件 ｜ 标价 %s ｜ 运费 %s ｜ 优惠 %s ｜ 整单到手 %s ｜ 单位价 %s%s"
                      % (r["needQty"], money(r["price"]), money(r["ship"]), money(r["coupon"]),
                         money(r["effectivePrice"]), short(r["unitPrice"]), h("/%s" % r["unit"] if r["unit"] else "")))
        if r.get("historicalPrice") is not None:
            price_line += " ｜ 历史锚点 %s" % money(r["historicalPrice"])
            if r.get("priceLevel"):
                price_line += "（%s）" % h(r["priceLevel"]["label"])
        out.append('<p class="kv"><b>价格明细：</b>%s</p>' % price_line)
        detail = safe_href(r.get("detailUrl") or r.get("url"))
        if detail:
            note = "（%s）" % h(r["detailNote"]) if r.get("detailNote") else ""
            address = '<a href="%s" target="_blank" rel="noopener noreferrer">查看商品详情</a>%s' % (h(detail), note)
        else:
            address = h(r.get("detailNote") or "未获取到可稳定访问的商品详情页；请按搜索名称在平台内核对，不提供推广或猜测链接。")
        out.append('<p class="kv"><b>产品详细地址：</b>%s</p>' % address)
        out.append('<p class="kv"><b>产品亮点：</b>%s</p>' % h(join_list(r.get("highlights"))))
        out.append('<p class="kv"><b>已验证优点：</b>%s</p>' % h(join_list(r.get("pros"))))
        out.append('<p class="kv"><b>主要缺点：</b>%s</p>' % h(join_list(ev.get("sharedCons") or r.get("cons"))))
        out.append('<p class="kv"><b>推荐人群：</b>%s</p>' % h(join_list(r.get("recommendedFor"))))
        out.append('<p class="kv"><b>不推荐人群：</b>%s</p>' % h(join_list(r.get("notRecommendedFor"))))
        out.append('<p class="kv"><b>证据说明：</b>%d 条来源、%d 个独立站点，等级分布 %s；%s。</p>' % (
            ev.get("sourceCount") or 0, ev.get("independentSites") or 0,
            h("、".join("%s=%d" % (k, v) for k, v in sorted((ev.get("gradeSummary") or {}).items())) or "无"),
            h(ev.get("note") or "无评测依据"),
        ))
        out.append("</div></div>")

    # 4. 数据来源
    out.append("<h2><span class=\"no\">4</span>数据来源</h2>")
    out.append('<div class="tw">')
    render_table(
        ["平台/站点", "类型", "报价数", "评测资料数"],
        [[h(s.get("name")), h(s.get("type")), s.get("offerCount") or 0, s.get("sourceCount") or 0]
         for s in (result.get("dataPlatforms") or [])],
    )
    out.append('</div>')

    # 5. 选购平台对比
    out.append("<h2><span class=\"no\">5</span>选购平台对比</h2>")
    pw_items = []
    for i, (name, value) in enumerate((result.get("platformWeights") or {}).items()):
        color = PLATFORM_COLOR_MAP.get(name) or PLATFORM_FALLBACK[i % len(PLATFORM_FALLBACK)]
        pw_items.append((name, value, color, "#fff"))
    if pw_items:
        stack_bar(pw_items)
        legend(pw_items)
    out.append('<div class="tw">')
    render_table(
        ["平台", "本次占比", "默认占比"],
        [[h(name), '<span class="num">%.0f%%</span>' % (value * 100), '<span class="num">%.0f%%</span>' % (DEFAULT_PLATFORM_WEIGHTS.get(name, 0) * 100)]
         for name, value in (result.get("platformWeights") or {}).items()],
    )
    out.append('</div>')
    quota = result.get("searchQuota") or {}
    quota_text = "、".join("%s %d 条" % (h(k), v) for k, v in (quota.get("quota") or {}).items())
    out.append('<p class="note"><b>搜索规则</b>：平台占比即实际从该平台选购商品的比例，同时决定搜索采样量——按占比分配各平台候选报价，本次目标共 %d 条：%s。常用拼多多可调至 50%%，京东会员可提高京东占比；占比不参与商品评分，实际价格以平台页面为准。</p>' % (quota.get("sampleSize") or 10, quota_text))

    # 7. 评测资料来源
    source_rows = [r for r in rows if r.get("reviewSources")]
    if source_rows:
        out.append("<h2><span class=\"no\">6</span>评测资料来源</h2>")
        src_rows = []
        for r in source_rows:
            for source in r["reviewSources"]:
                url = safe_href(source.get("url"))
                link = '<a href="%s" target="_blank" rel="noopener noreferrer">%s</a>' % (h(url), h(source.get("title"))) if url else h(source.get("title"))
                src_rows.append([h(r["productName"]), h(source.get("grade")), h(source.get("site")), link,
                                 h(source.get("sourceType")), "赞%d/评%d" % (source.get("upvotes") or 0, source.get("comments") or 0),
                                 h(source.get("publishedAt") or "—"), h(source.get("keyConclusion") or "—")])
        out.append('<div class="tw">')
        render_table(["商品", "等级", "站点", "来源", "类型", "互动", "发布日期", "关键结论"], src_rows)
        out.append('</div>')

    # 7. 口径与免责声明
    out.append("<h2><span class=\"no\">7</span>口径与免责声明</h2>")
    out.append('<div class="disclaimer">%s</div>' % h(DISCLAIMER))
    out.append("</div></body></html>")
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser(description="Multi-criteria price comparison")
    parser.add_argument("--data", help="JSON file path or inline JSON")
    parser.add_argument("--template", action="store_true", help="Print the input template")
    parser.add_argument("--profile", default=None, choices=sorted(PROFILES.keys()))
    parser.add_argument("--weights", help="Inline JSON object overriding selected weights")
    parser.add_argument("--platform-weights", help="Inline JSON object overriding platform purchase shares")
    parser.add_argument("--format", choices=["json", "md", "html"], default="json")
    parser.add_argument("--out", help="Write output to a file")
    parser.add_argument("--lcc", action="store_true", help="Enable life-cycle cost calculation")
    parser.add_argument("--shortlist-size", type=int, default=None, help="Top-N market-validation shortlist size (default 10)")
    parser.add_argument("--reputation-method", choices=REPUTATION_METHODS, default=None, help="Reputation method: wilson (default) or bayes")
    parser.add_argument("--as-of", help="Decision date YYYY-MM-DD")
    args = parser.parse_args()

    if args.template:
        path = Path(__file__).resolve().parent.parent / "templates" / "input_template.json"
        sys.stdout.write(path.read_text(encoding="utf-8"))
        return 0

    if not args.data:
        print("ERROR: --data is required, or use --template", file=sys.stderr)
        return 2

    try:
        source = Path(args.data)
        if source.exists():
            payload = json.loads(source.read_text(encoding="utf-8"))
        else:
            payload = json.loads(args.data)
    except Exception as exc:
        print("ERROR: cannot parse input JSON: %s" % exc, file=sys.stderr)
        return 2

    if not isinstance(payload, dict) or not isinstance(payload.get("offers"), list):
        print("ERROR: input must be an object with an offers array", file=sys.stderr)
        return 2

    item = str(payload.get("item") or "未命名商品")
    category = str(payload.get("category") or args.profile or "")
    profile = args.profile or str(payload.get("profile") or "balanced")
    if category in PROFILES and profile == "balanced":
        profile = category
    as_of = parse_date(args.as_of or payload.get("asOf")) or dt.date.today()

    restricted_scope = " ".join([
        item,
        str(category or ""),
        str(payload.get("category") or ""),
        " ".join(str(o.get("title") or "") + " " + str(o.get("spec") or "")
                 for o in payload.get("offers", []) if isinstance(o, dict)),
    ])
    blocked_tokens = restricted_category_hits(restricted_scope)
    if blocked_tokens:
        print("ERROR: 检测到受监管品类（%s），本 skill 不支持比价，已终止。" % "、".join(blocked_tokens), file=sys.stderr)
        return 2

    custom_weights = None
    if args.weights:
        try:
            custom_weights = json.loads(args.weights)
        except Exception as exc:
            print("ERROR: cannot parse --weights: %s" % exc, file=sys.stderr)
            return 2
    else:
        custom_weights = payload.get("weights")
    weights, notes = resolve_weights(profile, custom_weights)

    custom_platform_weights = None
    if args.platform_weights:
        try:
            custom_platform_weights = json.loads(args.platform_weights)
        except Exception as exc:
            print("ERROR: cannot parse --platform-weights: %s" % exc, file=sys.stderr)
            return 2
    else:
        custom_platform_weights = payload.get("platformWeights")
    platform_weights, platform_notes = resolve_platform_weights(custom_platform_weights)
    notes.extend(platform_notes)
    search_quota = build_search_quota(platform_weights, payload.get("platformSampleSize"))

    lcc_cfg = dict(payload.get("lcc") or {})
    if args.lcc:
        lcc_cfg["enabled"] = True

    # 顶层 reviewSources 作为所有 offer 的默认评测证据源：
    # 单条 offer 未自带 reviewSources 时继承顶层，已自带则优先用自身的。
    # 修复此前"评测源写在顶层被忽略、第 6 节评测资料来源缺失"的问题。
    top_review_sources = payload.get("reviewSources") or []
    rows = []
    for raw in payload["offers"]:
        if not isinstance(raw, dict):
            continue
        if top_review_sources and not raw.get("reviewSources"):
            raw = dict(raw)
            raw["reviewSources"] = top_review_sources
        prepared = prepare_offer(raw, as_of, lcc_cfg, category)
        if prepared is not None:
            rows.append(prepared)
    rep_method = (args.reputation_method or str(payload.get("reputationMethod") or "wilson")).strip().lower()
    if rep_method not in REPUTATION_METHODS:
        rep_method = "wilson"
    if args.shortlist_size is not None:
        shortlist_size = int(args.shortlist_size)
    else:
        shortlist_size = int(max(0, num(payload.get("shortlistSize"), DEFAULT_SHORTLIST_SIZE) or 0))

    mark_group_checks(rows)
    comparable, main_unit, groups = determine_comparable(rows)
    sales_context = compute_sales_context(comparable)
    rep_prior = compute_reputation_prior(comparable)
    shortlist = select_shortlist(comparable, shortlist_size, sales_context, rep_method, rep_prior)
    eligible = score_rows(shortlist, weights, category, sales_context, rep_method, rep_prior)
    sens = sensitivity(eligible, weights)
    summary = build_summary(eligible, rows, weights, sens)
    summary["sensitivity"] = sens
    summary["shortlist"] = {
        "size": shortlist_size,
        "candidates": len(comparable),
        "selected": len(shortlist),
        "method": rep_method,
    }
    summary["profileRecommendations"] = build_profile_recommendations(eligible, summary)

    public_rows = []
    for r in rows:
        public = {k: v for k, v in r.items() if k not in ("raw", "coverage")}
        public["flags"] = r["flags"]
        public_rows.append(public)

    result = {
        "item": item,
        "asOf": str(as_of),
        "profile": profile,
        "weights": weights,
        "notes": notes,
        "dataPlatforms": build_data_platforms(payload, rows),
        "platformWeights": platform_weights,
        "searchQuota": search_quota,
        "comparability": {
            "mainUnit": main_unit,
            "groupSizes": {u: len(v) for u, v in groups.items()},
            "status": "OK" if eligible else "NOT_COMPARABLE",
        },
        "summary": summary,
        "rows": public_rows,
    }

    if args.format == "html":
        output = to_html(result)
    elif args.format == "md":
        output = to_markdown(result)
    else:
        output = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(output + "\n", encoding="utf-8")
        print(args.out)
    else:
        print(output)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:
        sys.exit(0)
    except Exception as exc:
        print("ERROR: unexpected failure: %s" % exc, file=sys.stderr)
        sys.exit(2)
