"""程序化生成 SQL 范式微调数据（sharegpt 格式）—— 扩充版。

扩充策略：
1. 基础组合（指标 × 维度 × 过滤 × 排序）生成"唯一 SQL"；
2. 每条唯一 SQL 配多种自然语言问法（问法多样性是 SFT 的核心学习点）；
3. 新增复杂 SQL 模板：TOP N 排名、HAVING 阈值、比率指标、同比/环比、CASE 分箱；
4. 每条 SQL 都在 duckdb 里真实执行验证，结论数字全部真实。
"""
import json
import os
import random

import duckdb
from sqlglot import parse_one, exp

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
RAW = os.path.join(ROOT, "data", "olist_raw")
OUT_DIR = os.path.join(ROOT, "finetune_data")
os.makedirs(OUT_DIR, exist_ok=True)

random.seed(42)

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

SCHEMA_TEXT = (
    "数据源 schema（Olist 巴西电商，只读）：\n"
    "- orders(order_id, customer_id, order_status, order_purchase_timestamp, order_approved_at, order_delivered_carrier_date, order_delivered_customer_date, order_estimated_delivery_date)\n"
    "- order_items(order_id, order_item_id, product_id, seller_id, shipping_limit_date, price, freight_value)\n"
    "- customers(customer_id, customer_unique_id, customer_zip_code_prefix, customer_city, customer_state)\n"
    "- products(product_id, product_category_name, product_weight_g, product_length_cm, product_height_cm, product_width_cm)\n"
    "- sellers(seller_id, seller_zip_code_prefix, seller_city, seller_state)\n"
    "- order_payments(order_id, payment_sequential, payment_type, payment_installments, payment_value)\n"
    "- order_reviews(review_id, order_id, review_score, review_comment_title, review_comment_message)\n"
    "- product_category_name_translation(product_category_name, product_category_name_english)\n"
    "外键：orders.customer_id→customers.customer_id；order_items.order_id→orders.order_id；"
    "order_items.product_id→products.product_id；order_items.seller_id→sellers.seller_id；"
    "order_payments.order_id→orders.order_id；order_reviews.order_id→orders.order_id。"
    "时间字段：orders.order_purchase_timestamp。状态枚举：delivered/shipped/canceled/unavailable/invoiced/processing。"
)

SYSTEM_TMPL = (
    "你是 DS4 数据分析 Agent。根据下面的数据 schema 和业务问题，生成一条只读 SQL，并先给出结论与口径说明。"
    "规则：1) 每张明细表先聚合到目标粒度再连接，避免一对多重复计算；2) 收入/订单数/比率明确去重键、分母和空值口径；"
    "3) 只输出单条 SELECT；4) 设置合理的时间范围、排序与展示上限；5) 回复先给可读结论，再给 SQL，再给口径说明与验证办法。\n\n"
    + SCHEMA_TEXT
)

# ---------------------------------------------------------------------------
# 指标
# ---------------------------------------------------------------------------
METRICS = {
    "revenue": {
        "agg": "SUM(i.price + i.freight_value)",
        "joins": "FROM items i JOIN orders o ON i.order_id = o.order_id",
        "caliber": "销售额 = SUM(price + freight_value)，即商品金额加运费",
        "dedup": "按订单明细行直接求和，一行对应一件商品，无需额外去重",
        "cn": "销售额",
    },
    "order_count": {
        "agg": "COUNT(DISTINCT o.order_id)",
        "joins": "FROM orders o",
        "caliber": "订单数 = 去重后的订单数量（COUNT DISTINCT order_id）",
        "dedup": "去重键为 order_id，避免多商品订单被重复计数",
        "cn": "订单数",
    },
    "avg_order_value": {
        "agg": "SUM(i.price + i.freight_value) / COUNT(DISTINCT o.order_id)",
        "joins": "FROM items i JOIN orders o ON i.order_id = o.order_id",
        "caliber": "客单价 = 总销售额 / 去重订单数",
        "dedup": "分母用去重 order_id，避免一对多重复计数",
        "cn": "客单价",
    },
    "units_sold": {
        "agg": "COUNT(*)",
        "joins": "FROM items i JOIN orders o ON i.order_id = o.order_id",
        "caliber": "销量 = 订单明细行数，每行一件商品",
        "dedup": "一行一件，直接 COUNT(*)",
        "cn": "销量(商品件数)",
    },
    "unique_customers": {
        "agg": "COUNT(DISTINCT o.customer_id)",
        "joins": "FROM orders o",
        "caliber": "独立买家数 = 去重 customer_id",
        "dedup": "去重键为 customer_id",
        "cn": "独立买家数",
    },
    "avg_review": {
        "agg": "AVG(r.review_score)",
        "joins": "FROM reviews r JOIN orders o ON r.order_id = o.order_id",
        "caliber": "平均评价分 = AVG(review_score)，范围 1~5",
        "dedup": "按评价记录求均值，无评价订单不计入分母",
        "cn": "平均评价分",
    },
    "avg_freight": {
        "agg": "AVG(i.freight_value)",
        "joins": "FROM items i JOIN orders o ON i.order_id = o.order_id",
        "caliber": "平均运费 = AVG(freight_value)",
        "dedup": "按明细行求均值",
        "cn": "平均运费",
    },
}

DIMENSIONS = {
    "state": {"group": "c.customer_state", "alias": "c.customer_state AS state",
              "joins": "JOIN customers c ON o.customer_id = c.customer_id", "label": "州(customer_state)"},
    "city": {"group": "c.customer_city", "alias": "c.customer_city AS city",
             "joins": "JOIN customers c ON o.customer_id = c.customer_id", "label": "城市(customer_city)"},
    "category": {"group": "COALESCE(t.product_category_name_english, p.product_category_name)",
                 "alias": "COALESCE(t.product_category_name_english, p.product_category_name) AS category",
                 "joins": "JOIN products p ON i.product_id = p.product_id LEFT JOIN cat_tr t ON p.product_category_name = t.product_category_name",
                 "label": "品类(product_category_name)"},
    "month": {"group": "strftime(o.order_purchase_timestamp, '%Y-%m')",
              "alias": "strftime(o.order_purchase_timestamp, '%Y-%m') AS month",
              "joins": "", "label": "下单月份"},
    "seller_state": {"group": "s.seller_state", "alias": "s.seller_state AS seller_state",
                     "joins": "JOIN sellers s ON i.seller_id = s.seller_id", "label": "卖家所在州(seller_state)"},
    "payment_type": {"group": "p.payment_type", "alias": "p.payment_type AS payment_type",
                     "joins": "JOIN payments p ON o.order_id = p.order_id", "label": "支付方式(payment_type)"},
    "review_score": {"group": "r.review_score", "alias": "r.review_score AS review_score",
                     "joins": "JOIN reviews r ON o.order_id = r.order_id", "label": "评价分(review_score)"},
}

FILTERS = {
    "all": {"where": "1=1", "desc": "全部数据"},
    "delivered_only": {"where": "o.order_status = 'delivered'", "desc": "仅已交付(delivered)订单"},
    "year_2017": {"where": "o.order_purchase_timestamp >= '2017-01-01' AND o.order_purchase_timestamp < '2018-01-01'",
                  "desc": "2017 年全年"},
    "year_2018": {"where": "o.order_purchase_timestamp >= '2018-01-01' AND o.order_purchase_timestamp < '2019-01-01'",
                  "desc": "2018 年全年"},
    "state_sp": {"where": "c.customer_state = 'SP'", "desc": "圣保罗州(SP)客户"},
    "state_rj": {"where": "c.customer_state = 'RJ'", "desc": "里约州(RJ)客户"},
    "h2_2017": {"where": "o.order_purchase_timestamp >= '2017-07-01' AND o.order_purchase_timestamp < '2018-01-01'",
                "desc": "2017 下半年"},
}

# ---------------------------------------------------------------------------
# 问法模板：每个 metric 一组自然语言问法，{dim} {filter} {order_cn} 为占位符
# ---------------------------------------------------------------------------
QUESTION_TEMPLATES = {
    "revenue": [
        "{filter}，按{dim}统计销售额，并按销售额{order_cn}排序。",
        "帮我算一下{dim}维度的销售额排名（{filter}），{order_cn}。",
        "各{dim}的营收（含运费）分别是多少？{order_cn}展示。",
        "哪个{dim}卖得最好？{filter}，给我销售额榜单。",
        "按{dim}汇总一下 GMV，{filter}，从{order_cn}排列。",
        "我想看{dim}的销售金额分布，{order_cn}。",
    ],
    "order_count": [
        "{filter}，各{dim}分别有多少订单？{order_cn}。",
        "按{dim}统计订单量（{filter}），{order_cn}。",
        "哪个{dim}下单最多？给我订单数排名。",
        "统计{dim}维度的订单数分布。",
    ],
    "avg_order_value": [
        "{filter}，各{dim}的客单价分别是多少？{order_cn}。",
        "按{dim}看客单价差异，{filter}。",
        "哪个{dim}的客单价最高？",
        "统计{dim}的平均订单金额。",
    ],
    "units_sold": [
        "{filter}，各{dim}卖了多少件商品？{order_cn}。",
        "按{dim}统计销量（件数），{filter}。",
        "哪个{dim}的商品销量最高？",
    ],
    "unique_customers": [
        "{filter}，各{dim}有多少独立买家？{order_cn}。",
        "按{dim}统计去重客户数（{filter}）。",
        "哪个{dim}的客户最多？",
    ],
    "avg_review": [
        "{filter}，各{dim}的平均评价分是多少？{order_cn}。",
        "按{dim}看客户满意度（平均评分）。",
        "哪个{dim}的评价分最低？",
        "统计{dim}维度的平均评分，找出表现差的。",
    ],
    "avg_freight": [
        "{filter}，各{dim}的平均运费是多少？{order_cn}。",
        "按{dim}统计平均运费。",
        "哪个{dim}的运费成本最高？",
    ],
}


# ---------------------------------------------------------------------------
# 指标 → 允许维度白名单（保证 join 语义正确，避免一对多重复计算）
# category/seller_state 需要 items 表；payment_type/review_score 会让明细级指标
# 因分期付款/多条评价而重复计数，故只配订单级去重指标。
# ---------------------------------------------------------------------------
ALLOWED_DIMS = {
    "revenue": ["state", "city", "category", "seller_state", "month"],
    "order_count": ["state", "city", "payment_type", "review_score", "month"],
    "avg_order_value": ["state", "city", "category", "seller_state", "month"],
    "units_sold": ["state", "city", "category", "seller_state", "month"],
    "unique_customers": ["state", "city", "payment_type", "review_score", "month"],
    "avg_review": ["state", "city", "month"],
    "avg_freight": ["state", "city", "category", "seller_state", "month"],
}


def build_sql(metric_key, dim_key, filter_key, order_key, limit):
    m = METRICS[metric_key]
    d = DIMENSIONS[dim_key]
    f = FILTERS[filter_key]
    joins = m["joins"] + " " + d["joins"]
    # 过滤条件引用 customers 时，若指标+维度都没 join customers，补上
    if filter_key in ("state_sp", "state_rj") and "customers c" not in joins:
        joins += " JOIN customers c ON o.customer_id = c.customer_id"
    where = f["where"]
    select_cols = f"{m['agg']} AS metric"
    if d["group"]:
        select_cols = f"{d['alias']}, {m['agg']} AS metric"
    group_clause = f"GROUP BY {d['group']}\n" if d["group"] else ""
    sql = (
        f"SELECT {select_cols}\n{joins}\nWHERE {where}\n{group_clause}"
        f"ORDER BY metric {order_key.upper()}\nLIMIT {limit}"
    )
    return sql


def build_answer(m, d, f, order_key, limit, rows, sql):
    metric_cn = m["cn"]
    dim_cn = d["label"]
    if not d["group"]:
        val = rows[0][0]
        val_str = f"{val:,.2f}" if isinstance(val, float) else f"{val:,}"
        conclusion = f"{f['desc']}下，{metric_cn}为 {val_str}。"
        table = ""
    else:
        top = rows[:10]
        leader = top[0]
        lead_val = f"{leader[1]:,.2f}" if isinstance(leader[1], float) else f"{leader[1]:,}"
        conclusion = (
            f"{f['desc']}下，{metric_cn}最高的{dim_cn}是「{leader[0]}」（{lead_val}）"
            + ("，其后依次为 " + "、".join(f"「{r[0]}」({r[1]:,.2f})" for r in top[1:4]) + "。" if len(top) > 1 else "。")
        )
        lines = [f"| {dim_cn} | {metric_cn} |", "|---|---:|"]
        for r in top:
            v = f"{r[1]:,.2f}" if isinstance(r[1], float) else f"{r[1]:,}"
            lines.append(f"| {r[0]} | {v} |")
        table = "\n".join(lines)
    answer = (
        f"{conclusion}\n"
        + (f"\n{table}\n" if table else "\n")
        + f"\nSQL:\n```sql\n{sql}\n```\n"
        + f"\n口径说明：{m['caliber']}；{m['dedup']}；分组维度为 {dim_cn if d['group'] else '整体（不分组）'}；"
        + f"过滤条件为「{f['desc']}」；排序按{metric_cn}{'降序' if order_key == 'desc' else '升序'}；展示上限 {limit} 行。"
        + "\n验证：分组结果求和应等于总量对账；可抽查边界日期与空值订单（如 order_status 非 delivered 的订单是否应纳入口径）。"
    )
    return answer


def is_readonly(sql):
    try:
        tree = parse_one(sql)
    except Exception:
        return False
    for node in tree.walk():
        if isinstance(node, (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter)):
            return False
    return True


# ---------------------------------------------------------------------------
# 复杂 SQL 模板（TOP N / HAVING / 比率 / 同比 / CASE 分箱）
# ---------------------------------------------------------------------------
def complex_queries():
    """返回 [(sql, question_list, caliber)]，每个都真实执行。"""
    out = []

    # 1. TOP N 州（显式 LIMIT 排名）
    sql = (
        "SELECT c.customer_state AS state, SUM(i.price + i.freight_value) AS revenue\n"
        "FROM items i JOIN orders o ON i.order_id = o.order_id JOIN customers c ON o.customer_id = c.customer_id\n"
        "WHERE o.order_status = 'delivered'\n"
        "GROUP BY c.customer_state\nORDER BY revenue DESC\nLIMIT 5"
    )
    out.append((sql, [
        "销售额最高的 5 个州是哪些？",
        "给我已交付订单里营收前五的州。",
        "TOP 5 州销售额榜单。",
    ], "销售额 = SUM(price+freight_value)，仅统计 delivered 订单；LIMIT 5 截取前五。"))

    # 2. HAVING 阈值：销售额超 50 万的州
    sql = (
        "SELECT c.customer_state AS state, SUM(i.price + i.freight_value) AS revenue\n"
        "FROM items i JOIN orders o ON i.order_id = o.order_id JOIN customers c ON o.customer_id = c.customer_id\n"
        "GROUP BY c.customer_state\nHAVING SUM(i.price + i.freight_value) > 500000\nORDER BY revenue DESC"
    )
    out.append((sql, [
        "销售额超过 50 万的州有哪些？",
        "找出营收大于 500000 的州，降序列出。",
    ], "用 HAVING 过滤聚合结果：销售额 > 500000；HAVING 用于聚合后过滤，区别于 WHERE。"))

    # 3. 比率指标：准时交付率（按时送达订单占比）
    sql = (
        "SELECT c.customer_state AS state,\n"
        "       COUNT(CASE WHEN o.order_delivered_customer_date <= o.order_estimated_delivery_date THEN 1 END) * 1.0 / COUNT(*) AS on_time_rate\n"
        "FROM orders o JOIN customers c ON o.customer_id = c.customer_id\n"
        "WHERE o.order_status = 'delivered'\nGROUP BY c.customer_state\nORDER BY on_time_rate DESC\nLIMIT 10"
    )
    out.append((sql, [
        "各州订单的准时交付率是多少？",
        "哪个州按时送达的比例最高？",
        "统计各州准时交付率，降序。",
    ], "准时交付率 = 实际送达时间 ≤ 预计送达时间的订单数 / 已交付订单总数；分子分母都要明确；空值送达时间视为未准时。"))

    # 4. 同比：2018 各月销售额 vs 2017 同月（自连接或条件聚合）
    sql = (
        "SELECT strftime(o.order_purchase_timestamp, '%m') AS month,\n"
        "       SUM(CASE WHEN o.order_purchase_timestamp >= '2017-01-01' AND o.order_purchase_timestamp < '2018-01-01' THEN i.price + i.freight_value END) AS revenue_2017,\n"
        "       SUM(CASE WHEN o.order_purchase_timestamp >= '2018-01-01' AND o.order_purchase_timestamp < '2019-01-01' THEN i.price + i.freight_value END) AS revenue_2018\n"
        "FROM items i JOIN orders o ON i.order_id = o.order_id\n"
        "GROUP BY strftime(o.order_purchase_timestamp, '%m')\nORDER BY month"
    )
    out.append((sql, [
        "对比 2017 和 2018 年每个月的销售额。",
        "各月销售额同比（2017 vs 2018）是多少？",
    ], "按月分组，用条件聚合（CASE WHEN）把 2017、2018 两个年份拆成两列，实现同比对比；月份用 %m 提取。"))

    # 5. CASE 分箱：按客单价区间分桶统计订单数
    sql = (
        "SELECT CASE \n"
        "           WHEN ov < 100 THEN '0-100'\n"
        "           WHEN ov < 300 THEN '100-300'\n"
        "           WHEN ov < 800 THEN '300-800'\n"
        "           ELSE '800+'\n"
        "       END AS value_bucket,\n"
        "       COUNT(*) AS order_cnt\n"
        "FROM (SELECT o.order_id, SUM(i.price + i.freight_value) AS ov\n"
        "      FROM items i JOIN orders o ON i.order_id = o.order_id GROUP BY o.order_id)\n"
        "GROUP BY value_bucket\nORDER BY order_cnt DESC"
    )
    out.append((sql, [
        "订单金额分布是什么样的？按区间统计订单数。",
        "把订单按金额分成几个桶，看每个桶有多少单。",
    ], "先按 order_id 聚合出每单金额，再用 CASE WHEN 分箱，最后按区间统计订单数；子查询先聚合避免一对多重复。"))

    # 6. 复购率：下单 ≥2 次的独立客户占比
    sql = (
        "SELECT COUNT(CASE WHEN order_cnt >= 2 THEN 1 END) * 1.0 / COUNT(*) AS repurchase_rate\n"
        "FROM (SELECT c.customer_unique_id, COUNT(DISTINCT o.order_id) AS order_cnt\n"
        "      FROM orders o JOIN customers c ON o.customer_id = c.customer_id\n"
        "      GROUP BY c.customer_unique_id)"
    )
    out.append((sql, [
        "复购率是多少？",
        "有多少比例的客户下了至少两单？",
    ], "复购率 = 下单 ≥2 次的独立客户数 / 独立客户总数；用 customer_unique_id 去重（同一客户多订单共享 unique id）。"))

    # 7. 支付方式构成 + 金额占比
    sql = (
        "SELECT p.payment_type, COUNT(DISTINCT p.order_id) AS order_cnt, SUM(p.payment_value) AS total_value\n"
        "FROM payments p\nGROUP BY p.payment_type\nORDER BY total_value DESC"
    )
    out.append((sql, [
        "各支付方式的使用情况和金额分别是多少？",
        "支付方式分布：信用卡、boleto、voucher 各占多少？",
    ], "按支付方式分组，统计订单数（去重 order_id）与支付总金额；一个订单可有多次分期支付记录。"))

    # 8. 评价分与销量的关系（散点数据准备）
    sql = (
        "SELECT p.product_category_name AS category, AVG(r.review_score) AS avg_score, COUNT(DISTINCT o.order_id) AS orders\n"
        "FROM reviews r JOIN orders o ON r.order_id = o.order_id\n"
        "JOIN items i ON i.order_id = o.order_id JOIN products p ON i.product_id = p.product_id\n"
        "GROUP BY p.product_category_name\nORDER BY orders DESC\nLIMIT 15"
    )
    out.append((sql, [
        "各品类的平均评价分和销量是多少？",
        "哪些品类评价高但卖得多？给我品类评分与订单数。",
    ], "品类 × 平均评分 × 订单数，用于观察评分与销量关系；join 时先注意 reviews 与 items 都可能一对多，按品类聚合后再对比。"))

    # 9. 卖家集中度：TOP 10 卖家销售额占比
    sql = (
        "SELECT s.seller_id, SUM(i.price + i.freight_value) AS revenue\n"
        "FROM items i JOIN sellers s ON i.seller_id = s.seller_id JOIN orders o ON i.order_id = o.order_id\n"
        "WHERE o.order_status = 'delivered'\nGROUP BY s.seller_id\nORDER BY revenue DESC\nLIMIT 10"
    )
    out.append((sql, [
        "销售额最高的 10 个卖家是谁？",
        "头部卖家榜单：按销售额排序前 10。",
    ], "按卖家聚合销售额（仅 delivered），取 TOP 10，用于评估卖家集中度。"))

    # 10. 周末 vs 工作日下单量（DAYOFWEEK）
    sql = (
        "SELECT CASE WHEN dayofweek(o.order_purchase_timestamp) IN (1, 7) THEN 'weekend' ELSE 'weekday' END AS day_type,\n"
        "       COUNT(*) AS order_cnt\n"
        "FROM orders o\nGROUP BY day_type\nORDER BY order_cnt DESC"
    )
    out.append((sql, [
        "周末和工作日的下单量分别是多少？",
        "用户更喜欢在周末还是工作日下单？",
    ], "用 dayofweek 判断周末（1=周日,7=周六），统计两类下单量；注意不同 SQL 方言 dayofweek 起始不同。"))

    return out


def fmt_val(v):
    if v is None:
        return "NULL"
    if isinstance(v, float):
        return f"{v:,.2f}"
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def main():
    samples = []
    LIMIT = 20

    # ---------- 基础组合 ----------
    seen_sql = set()
    for metric_key in METRICS:
        for dim_key in DIMENSIONS:
            for filter_key in FILTERS:
                for order_key in ["desc", "asc"]:
                    m = METRICS[metric_key]
                    d = DIMENSIONS[dim_key]
                    f = FILTERS[filter_key]
                    # 显式白名单控制 join 语义（避免一对多重复计算 / join 缺失）
                    if dim_key not in ALLOWED_DIMS[metric_key]:
                        continue

                    sql = build_sql(metric_key, dim_key, filter_key, order_key, LIMIT)
                    if not is_readonly(sql):
                        continue
                    try:
                        rows = con.execute(sql).fetchall()
                    except Exception:
                        continue
                    if not rows:
                        continue
                    if sql in seen_sql:
                        continue
                    seen_sql.add(sql)

                    # 每种问法模板取 1~2 条
                    tmpls = QUESTION_TEMPLATES[metric_key]
                    for t in tmpls:
                        q = t.format(dim=d["label"], filter=f["desc"],
                                     order_cn="从高到低" if order_key == "desc" else "从低到高")
                        answer = build_answer(m, d, f, order_key, LIMIT, rows, sql)
                        samples.append({
                            "system": SYSTEM_TMPL,
                            "conversations": [
                                {"from": "human", "value": q},
                                {"from": "gpt", "value": answer},
                            ],
                        })

    # ---------- 复杂查询 ----------
    for sql, questions, caliber in complex_queries():
        if not is_readonly(sql):
            continue
        try:
            rows = con.execute(sql).fetchall()
        except Exception:
            continue
        if not rows:
            continue
        # 生成结论
        if len(rows) == 1 and len(rows[0]) == 1:
            val = rows[0][0]
            val_str = f"{val:.2%}" if 0 <= val <= 1 and isinstance(val, float) and "rate" in sql else fmt_val(val)
            conclusion = f"计算结果为 {val_str}。"
            table = ""
        else:
            top = rows[:10]
            lines = ["| 结果 |", "|---|"]
            # 列名从 SQL 提取较复杂，这里用通用格式
            header_cols = [f"col{i}" for i in range(len(rows[0]))]
            lines = ["| " + " | ".join(header_cols) + " |", "|---" + "|---" * (len(header_cols) - 1) + "|"]
            for r in top:
                lines.append("| " + " | ".join(fmt_val(x) if not isinstance(x, str) else x for x in r) + " |")
            table = "\n".join(lines)
            conclusion = "查询结果如下（前 " + str(min(len(rows), 10)) + " 行）。"
        for q in questions:
            answer = (
                f"{conclusion}\n\n{table}\n\nSQL:\n```sql\n{sql}\n```\n"
                f"\n口径说明：{caliber}。\n验证：可对总量对账、抽查边界值（如空值、状态过滤是否正确）。"
            )
            samples.append({
                "system": SYSTEM_TMPL,
                "conversations": [
                    {"from": "human", "value": q},
                    {"from": "gpt", "value": answer},
                ],
            })

    # 去重（按 human 问句）
    seen_q = set()
    dedup = []
    for s in samples:
        q = s["conversations"][0]["value"]
        if q in seen_q:
            continue
        seen_q.add(q)
        dedup.append(s)

    out_path = os.path.join(OUT_DIR, "sql_data.jsonl")
    with open(out_path, "w", encoding="utf-8") as f:
        for s in dedup:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    print(json.dumps({"sql_samples": len(dedup), "out": out_path}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
