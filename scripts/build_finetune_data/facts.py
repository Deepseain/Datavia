"""对真实 Olist CSV 跑聚合，产出 facts.json —— 后续三类微调数据全部引用这里的真实数字。

原则：所有生成数据里的"结论数字"都来自本脚本的真实 SQL 结果，绝不编造。
"""
import json
import os

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
RAW = os.path.join(ROOT, "data", "olist_raw")
OUT = os.path.join(ROOT, "finetune_data", "facts.json")

os.makedirs(os.path.dirname(OUT), exist_ok=True)

con = duckdb.connect()

# 注册各表
con.execute(f"CREATE OR REPLACE VIEW orders AS SELECT * FROM read_csv_auto('{RAW}/olist_orders_dataset.csv')")
con.execute(f"CREATE OR REPLACE VIEW items AS SELECT * FROM read_csv_auto('{RAW}/olist_order_items_dataset.csv')")
con.execute(f"CREATE OR REPLACE VIEW customers AS SELECT * FROM read_csv_auto('{RAW}/olist_customers_dataset.csv')")
con.execute(f"CREATE OR REPLACE VIEW products AS SELECT * FROM read_csv_auto('{RAW}/olist_products_dataset.csv')")
con.execute(f"CREATE OR REPLACE VIEW sellers AS SELECT * FROM read_csv_auto('{RAW}/olist_sellers_dataset.csv')")
con.execute(f"CREATE OR REPLACE VIEW payments AS SELECT * FROM read_csv_auto('{RAW}/olist_order_payments_dataset.csv')")
con.execute(f"CREATE OR REPLACE VIEW reviews AS SELECT * FROM read_csv_auto('{RAW}/olist_order_reviews_dataset.csv')")
con.execute(f"CREATE OR REPLACE VIEW cat_tr AS SELECT * FROM read_csv_auto('{RAW}/product_category_name_translation.csv')")

facts = {}

def q(sql):
    return con.execute(sql).fetchall()

# ---- 总体 ----
facts["total_orders"] = q("SELECT COUNT(*) FROM orders")[0][0]
facts["total_customers_unique"] = q("SELECT COUNT(DISTINCT customer_unique_id) FROM customers")[0][0]
facts["total_revenue"] = q(
    "SELECT SUM(i.price + i.freight_value) FROM items i JOIN orders o ON i.order_id = o.order_id"
)[0][0]
facts["total_revenue_delivered"] = q(
    "SELECT SUM(i.price + i.freight_value) FROM items i JOIN orders o ON i.order_id = o.order_id WHERE o.order_status = 'delivered'"
)[0][0]
facts["avg_review_score"] = q("SELECT AVG(review_score) FROM reviews")[0][0]

# ---- 州维度 ----
facts["revenue_by_state"] = [
    {"state": r[0], "revenue": round(r[1], 2), "orders": r[2]}
    for r in q(
        "SELECT c.customer_state, SUM(i.price + i.freight_value), COUNT(DISTINCT o.order_id) "
        "FROM items i JOIN orders o ON i.order_id=o.order_id JOIN customers c ON o.customer_id=c.customer_id "
        "GROUP BY c.customer_state ORDER BY 2 DESC"
    )
]

# ---- 月度趋势 ----
facts["monthly_revenue"] = [
    {"month": r[0], "revenue": round(r[1], 2), "orders": r[2]}
    for r in q(
        "SELECT strftime(o.order_purchase_timestamp, '%Y-%m') AS m, SUM(i.price + i.freight_value), COUNT(DISTINCT o.order_id) "
        "FROM items i JOIN orders o ON i.order_id=o.order_id "
        "GROUP BY m ORDER BY m"
    )
]

# ---- 品类维度 ----
facts["revenue_by_category"] = [
    {"category": r[0], "revenue": round(r[1], 2), "orders": r[2]}
    for r in q(
        "SELECT COALESCE(t.product_category_name_english, p.product_category_name, 'unknown') AS cat, "
        "SUM(i.price + i.freight_value), COUNT(DISTINCT o.order_id) "
        "FROM items i JOIN orders o ON i.order_id=o.order_id "
        "JOIN products p ON i.product_id=p.product_id "
        "LEFT JOIN cat_tr t ON p.product_category_name=t.product_category_name "
        "GROUP BY cat ORDER BY 2 DESC"
    )
]

# ---- 支付方式 ----
facts["payment_type"] = [
    {"type": r[0], "value": round(r[1], 2), "orders": r[2]}
    for r in q(
        "SELECT payment_type, SUM(payment_value), COUNT(DISTINCT order_id) FROM payments GROUP BY payment_type ORDER BY 2 DESC"
    )
]

# ---- 评价分分布 ----
facts["review_score_dist"] = [
    {"score": r[0], "count": r[1]}
    for r in q("SELECT review_score, COUNT(*) FROM reviews GROUP BY review_score ORDER BY 1")
]

# ---- 订单状态 ----
facts["order_status"] = [
    {"status": r[0], "count": r[1]}
    for r in q("SELECT order_status, COUNT(*) FROM orders GROUP BY order_status ORDER BY 2 DESC")
]

# ---- 卖家 ----
facts["total_sellers"] = q("SELECT COUNT(*) FROM sellers")[0][0]
facts["sellers_by_state"] = [
    {"state": r[0], "count": r[1]}
    for r in q("SELECT seller_state, COUNT(*) FROM sellers GROUP BY seller_state ORDER BY 2 DESC")
]

# ---- 客单价/均价 ----
facts["avg_order_value"] = q(
    "SELECT AVG(ov) FROM (SELECT o.order_id, SUM(i.price + i.freight_value) AS ov FROM items i JOIN orders o ON i.order_id=o.order_id GROUP BY o.order_id)"
)[0][0]
facts["avg_freight"] = q("SELECT AVG(freight_value) FROM items")[0][0]
facts["avg_price"] = q("SELECT AVG(price) FROM items")[0][0]

# ---- 时间范围 ----
facts["min_purchase_date"] = q("SELECT MIN(order_purchase_timestamp) FROM orders")[0][0]
facts["max_purchase_date"] = q("SELECT MAX(order_purchase_timestamp) FROM orders")[0][0]

# 四舍五入方便展示
def rnd(v):
    if isinstance(v, float):
        return round(v, 2)
    return v

def _ser(v):
    """递归转 JSON 可序列化：datetime -> str"""
    import datetime as _dt
    if isinstance(v, _dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, _dt.date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, list):
        return [_ser(x) for x in v]
    if isinstance(v, dict):
        return {k: _ser(x) for k, x in v.items()}
    return rnd(v)

facts = _ser(facts)

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(facts, f, ensure_ascii=False, indent=2)

print(json.dumps({
    "total_orders": facts["total_orders"],
    "total_customers_unique": facts["total_customers_unique"],
    "total_revenue": facts["total_revenue"],
    "avg_review_score": facts["avg_review_score"],
    "avg_order_value": facts["avg_order_value"],
    "min_purchase_date": facts["min_purchase_date"],
    "max_purchase_date": facts["max_purchase_date"],
    "top_states": facts["revenue_by_state"][:5],
    "top_categories": facts["revenue_by_category"][:5],
    "payment_type": facts["payment_type"],
    "review_score_dist": facts["review_score_dist"],
    "order_status": facts["order_status"],
    "monthly_revenue_head": facts["monthly_revenue"][:3],
    "monthly_revenue_tail": facts["monthly_revenue"][-3:],
}, ensure_ascii=False, indent=2))
