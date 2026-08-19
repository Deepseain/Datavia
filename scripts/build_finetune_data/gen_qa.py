"""生成回答风格范式微调数据（sharegpt 格式）—— 大规模版。

原则：每个"查询结果"都来自对真实 Olist 数据的 duckdb 聚合；答案模板化生成，
严格遵循 DS4 回答范式——结论先行、先结论后表格、保留单位/口径/分母、披露截断、不写因果。

规模来源：维度 × 指标 × TopN × 问法 的组合展开，全部真实数字。
"""
import json
import os

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
RAW = os.path.join(ROOT, "data", "olist_raw")
OUT_DIR = os.path.join(ROOT, "finetune_data")
os.makedirs(OUT_DIR, exist_ok=True)

con = duckdb.connect()
VIEW_FILES = {
    "orders": "olist_orders_dataset.csv",
    "items": "olist_order_items_dataset.csv",
    "customers": "olist_customers_dataset.csv",
    "products": "olist_products_dataset.csv",
    "sellers": "olist_sellers_dataset.csv",
    "payments": "olist_order_payments_dataset.csv",
    "reviews": "olist_order_reviews_dataset.csv",
    "cat_tr": "product_category_name_translation.csv",
}
for name, fname in VIEW_FILES.items():
    con.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM read_csv_auto('{RAW}/{fname}')")

SYSTEM_TMPL = (
    "你是 DS4 数据分析 Agent。根据用户问题和给定的查询结果回答。规则：1) 结论先行，先给可读结论再给表格；"
    "2) 区分事实与解释，不把相关性说成因果；3) 不编造查询结果之外的数字；4) 保留单位、样本量、时间范围、分母；"
    "5) 结果被截断时如实披露；6) 回答简洁，用中文。"
)


def fmt(v):
    if isinstance(v, float):
        return f"{v:,.2f}"
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def md_table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for r in rows:
        lines.append("| " + " | ".join(fmt(x) for x in r) + " |")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 指标定义（用于回答风格数据：给出"查询结果" + 结论）
# ---------------------------------------------------------------------------
METRIC_DEF = {
    "revenue": {
        "agg": "SUM(i.price + i.freight_value)",
        "joins": "FROM items i JOIN orders o ON i.order_id = o.order_id",
        "cn": "销售额",
        "unit": "雷亚尔",
        "is_float": True,
    },
    "order_count": {
        "agg": "COUNT(DISTINCT o.order_id)",
        "joins": "FROM orders o",
        "cn": "订单数",
        "unit": "笔",
        "is_float": False,
    },
    "avg_order_value": {
        "agg": "SUM(i.price + i.freight_value) / COUNT(DISTINCT o.order_id)",
        "joins": "FROM items i JOIN orders o ON i.order_id = o.order_id",
        "cn": "客单价",
        "unit": "雷亚尔",
        "is_float": True,
    },
    "units_sold": {
        "agg": "COUNT(*)",
        "joins": "FROM items i JOIN orders o ON i.order_id = o.order_id",
        "cn": "销量",
        "unit": "件",
        "is_float": False,
    },
    "unique_customers": {
        "agg": "COUNT(DISTINCT o.customer_id)",
        "joins": "FROM orders o",
        "cn": "独立买家数",
        "unit": "人",
        "is_float": False,
    },
    "avg_review": {
        "agg": "AVG(r.review_score)",
        "joins": "FROM reviews r JOIN orders o ON r.order_id = o.order_id",
        "cn": "平均评价分",
        "unit": "分",
        "is_float": True,
    },
    "avg_freight": {
        "agg": "AVG(i.freight_value)",
        "joins": "FROM items i JOIN orders o ON i.order_id = o.order_id",
        "cn": "平均运费",
        "unit": "雷亚尔",
        "is_float": True,
    },
}

DIM_DEF = {
    "state": {"group": "c.customer_state", "joins": "JOIN customers c ON o.customer_id = c.customer_id",
              "cn": "州", "header": "州"},
    "city": {"group": "c.customer_city", "joins": "JOIN customers c ON o.customer_id = c.customer_id",
             "cn": "城市", "header": "城市"},
    "category": {"group": "COALESCE(t.product_category_name_english, p.product_category_name)",
                 "joins": "JOIN products p ON i.product_id = p.product_id LEFT JOIN cat_tr t ON p.product_category_name = t.product_category_name",
                 "cn": "品类", "header": "品类"},
    "seller_state": {"group": "s.seller_state", "joins": "JOIN sellers s ON i.seller_id = s.seller_id",
                     "cn": "卖家州", "header": "卖家州"},
    "payment_type": {"group": "p.payment_type", "joins": "JOIN payments p ON o.order_id = p.order_id",
                     "cn": "支付方式", "header": "支付方式"},
    "review_score": {"group": "r.review_score", "joins": "JOIN reviews r ON o.order_id = r.order_id",
                     "cn": "评价分", "header": "评分"},
    "month": {"group": "strftime(o.order_purchase_timestamp, '%Y-%m')", "joins": "",
              "cn": "月份", "header": "月份"},
}

# 指标 → 允许的维度白名单（保证 join 语义正确：category/seller_state 需要 items 表，
# payment_type/review_score 会让明细指标因分期/多条评价而重复计数，故只配订单级指标）
ALLOWED_DIMS = {
    "revenue": ["state", "city", "category", "seller_state", "month"],
    "order_count": ["state", "city", "payment_type", "review_score", "month"],
    "avg_order_value": ["state", "city", "category", "seller_state", "month"],
    "units_sold": ["state", "city", "category", "seller_state", "month"],
    "unique_customers": ["state", "city", "payment_type", "review_score", "month"],
    "avg_review": ["state", "city", "month"],
    "avg_freight": ["state", "city", "category", "seller_state", "month"],
}

# 每个指标 × 维度的问法模板（{dim} 占位）
Q_TMPL = {
    "revenue": [
        "各{dim}的销售额怎么样？", "哪个{dim}的销售额最高？", "按{dim}看销售金额排名。",
        "{dim}维度的营收分布如何？", "帮我看看{dim}的销售情况。", "哪个{dim}营收最高，排个名。",
        "各{dim}分别卖了多少钱？",
    ],
    "order_count": [
        "各{dim}的订单量怎么样？", "哪个{dim}订单最多？", "按{dim}统计订单数。",
        "各{dim}分别有多少订单？", "哪个{dim}下单最频繁？", "看下{dim}维度的订单量分布。",
    ],
    "avg_order_value": [
        "各{dim}的客单价怎么样？", "哪个{dim}客单价最高？", "按{dim}看客单价差异。",
        "哪个{dim}的平均订单金额最高？", "各{dim}的客单价分别是多少？", "比较一下{dim}的客单价。",
    ],
    "units_sold": [
        "各{dim}的销量怎么样？", "哪个{dim}卖得最多？", "按{dim}统计商品销量。",
        "各{dim}分别卖了多少件？", "哪个{dim}销量最高？", "看下{dim}的销量排名。",
    ],
    "unique_customers": [
        "各{dim}的买家数怎么样？", "哪个{dim}客户最多？", "按{dim}统计独立买家。",
        "各{dim}分别有多少买家？", "哪个{dim}的客户规模最大？", "看下{dim}的独立买家数。",
    ],
    "avg_review": [
        "各{dim}的评价怎么样？", "哪个{dim}评分最高？", "按{dim}看客户满意度。",
        "哪个{dim}的评分最低？", "各{dim}的平均评分是多少？", "比较{dim}的客户评价。",
    ],
    "avg_freight": [
        "各{dim}的运费怎么样？", "哪个{dim}运费最高？", "按{dim}统计平均运费。",
        "各{dim}的平均运费是多少？", "哪个{dim}运费成本最高？", "看下{dim}的运费情况。",
    ],
}


def run(dim_key, metric_key, limit):
    d = DIM_DEF[dim_key]
    m = METRIC_DEF[metric_key]
    joins = m["joins"] + " " + d["joins"]
    sql = (
        f"SELECT {d['group']} AS name, {m['agg']} AS val "
        f"{joins} GROUP BY {d['group']} ORDER BY val DESC LIMIT {limit}"
    )
    return con.execute(sql).fetchall()


def build_answer(dim_key, metric_key, rows, full_total=None):
    """模板化生成结论先行的答案。rows = [(name, val), ...]"""
    d = DIM_DEF[dim_key]
    m = METRIC_DEF[metric_key]
    cn = m["cn"]
    unit = m["unit"]
    dim_cn = d["cn"]
    header = d["header"]

    if not rows:
        return None
    top1 = rows[0]
    val1 = f"{top1[1]:,.2f}" if m["is_float"] else f"{top1[1]:,}"
    conclusion = f"{cn}最高的{dim_cn}是「{top1[0]}」（{val1} {unit}）"
    if len(rows) > 1:
        top2 = rows[1]
        val2 = f"{top2[1]:,.2f}" if m["is_float"] else f"{top2[1]:,}"
        ratio = top1[1] / top2[1] if top2[1] else 0
        conclusion += f"，第二名「{top2[0]}」({val2} {unit})，前者约为其 {ratio:.1f} 倍"

    if len(rows) > 2:
        top3 = rows[2]
        val3 = f"{top3[1]:,.2f}" if m["is_float"] else f"{top3[1]:,}"
        conclusion += f"，第三名「{top3[0]}」({val3} {unit})"

    conclusion += "。"

    # 表
    table_rows = [[r[0], (round(r[1], 2) if m["is_float"] else r[1])] for r in rows]
    table = md_table([header, cn], table_rows)

    # 口径说明
    caliber = {
        "revenue": "销售额 = price + freight_value 求和，含运费",
        "order_count": "订单数按 order_id 去重",
        "avg_order_value": "客单价 = 总销售额 / 去重订单数",
        "units_sold": "销量 = 订单明细行数，每行一件",
        "unique_customers": "独立买家按 customer_id 去重",
        "avg_review": "平均分 = AVG(review_score)，无评价不计入分母",
        "avg_freight": "平均运费 = AVG(freight_value)",
    }[metric_key]

    answer = (
        f"{conclusion}\n\n{table}\n\n"
        f"口径：{caliber}；本结果按{dim_cn}分组，共 {len(rows)} 行"
        + (f"（展示已截断至前 {len(rows)} 行）" if full_total and full_total > len(rows) else "")
        + "。数据仅为查询结果，不代表因果结论。"
    )
    return answer


def main():
    samples = []
    seen = set()

    # ---- 维度 × 指标 × TopN ----
    for dim_key in DIM_DEF:
        for metric_key in METRIC_DEF:
            # 显式白名单控制 join 语义
            if dim_key not in ALLOWED_DIMS[metric_key]:
                continue

            for top_n in (3, 5, 10):
                rows = run(dim_key, metric_key, top_n)
                if len(rows) < 2:
                    continue
                answer = build_answer(dim_key, metric_key, rows)
                if answer is None:
                    continue
                result_json = json.dumps(
                    [{"name": r[0], "value": (round(r[1], 2) if METRIC_DEF[metric_key]["is_float"] else r[1])}
                     for r in rows], ensure_ascii=False
                )
                d_cn = DIM_DEF[dim_key]["cn"]
                for qt in Q_TMPL[metric_key]:
                    q = qt.format(dim=d_cn)
                    key = (q, top_n)
                    if key in seen:
                        continue
                    seen.add(key)
                    samples.append({
                        "system": SYSTEM_TMPL + f"\n\n查询结果（前 {top_n} 行）：\n{result_json}",
                        "conversations": [
                            {"from": "human", "value": q},
                            {"from": "gpt", "value": answer},
                        ],
                    })

    out_path = os.path.join(OUT_DIR, "qa_data.jsonl")
    with open(out_path, "w", encoding="utf-8") as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    print(json.dumps({"qa_samples": len(samples), "out": out_path}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
