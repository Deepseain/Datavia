"""解压 Olist zip，提取 9 张 CSV 到 data/olist_raw/，并打印每张表的行数 + 列头。"""
import csv
import os
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "data")
ZIP_PATH = os.path.join(DATA, "olist.zip")
OUT = os.path.join(DATA, "olist_raw")

# zip 内部 CSV 位于 Resources/ 下（仓库里有 3 份重复，取根级 Resources/ 那一份即可）
PREFIX = "Olist-Brazilian-E-commerce-dataset-main/Resources/"

os.makedirs(OUT, exist_ok=True)

with zipfile.ZipFile(ZIP_PATH) as z:
    for info in z.infolist():
        if info.filename.startswith(PREFIX) and info.filename.lower().endswith(".csv"):
            name = os.path.basename(info.filename)
            dest = os.path.join(OUT, name)
            with z.open(info) as src, open(dest, "wb") as dst:
                dst.write(src.read())

print("=== 解压完成，逐表校验 ===")
total_rows = 0
for fn in sorted(os.listdir(OUT)):
    p = os.path.join(OUT, fn)
    with open(p, newline="", encoding="utf-8", errors="replace") as f:
        r = csv.reader(f)
        header = next(r)
        n = sum(1 for _ in r)
    total_rows += n
    size_mb = os.path.getsize(p) / 1024 / 1024
    print(f"{fn:45s} {n:>8,} rows  {size_mb:6.2f}MB")
    print(f"    cols: {header}")
print(f"\nTOTAL rows (明细): {total_rows:,}")
