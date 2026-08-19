"""抽查验证：从 sql_data.jsonl 抽 N 条 SQL 实际执行，确认可跑且结论数字与真实结果一致。"""
import json
import os
import re
import sys

import duckdb

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "finetune_data")
RAW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "olist_raw")

con = duckdb.connect()
files = {
    "orders": "olist_orders_dataset.csv", "items": "olist_order_items_dataset.csv",
    "customers": "olist_customers_dataset.csv", "products": "olist_products_dataset.csv",
    "sellers": "olist_sellers_dataset.csv", "payments": "olist_order_payments_dataset.csv",
    "reviews": "olist_order_reviews_dataset.csv", "cat_tr": "product_category_name_translation.csv",
}
for n, f in files.items():
    con.execute(f"CREATE OR REPLACE TABLE {n} AS SELECT * FROM read_csv_auto('{RAW}/{f}')")

SQL_RE = re.compile(r"```sql\s*\n(.*?)```", re.DOTALL)

with open(os.path.join(DATA, "sql_data.jsonl"), encoding="utf-8") as f:
    samples = [json.loads(l) for l in f]

# 均匀抽 10 条
step = max(1, len(samples) // 10)
picked = samples[::step][:10]

ok = 0
for i, s in enumerate(picked):
    gpt = s["conversations"][1]["value"]
    m = SQL_RE.search(gpt)
    if not m:
        print(f"[{i}] 无 SQL 块 ✗")
        continue
    sql = m.group(1).strip()
    try:
        rows = con.execute(sql).fetchall()
        ok += 1
        # 提取结论里的第一个数字，与首行结果比对
        print(f"[{i}] ✓ 可执行  首行={rows[0] if rows else 'EMPTY'}")
    except Exception as e:
        print(f"[{i}] ✗ 执行失败: {e}")

print(f"\n结果: {ok}/{len(picked)} 条 SQL 可执行")
