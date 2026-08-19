"""质检 + 合并三类微调数据，输出 train.jsonl / eval.jsonl + 统计报告。

质检规则：
1. 每行合法 JSON，含 system 与 conversations（human/gpt 各 ≥1）；
2. SQL 类（gpt 内含 ```sql 块）：SQL 能被 sqlglot 解析、无写操作（INSERT/UPDATE/DELETE/DDL）；
3. 报告/回答类：gpt 含关键范式要素（结论先行、口径说明等）；
4. 输出统计：总样本、三类各多少、被丢弃数。
"""
import json
import os
import random
import re

from sqlglot import parse_one, exp

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DATA_DIR = os.path.join(ROOT, "finetune_data")

random.seed(42)

SQL_BLOCK = re.compile(r"```sql\s*\n(.*?)```", re.DOTALL)
WRITE_OPS = (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter)


def is_readonly_sql(sql):
    try:
        tree = parse_one(sql, dialect="duckdb")
    except Exception:
        return False
    for node in tree.walk():
        if isinstance(node, WRITE_OPS):
            return False
    return True


def validate_sample(sample):
    """返回 (ok, category, reason)"""
    if not isinstance(sample, dict):
        return False, "unknown", "非 dict"
    if not sample.get("system"):
        return False, "unknown", "缺 system"
    conv = sample.get("conversations")
    if not isinstance(conv, list) or len(conv) < 1:
        return False, "unknown", "缺 conversations"
    roles = [m.get("from") for m in conv]
    if "human" not in roles or "gpt" not in roles:
        return False, "unknown", "缺 human/gpt 角色"
    gpt = next((m.get("value", "") for m in conv if m.get("from") == "gpt"), "")

    # 分类
    if "```sql" in gpt:
        category = "sql"
        m = SQL_BLOCK.search(gpt)
        if not m:
            return False, category, "SQL 代码块未闭合"
        sql = m.group(1).strip()
        if not sql:
            return False, category, "SQL 为空"
        if not is_readonly_sql(sql):
            return False, category, "SQL 非法或含写操作"
        return True, category, ""
    elif gpt.strip().startswith("#"):
        category = "report"
        # 范式要素：结论（一页结论/结论）、口径（口径/范围）、行动（行动/建议）
        has_conclusion = any(k in gpt for k in ("结论", "核心问题", "一页"))
        has_caliber = any(k in gpt for k in ("口径", "范围", "分析范围"))
        has_action = any(k in gpt for k in ("行动", "建议", "优先动作"))
        missing = []
        if not has_conclusion:
            missing.append("结论先行")
        if not has_caliber:
            missing.append("口径说明")
        if not has_action:
            missing.append("行动建议")
        if missing:
            return False, category, "缺范式要素: " + ",".join(missing)
        return True, category, ""
    else:
        category = "qa"
        # 回答范式：结论先行（有结论句）、口径（口径）
        has_conclusion = bool(re.search(r"(最高|最低|最多|最少|为|约|占比|达到)", gpt))
        has_caliber = "口径" in gpt
        if not has_conclusion:
            return False, category, "缺结论先行"
        if not has_caliber:
            return False, category, "缺口径说明"
        return True, category, ""


def load_jsonl(path):
    samples = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            try:
                samples.append(json.loads(line))
            except json.JSONDecodeError as e:
                print(f"  [丢弃] {os.path.basename(path)}:{i+1} JSON 解析失败: {e}")
    return samples


def main():
    stats = {"sql": {"ok": 0, "drop": 0}, "qa": {"ok": 0, "drop": 0}, "report": {"ok": 0, "drop": 0}}
    drop_reasons = {}

    all_train = []

    for cat, fname in [("sql", "sql_data.jsonl"), ("qa", "qa_data.jsonl"), ("report", "report_data.jsonl")]:
        path = os.path.join(DATA_DIR, fname)
        if not os.path.exists(path):
            print(f"[跳过] {fname} 不存在")
            continue
        samples = load_jsonl(path)
        for s in samples:
            ok, category, reason = validate_sample(s)
            if ok:
                stats[cat]["ok"] += 1
                all_train.append({"category": cat, "sample": s})
            else:
                stats[cat]["drop"] += 1
                drop_reasons[reason] = drop_reasons.get(reason, 0) + 1

    # 打乱
    random.shuffle(all_train)

    # 写 train.jsonl
    train_path = os.path.join(DATA_DIR, "train.jsonl")
    with open(train_path, "w", encoding="utf-8") as f:
        for item in all_train:
            f.write(json.dumps(item["sample"], ensure_ascii=False) + "\n")

    # eval.jsonl：从各类抽 10%（至少 5 条/类）作为评测集
    eval_samples = []
    by_cat = {"sql": [], "qa": [], "report": []}
    for item in all_train:
        by_cat[item["category"]].append(item)
    for cat, items in by_cat.items():
        n_eval = max(5, int(len(items) * 0.1))
        n_eval = min(n_eval, len(items))
        eval_samples.extend(items[:n_eval])
    eval_path = os.path.join(DATA_DIR, "eval.jsonl")
    with open(eval_path, "w", encoding="utf-8") as f:
        for item in eval_samples:
            f.write(json.dumps(item["sample"], ensure_ascii=False) + "\n")

    # 统计
    total_train = len(all_train)
    total_eval = len(eval_samples)
    report = {
        "train": total_train,
        "eval": total_eval,
        "by_category": {c: {"ok": v["ok"], "drop": v["drop"]} for c, v in stats.items()},
        "drop_reasons": drop_reasons,
        "train_path": train_path,
        "eval_path": eval_path,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
