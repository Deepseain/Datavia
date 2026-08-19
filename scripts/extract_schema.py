"""从 data/olist_raw/ 提取 9 张表的精确 schema：列名、推断类型、非空率、去重基数、样例值。

输出紧凑的可读文本，直接喂给方案文档的 schema 池。"""
import csv
import os
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "..", "data", "olist_raw")

SAMPLE = 200  # 前 N 行用于类型推断


def sniff(values):
    """推断列类型: timestamp / int / float / str"""
    non_empty = [v for v in values if v not in ("", "nan", "None", None)]
    if not non_empty:
        return "str(全空)"
    # 时间戳
    ts_hits = sum(
        1 for v in non_empty
        if ("-" in v and ":" in v and len(v) >= 16 and v[:4].isdigit())
    )
    if ts_hits / len(non_empty) >= 0.9:
        return "timestamp"
    # 整数
    if all(v.isdigit() for v in non_empty):
        return "int"
    # 浮点
    try:
        if all(float(v) == float(v) for v in non_empty):  # 不含 NaN
            has_dot = any("." in v for v in non_empty)
            return "float" if has_dot else "int"
    except ValueError:
        pass
    return "str"


for fn in sorted(os.listdir(RAW)):
    p = os.path.join(RAW, fn)
    with open(p, newline="", encoding="utf-8-sig", errors="replace") as f:
        r = csv.reader(f)
        header = next(r)
        rows = [row for row in r]
    n = len(rows)
    table = fn.replace("olist_", "").replace("_dataset.csv", "").replace(".csv", "")
    print(f"\n### {table}  ({fn})  rows={n:,}")
    for ci, col in enumerate(header):
        vals = [row[ci] for row in rows]
        sample_vals = vals[:SAMPLE]
        typ = sniff(sample_vals)
        non_null = sum(1 for v in vals if v not in ("", "nan", "None", None))
        null_pct = (1 - non_null / n) * 100 if n else 0
        # 去重基数（抽样）
        card = len(set(sample_vals))
        _seen = list(dict.fromkeys(v for v in sample_vals if v))
        examples = " | ".join(_seen[:3])
        print(f"  {col:32s} {typ:10s} null%={null_pct:5.1f} 抽样基数≈{card:>4}  例: {examples[:60]}")
