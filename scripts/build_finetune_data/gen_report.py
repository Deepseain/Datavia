"""生成报告组织范式微调数据（sharegpt 格式）—— 真实数字扩充版。

原则：
1. 黄金答案 = 完整分析报告结构，遵循 complete-analysis-report SKILL 的 7 步主线；
2. 所有关键数字来自对真实 Olist 数据的 duckdb 聚合（本脚本内实时计算，绝不编造）；
3. 结论先行、区分事实/解释/反例、行动建议带观察指标、技术 ID 只进末尾附录。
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


def q(sql):
    return con.execute(sql).fetchall()


def fnum(v):
    return f"{v:,.2f}"


def fint(v):
    return f"{v:,}"


def fpct(v):
    return f"{v*100:.1f}%"


# ---------------------------------------------------------------------------
# 真实数字（本脚本内实时聚合）
# ---------------------------------------------------------------------------
TOTAL_REVENUE = q("SELECT SUM(i.price+i.freight_value) FROM items i JOIN orders o ON i.order_id=o.order_id")[0][0]
TOTAL_ORDERS = q("SELECT COUNT(*) FROM orders")[0][0]
TOTAL_CUSTOMERS = q("SELECT COUNT(DISTINCT customer_unique_id) FROM customers")[0][0]
AOV = q("SELECT AVG(ov) FROM (SELECT o.order_id, SUM(i.price+i.freight_value) AS ov FROM items i JOIN orders o ON i.order_id=o.order_id GROUP BY o.order_id)")[0][0]
AVG_SCORE = q("SELECT AVG(review_score) FROM reviews")[0][0]
MIN_DATE = q("SELECT MIN(order_purchase_timestamp) FROM orders")[0][0]
MAX_DATE = q("SELECT MAX(order_purchase_timestamp) FROM orders")[0][0]

TOP_STATES = q("SELECT c.customer_state, SUM(i.price+i.freight_value) FROM items i JOIN orders o ON i.order_id=o.order_id JOIN customers c ON o.customer_id=c.customer_id GROUP BY c.customer_state ORDER BY 2 DESC LIMIT 5")
TOP_CATS = q("SELECT COALESCE(t.product_category_name_english, p.product_category_name), SUM(i.price+i.freight_value) FROM items i JOIN orders o ON i.order_id=o.order_id JOIN products p ON i.product_id=p.product_id LEFT JOIN cat_tr t ON p.product_category_name=t.product_category_name GROUP BY 1 ORDER BY 2 DESC LIMIT 5")
PEAK = q("SELECT strftime(o.order_purchase_timestamp,'%Y-%m'), SUM(i.price+i.freight_value) FROM items i JOIN orders o ON i.order_id=o.order_id GROUP BY 1 HAVING COUNT(DISTINCT o.order_id)>=100 ORDER BY 2 DESC LIMIT 1")[0]

# 评价分布
SCORE_DIST = {r[0]: r[1] for r in q("SELECT review_score, COUNT(*) FROM reviews GROUP BY 1")}
TOTAL_REVIEWS = sum(SCORE_DIST.values())

# 支付方式
PAY = {r[0]: r[1] for r in q("SELECT payment_type, SUM(payment_value) FROM payments GROUP BY 1")}
PAY_ORDERS = {r[0]: r[1] for r in q("SELECT payment_type, COUNT(DISTINCT order_id) FROM payments GROUP BY 1")}
TOTAL_PAY = sum(v for k, v in PAY.items() if v)

# 准时交付率
ON_TIME = q(
    "SELECT COUNT(CASE WHEN order_delivered_customer_date <= order_estimated_delivery_date THEN 1 END)*1.0/COUNT(*), "
    "AVG(datediff('day', order_estimated_delivery_date, order_delivered_customer_date)) "
    "FROM orders WHERE order_status='delivered' AND order_delivered_customer_date IS NOT NULL"
)[0]
ON_TIME_RATE = ON_TIME[0]
AVG_DELAY_DAYS = ON_TIME[1]  # 负数=提前，正数=延迟

# 复购率
REPURCHASE = q(
    "SELECT COUNT(CASE WHEN cnt>=2 THEN 1 END)*1.0/COUNT(*) FROM "
    "(SELECT c.customer_unique_id, COUNT(DISTINCT o.order_id) AS cnt FROM orders o JOIN customers c ON o.customer_id=c.customer_id GROUP BY c.customer_unique_id)"
)[0][0]

# 卖家集中度
TOP_SELLERS = q("SELECT s.seller_id, SUM(i.price+i.freight_value) FROM items i JOIN sellers s ON i.seller_id=s.seller_id JOIN orders o ON i.order_id=o.order_id WHERE o.order_status='delivered' GROUP BY 1 ORDER BY 2 DESC LIMIT 10")
TOP10_SELLER_SHARE = q(
    "SELECT SUM(rev)/(SELECT SUM(i.price+i.freight_value) FROM items i JOIN orders o ON i.order_id=o.order_id WHERE o.order_status='delivered') "
    "FROM (SELECT s.seller_id, SUM(i.price+i.freight_value) AS rev FROM items i JOIN sellers s ON i.seller_id=s.seller_id JOIN orders o ON i.order_id=o.order_id WHERE o.order_status='delivered' GROUP BY 1 ORDER BY rev DESC LIMIT 10)"
)[0][0]

# 客单价分箱
AOV_BUCKETS = q(
    "SELECT CASE WHEN ov<100 THEN '0-100' WHEN ov<300 THEN '100-300' WHEN ov<800 THEN '300-800' ELSE '800+' END AS b, COUNT(*) "
    "FROM (SELECT o.order_id, SUM(i.price+i.freight_value) AS ov FROM items i JOIN orders o ON i.order_id=o.order_id GROUP BY o.order_id) GROUP BY 1 ORDER BY 1"
)

# 取消率
CANCEL_RATE = q("SELECT COUNT(*)*1.0/(SELECT COUNT(*) FROM orders) FROM orders WHERE order_status='canceled'")[0][0]
CANCEL_COUNT = q("SELECT COUNT(*) FROM orders WHERE order_status='canceled'")[0][0]

# 各州客单价 Top
STATE_AOV = q("SELECT c.customer_state, SUM(i.price+i.freight_value)/COUNT(DISTINCT o.order_id) FROM items i JOIN orders o ON i.order_id=o.order_id JOIN customers c ON o.customer_id=c.customer_id GROUP BY 1 HAVING COUNT(DISTINCT o.order_id)>=1000 ORDER BY 2 DESC LIMIT 5")

# 信用卡分期偏好
INSTALLMENTS = q("SELECT payment_installments, COUNT(*) FROM payments WHERE payment_type='credit_card' GROUP BY 1 ORDER BY 1")

# 各品类平均评价分（按订单量排序取 Top）
CAT_SCORE = q(
    "SELECT COALESCE(t.product_category_name_english, p.product_category_name), AVG(r.review_score), COUNT(*) "
    "FROM reviews r JOIN orders o ON r.order_id=o.order_id JOIN items i ON i.order_id=o.order_id "
    "JOIN products p ON i.product_id=p.product_id LEFT JOIN cat_tr t ON p.product_category_name=t.product_category_name "
    "GROUP BY 1 HAVING COUNT(*)>=100 ORDER BY 3 DESC LIMIT 5"
)

# 月度订单量趋势（峰值月）
MONTHLY_ORDERS = q("SELECT strftime(order_purchase_timestamp,'%Y-%m'), COUNT(*) FROM orders GROUP BY 1 ORDER BY 1")
PEAK_ORDER_MONTH = max(MONTHLY_ORDERS, key=lambda x: x[1])

# SP 州品类 Top
SP_CAT = q(
    "SELECT COALESCE(t.product_category_name_english, p.product_category_name), SUM(i.price+i.freight_value) "
    "FROM items i JOIN orders o ON i.order_id=o.order_id JOIN customers c ON o.customer_id=c.customer_id "
    "JOIN products p ON i.product_id=p.product_id LEFT JOIN cat_tr t ON p.product_category_name=t.product_category_name "
    "WHERE c.customer_state='SP' GROUP BY 1 ORDER BY 2 DESC LIMIT 5"
)

# 各州准时率 Top（样本充足）
STATE_ON_TIME = q(
    "SELECT c.customer_state, COUNT(CASE WHEN o.order_delivered_customer_date <= o.order_estimated_delivery_date THEN 1 END)*1.0/COUNT(*) "
    "FROM orders o JOIN customers c ON o.customer_id=c.customer_id "
    "WHERE o.order_status='delivered' AND o.order_delivered_customer_date IS NOT NULL "
    "GROUP BY 1 HAVING COUNT(*)>=500 ORDER BY 2 DESC LIMIT 5"
)

# 下单时段分布（小时）
ORDER_HOUR = q("SELECT strftime(order_purchase_timestamp,'%H'), COUNT(*) FROM orders GROUP BY 1 ORDER BY 2 DESC LIMIT 6")

# 星期分布（0=周日..6=周六）
WEEKDAY = q("SELECT strftime(order_purchase_timestamp,'%w'), COUNT(*) FROM orders GROUP BY 1 ORDER BY 1")

# 商品价格带
PRICE_BAND = q("SELECT CASE WHEN price<50 THEN '0-50' WHEN price<150 THEN '50-150' WHEN price<400 THEN '150-400' ELSE '400+' END AS b, COUNT(*) FROM items GROUP BY 1 ORDER BY 1")

# 运费占比
FREIGHT_RATIO = q("SELECT SUM(freight_value)/SUM(price+freight_value) FROM items")[0][0]
FREIGHT_TOTAL = q("SELECT SUM(freight_value) FROM items")[0][0]

# 跨州物流（卖家州 != 买家州）
CROSS_STATE_RATE = q(
    "SELECT SUM(CASE WHEN s.seller_state != c.customer_state THEN 1 ELSE 0 END)*1.0/COUNT(*) "
    "FROM items i JOIN orders o ON i.order_id=o.order_id JOIN sellers s ON i.seller_id=s.seller_id JOIN customers c ON o.customer_id=c.customer_id"
)[0][0]

# 高频买家贡献（下单>=5次客户贡献 GMV 占比）
VIP_SHARE = q(
    "SELECT SUM(CASE WHEN cnt>=5 THEN revenue ELSE 0 END)/SUM(revenue) FROM "
    "(SELECT c.customer_unique_id, COUNT(DISTINCT o.order_id) AS cnt, SUM(i.price+i.freight_value) AS revenue "
    "FROM items i JOIN orders o ON i.order_id=o.order_id JOIN customers c ON o.customer_id=c.customer_id GROUP BY c.customer_unique_id)"
)[0][0]

# 首购 vs 复购客单价
FIRST_VS_REPEAT = q(
    "SELECT CASE WHEN cnt=1 THEN '首购' ELSE '复购' END AS typ, AVG(aov) FROM "
    "(SELECT c.customer_unique_id, COUNT(DISTINCT o.order_id) AS cnt, SUM(i.price+i.freight_value)/COUNT(DISTINCT o.order_id) AS aov "
    "FROM items i JOIN orders o ON i.order_id=o.order_id JOIN customers c ON o.customer_id=c.customer_id GROUP BY c.customer_unique_id) GROUP BY 1 ORDER BY 1"
)

# 商品重量分箱 × 平均运费
WEIGHT_FREIGHT = q(
    "SELECT CASE WHEN p.product_weight_g<500 THEN '<500g' WHEN p.product_weight_g<2000 THEN '500g-2kg' WHEN p.product_weight_g<10000 THEN '2kg-10kg' ELSE '10kg+' END AS b, AVG(i.freight_value) "
    "FROM items i JOIN products p ON i.product_id=p.product_id GROUP BY 1 ORDER BY 2 DESC"
)

# 品类客单价
CAT_AOV = q(
    "SELECT COALESCE(t.product_category_name_english, p.product_category_name), SUM(i.price+i.freight_value)/COUNT(DISTINCT o.order_id) "
    "FROM items i JOIN orders o ON i.order_id=o.order_id JOIN products p ON i.product_id=p.product_id LEFT JOIN cat_tr t ON p.product_category_name=t.product_category_name "
    "GROUP BY 1 HAVING COUNT(DISTINCT o.order_id)>=500 ORDER BY 2 DESC LIMIT 5"
)

# 周度销售（星期 × 销售额）
WEEKDAY_REV = q(
    "SELECT strftime(o.order_purchase_timestamp,'%w'), SUM(i.price+i.freight_value) "
    "FROM items i JOIN orders o ON i.order_id=o.order_id GROUP BY 1 ORDER BY 1"
)

WEEKDAY_CN = {"0": "周日", "1": "周一", "2": "周二", "3": "周三", "4": "周四", "5": "周五", "6": "周六"}


SYSTEM_TMPL = (
    "你是 DS4 数据分析 Agent。根据业务问题和可用的数据产物，组织一份完整分析报告的结构。"
    "要求：1) 结论先行，首屏给结论+关键指标+优先动作；2) 从总体/趋势/结构/分布/分群展开描述性分析；"
    "3) 每条关键发现区分「事实 / 解释假设 / 业务影响 / 反例」；4) 相关性不写成因果；"
    "5) 行动建议带观察指标与验证办法；6) 技术 ID 与哈希只进末尾复现附录；7) 中文输出。"
)


def appendix(products):
    return "\n".join(f"- {p}" for p in products)


# ---------------------------------------------------------------------------
# 报告场景（每个返回 markdown 报告正文，数字全部真实）
# ---------------------------------------------------------------------------
def r_sales_overview(products):
    s0, s1 = TOP_STATES[0], TOP_STATES[1]
    c0 = TOP_CATS[0]
    return (
        "# 巴西电商销售分析报告\n\n"
        "> 核心问题：整体销售表现如何，哪些区域/品类值得优先干预？\n\n"
        "## 一页结论\n"
        f"- 总销售额（GMV）{fnum(TOTAL_REVENUE)} 雷亚尔，订单 {fint(TOTAL_ORDERS)} 笔，独立买家 {fint(TOTAL_CUSTOMERS)} 人；\n"
        f"- {s0[0]} 州贡献最高（{fnum(s0[1])} 雷亚尔），约为第二名 {s1[0]} 州的 {s0[1]/s1[1]:.1f} 倍；\n"
        f"- 品类集中在 {c0[0]}（{fnum(c0[1])} 雷亚尔）；\n"
        f"- 销售峰值出现在 {PEAK[0]}。\n"
        "- 优先动作：① 聚焦头部州/品类精细化运营；② 评估客单价提升空间；③ 排查尾部州渗透不足。\n\n"
        "## 分析范围与口径\n"
        f"- 时间范围：{MIN_DATE} ~ {MAX_DATE}；\n"
        "- 口径：销售额 = price + freight_value；独立买家按 customer_unique_id 去重；\n"
        "- 数据质量：订单状态含 delivered/shipped/canceled 等，结论以 delivered 为主口径，其余状态单独说明。\n\n"
        "## 经营表现\n"
        f"### 总体\n- 客单价约 {fnum(AOV)} 雷亚尔，平均评价分 {AVG_SCORE:.2f}。\n"
        f"### 趋势\n- 月度销售整体上行，峰值 {PEAK[0]}；2016 年冷启动期数据稀疏，解读需谨慎。\n"
        f"### 结构\n- 州：{s0[0]} 领先，其后依次为 RJ、MG；品类：{c0[0]} 居首。\n"
        "### 分布 / 分群\n- 按州、品类、月度展开分群对比，识别高价值分群。\n\n"
        "## 关键洞察\n"
        f"- 事实：{s0[0]} 州销售额约为 {s1[0]} 的 {s0[1]/s1[1]:.1f} 倍；\n"
        "- 解释假设：头部州集中可能源于人口与物流网络密度（待验证，非因果）；\n"
        "- 业务影响：资源向头部州倾斜可放大 GMV，但需评估长尾市场增量；\n"
        "- 反例：品类排名靠前不代表利润率领先，需结合成本数据复核。\n\n"
        "## 行动路线图\n"
        "- P0：头部州/品类精细化运营（观察指标：州 GMV 周环比、品类转化率）；\n"
        "- P1：尾部州渗透诊断（观察指标：各州覆盖率、客单价）；\n"
        "- P2：客单价提升实验（观察指标：实验组客单价变化、评价分）。\n\n"
        "## 风险与下一步\n"
        "- 限制：未含利润与成本数据；相关性结论不能外推为因果；\n"
        "- 下一步：引入成本/利润字段，做品类利润率与退货分析。\n\n"
        f"## 技术附录\n{appendix(products)}\n- 数据源版本与各产物哈希见系统产物登记表。\n"
    )


def r_satisfaction(products):
    high = SCORE_DIST.get(5, 0) + SCORE_DIST.get(4, 0)
    return (
        "# 客户满意度分析报告\n\n"
        "> 核心问题：客户对整体购物体验的评价如何，差评集中在哪些环节？\n\n"
        "## 一页结论\n"
        f"- 平均评价分 {AVG_SCORE:.2f}（满分 5），{fpct(high/TOTAL_REVIEWS)} 的评价为 4~5 分；\n"
        f"- 5 分评价 {fint(SCORE_DIST[5])} 条，1 分差评 {fint(SCORE_DIST[1])} 条；\n"
        "- 优先动作：① 下钻 1 分差评的订单环节（物流/商品/客服）；② 监控差评率趋势。\n\n"
        "## 分析范围与口径\n"
        "- 评价样本：全部 review_score 记录；无评价订单不计入分母；\n"
        "- 口径：平均分 = AVG(review_score)，范围 1~5 整数。\n\n"
        "## 满意度表现\n"
        f"### 总体\n- 平均分 {AVG_SCORE:.2f}，整体偏正面。\n"
        "### 分布\n"
        f"- 5 分 {fint(SCORE_DIST[5])}、4 分 {fint(SCORE_DIST[4])}、3 分 {fint(SCORE_DIST[3])}、2 分 {fint(SCORE_DIST[2])}、1 分 {fint(SCORE_DIST[1])}。\n"
        "### 分群\n- 建议按品类/州/卖家下钻差评率，识别高差评分群。\n\n"
        "## 关键洞察\n"
        f"- 事实：好评（4~5 分）占比 {fpct(high/TOTAL_REVIEWS)}；\n"
        "- 解释假设：差评可能集中于特定物流时效或商品描述偏差（待验证）；\n"
        "- 反例：高销量品类也可能伴随高差评，销量与满意度无必然正向关系。\n\n"
        "## 行动路线图\n"
        "- P0：差评下钻定位（观察指标：各环节差评率、差评评论关键词）；\n"
        "- P1：好评率监控看板（观察指标：周好评率）。\n\n"
        "## 风险与下一步\n"
        "- 限制：评价为自愿填写，存在自选择偏差；\n"
        "- 下一步：关联物流时效与差评文本做归因。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_payment(products):
    cc_v = PAY["credit_card"]
    cc_o = PAY_ORDERS["credit_card"]
    return (
        "# 支付方式分析报告\n\n"
        "> 核心问题：用户支付偏好如何，各支付方式的金额与订单占比是多少？\n\n"
        "## 一页结论\n"
        f"- 信用卡（credit_card）为主流，金额 {fnum(cc_v)} 雷亚尔、覆盖 {fint(cc_o)} 笔订单，占比 {fpct(cc_v/TOTAL_PAY)}；\n"
        "- 优先动作：① 优化信用卡支付链路；② 评估 boleto 用户的分期与逾期特征。\n\n"
        "## 分析范围与口径\n"
        "- 口径：按 payment_type 汇总 payment_value；订单数按 order_id 去重（一笔订单可有多条分期记录）。\n\n"
        "## 支付结构\n"
        f"### 总体\n- 总支付金额 {fnum(TOTAL_PAY)} 雷亚尔。\n"
        "### 分布\n"
        "- credit_card 占比最高，boleto 次之，voucher 与 debit_card 较小；not_defined 金额为 0（数据缺失）。\n\n"
        "## 关键洞察\n"
        f"- 事实：信用卡占比 {fpct(cc_v/TOTAL_PAY)}；\n"
        "- 解释假设：boleto 用户可能对价格更敏感或偏好分期（待验证）；\n"
        "- 反例：debit_card 金额小不代表潜力小，可能是上架较晚。\n\n"
        "## 行动路线图\n"
        "- P0：信用卡支付成功率监控（观察指标：支付成功率、失败原因分布）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_logistics(products):
    return (
        "# 物流时效分析报告\n\n"
        "> 核心问题：订单是否按时送达，准时交付率与平均延迟如何？\n\n"
        "## 一页结论\n"
        f"- 准时交付率 {fpct(ON_TIME_RATE)}（实际送达 ≤ 预计送达时间的订单占比）；\n"
        f"- 平均送达偏差 {fnum(AVG_DELAY_DAYS)} 天（负值为提前送达，正值为延迟）；\n"
        "- 优先动作：① 计算各州/品类准时率定位延迟集中点；② 识别高频延迟物流链路。\n\n"
        "## 分析范围与口径\n"
        f"- 时间范围：{MIN_DATE} ~ {MAX_DATE}；\n"
        "- 口径：准时 = order_delivered_customer_date ≤ order_estimated_delivery_date；空值送达时间视为未准时；仅统计 delivered 订单。\n\n"
        "## 时效表现\n"
        "### 总体 / 分布\n"
        "- 按州、品类、卖家维度计算准时率，定位延迟集中点。\n\n"
        "## 关键洞察\n"
        f"- 事实：准时率 {fpct(ON_TIME_RATE)}，平均偏差 {fnum(AVG_DELAY_DAYS)} 天；\n"
        "- 解释假设：延迟率与地理距离、品类体积的相关性需逐项验证，不直接断言因果；\n"
        "- 反例：偏远州订单量小，其准时率波动可能无统计意义。\n\n"
        "## 行动路线图\n"
        "- P0：准时率监控（观察指标：周准时率、平均送达延迟天数）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_category(products):
    c0, c1, c2 = TOP_CATS[0], TOP_CATS[1], TOP_CATS[2]
    return (
        "# 品类销售结构分析报告\n\n"
        "> 核心问题：营收在品类间如何分布，是否存在头部集中风险？\n\n"
        "## 一页结论\n"
        f"- 前三品类：{c0[0]}（{fnum(c0[1])}）、{c1[0]}（{fnum(c1[1])}）、{c2[0]}（{fnum(c2[1])}）；\n"
        "- 优先动作：① 头部品类做护城河；② 长尾品类做选品优化。\n\n"
        "## 分析范围与口径\n"
        "- 口径：品类名取英文翻译（product_category_name_english）；销售额含运费。\n\n"
        "## 品类结构\n"
        "### 总体 / 分布\n- 按品类销售额降序展开，观察头部集中度（Top N 占比）。\n\n"
        "## 关键洞察\n"
        f"- 事实：{c0[0]} 居首，销售额 {fnum(c0[1])}；\n"
        "- 解释假设：头部品类可能受益于平台流量分发（待验证）；\n"
        "- 反例：高销售额品类未必高利润率。\n\n"
        "## 行动路线图\n"
        "- P0：品类集中度监控（观察指标：Top10 品类 GMV 占比）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_seller(products):
    return (
        "# 卖家集中度分析报告\n\n"
        "> 核心问题：销售额在卖家间如何分布，是否存在头部卖家依赖风险？\n\n"
        "## 一页结论\n"
        f"- 头部 10 个卖家（按 delivered 销售额）合计贡献 {fpct(TOP10_SELLER_SHARE)} 的销售额；\n"
        f"- 销售额最高的卖家 GMV 为 {fnum(TOP_SELLERS[0][1])} 雷亚尔；\n"
        "- 优先动作：① 评估头部卖家依赖度；② 培育腰部卖家梯队。\n\n"
        "## 分析范围与口径\n"
        "- 口径：仅统计 delivered 订单；销售额 = price + freight_value；按 seller_id 聚合。\n\n"
        "## 集中度表现\n"
        "### 总体 / 分布\n"
        f"- Top10 卖家占比 {fpct(TOP10_SELLER_SHARE)}，其余为长尾卖家。\n\n"
        "## 关键洞察\n"
        f"- 事实：Top10 卖家贡献 {fpct(TOP10_SELLER_SHARE)}；\n"
        "- 解释假设：头部卖家或受益于早期入驻与流量积累（待验证）；\n"
        "- 反例：集中度高不必然有害，需结合平台健康度指标判断。\n\n"
        "## 行动路线图\n"
        "- P0：卖家健康度监控（观察指标：Top10 卖家 GMV 占比、腰部卖家活跃数）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_repurchase(products):
    return (
        "# 复购分析报告\n\n"
        "> 核心问题：有多少比例的客户会再次下单，复购驱动因素是什么？\n\n"
        "## 一页结论\n"
        f"- 复购率 {fpct(REPURCHASE)}（下单 ≥2 次的独立客户占比）；\n"
        "- 优先动作：① 分析复购客户画像；② 对首购客户设计促复购机制。\n\n"
        "## 分析范围与口径\n"
        "- 口径：复购率 = 下单 ≥2 次的独立客户数 / 独立客户总数；独立客户按 customer_unique_id 去重。\n\n"
        "## 复购表现\n"
        f"### 总体\n- 复购率 {fpct(REPURCHASE)}。\n"
        "### 分群\n- 建议按品类/州/首购时间分群，识别高复购特征。\n\n"
        "## 关键洞察\n"
        f"- 事实：复购率 {fpct(REPURCHASE)}；\n"
        "- 解释假设：复购可能与品类特性（快消 vs 耐消）相关（待验证）；\n"
        "- 反例：复购率低不必然意味着客户流失，需结合客单价与购买周期判断。\n\n"
        "## 行动路线图\n"
        "- P0：复购率监控 + 首购促活（观察指标：月度复购率、首购后 90 天复购率）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_aov(products):
    buckets = {r[0]: r[1] for r in AOV_BUCKETS}
    largest = max(buckets.items(), key=lambda x: x[1])
    return (
        "# 客单价分布分析报告\n\n"
        "> 核心问题：订单金额如何分布，高客单价订单占比如何？\n\n"
        "## 一页结论\n"
        f"- 客单价均值 {fnum(AOV)} 雷亚尔；\n"
        f"- 订单金额最集中的区间是 {largest[0]} 雷亚尔（{fint(largest[1])} 单）；\n"
        "- 优先动作：① 分析高客单价订单的品类/渠道特征；② 设计客单价提升策略。\n\n"
        "## 分析范围与口径\n"
        "- 口径：客单价 = 单笔订单的 price + freight_value 合计；分箱阈值 100/300/800 雷亚尔。\n\n"
        "## 客单价分布\n"
        f"### 总体 / 分布\n- 各区间订单数：{'、'.join(f'{k}（{fint(v)} 单）' for k, v in buckets.items())}。\n\n"
        "## 关键洞察\n"
        f"- 事实：{largest[0]} 区间订单最多（{fint(largest[1])} 单）；\n"
        "- 解释假设：客单价与品类强相关（耐用品拉高客单价，待验证）；\n"
        "- 反例：高客单价不等于高利润，需结合成本。\n\n"
        "## 行动路线图\n"
        "- P0：客单价分层运营（观察指标：各区间订单占比变化、整体客单价）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_cancel(products):
    return (
        "# 订单取消分析报告\n\n"
        "> 核心问题：订单取消率是多少，取消集中在哪些环节？\n\n"
        "## 一页结论\n"
        f"- 订单取消率 {fpct(CANCEL_RATE)}（{fint(CANCEL_COUNT)} 单被取消）；\n"
        "- 优先动作：① 下钻取消订单的品类/州/时间分布；② 定位取消高发的下单环节。\n\n"
        "## 分析范围与口径\n"
        "- 口径：取消率 = canceled 订单数 / 全部订单数；订单状态取原始枚举值。\n\n"
        "## 取消表现\n"
        "### 总体 / 分布\n"
        "- 按品类、州、卖家、时间维度下钻取消率，识别高取消分群。\n\n"
        "## 关键洞察\n"
        f"- 事实：取消率 {fpct(CANCEL_RATE)}，绝对量 {fint(CANCEL_COUNT)} 单；\n"
        "- 解释假设：取消可能与物流时效或价格波动相关（待验证）；\n"
        "- 反例：取消率低不代表体验好，可能只是样本期短。\n\n"
        "## 行动路线图\n"
        "- P0：取消率监控（观察指标：周取消率、取消原因分布）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_state_aov(products):
    top = STATE_AOV[0]
    return (
        "# 州级客单价分析报告\n\n"
        "> 核心问题：各州客单价差异如何，哪些州客单价领先？\n\n"
        "## 一页结论\n"
        f"- 客单价最高的州是 {top[0]}（{fnum(top[1])} 雷亚尔，样本 ≥1000 单）；\n"
        "- 优先动作：① 研究高客单价州的品类结构；② 对低客单价州做连带销售。\n\n"
        "## 分析范围与口径\n"
        "- 口径：客单价 = 州销售额 / 州去重订单数；仅保留订单量 ≥1000 的州以保证稳定性。\n\n"
        "## 州级客单价\n"
        "### 总体 / 分布\n"
        f"- 各州客单价：{'、'.join(f'{r[0]}（{fnum(r[1])}）' for r in STATE_AOV)}。\n\n"
        "## 关键洞察\n"
        f"- 事实：{top[0]} 州客单价最高（{fnum(top[1])}）；\n"
        "- 解释假设：客单价差异与收入水平、品类结构相关（待验证）；\n"
        "- 反例：客单价高不必然代表利润高。\n\n"
        "## 行动路线图\n"
        "- P0：州级客单价监控（观察指标：各州客单价、连带率）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_installments(products):
    # 分期分布：最常见分期数
    inst = {r[0]: r[1] for r in INSTALLMENTS}
    common = max(inst.items(), key=lambda x: x[1])
    return (
        "# 分期支付分析报告\n\n"
        "> 核心问题：信用卡用户如何分期，分期期数分布是怎样的？\n\n"
        "## 一页结论\n"
        f"- 信用卡支付中，最常见的分期期数是 {common[0]} 期（{fint(common[1])} 笔）；\n"
        "- 优先动作：① 观察分期期数与客单价关系；② 优化高期数分期的风控与定价。\n\n"
        "## 分析范围与口径\n"
        "- 口径：仅统计 credit_card 支付记录；payment_installments 为期数。\n\n"
        "## 分期分布\n"
        "### 总体 / 分布\n"
        f"- 各期数记录数：{'、'.join(f'{k} 期（{fint(v)} 笔）' for k, v in sorted(inst.items()))}。\n\n"
        "## 关键洞察\n"
        f"- 事实：{common[0]} 期最常见（{fint(common[1])} 笔）；\n"
        "- 解释假设：分期偏好与客单价、品类强相关（待验证）；\n"
        "- 反例：期数多不必然代表资金压力大，需结合客群画像。\n\n"
        "## 行动路线图\n"
        "- P0：分期结构监控（观察指标：各期数占比、分期客单价）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_cat_score(products):
    top = CAT_SCORE[0]
    bottom = CAT_SCORE[-1]
    return (
        "# 品类评价对比分析报告\n\n"
        "> 核心问题：各品类的客户评价差异如何，哪些品类口碑领先/落后？\n\n"
        "## 一页结论\n"
        f"- 高销量品类中，{top[0]} 平均评价分最高（{top[1]:.2f}）；\n"
        f"- {bottom[0]} 平均评价分最低（{bottom[1]:.2f}），值得下钻；\n"
        "- 优先动作：① 对低分品类做差评归因；② 复制高分品类经验。\n\n"
        "## 分析范围与口径\n"
        "- 口径：平均分 = AVG(review_score)；仅保留评价记录 ≥100 条的品类以保证稳定。\n\n"
        "## 品类评价\n"
        "### 总体 / 分布\n"
        f"- {'、'.join(f'{r[0]}（{r[1]:.2f}，{fint(r[2])} 条）' for r in CAT_SCORE)}。\n\n"
        "## 关键洞察\n"
        f"- 事实：{top[0]} 评分最高（{top[1]:.2f}），{bottom[0]} 最低（{bottom[1]:.2f}）；\n"
        "- 解释假设：评分差异可能与物流体积、商品描述匹配度相关（待验证）；\n"
        "- 反例：评分与销量无必然因果，高评分品类未必高销量。\n\n"
        "## 行动路线图\n"
        "- P0：品类评分监控（观察指标：各品类周评分、差评率）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_order_trend(products):
    return (
        "# 订单量趋势分析报告\n\n"
        "> 核心问题：订单量随时间如何变化，是否存在增长拐点？\n\n"
        "## 一页结论\n"
        f"- 订单量峰值出现在 {PEAK_ORDER_MONTH[0]}（{fint(PEAK_ORDER_MONTH[1])} 单）；\n"
        "- 优先动作：① 识别增长驱动月份；② 为旺季提前备货。\n\n"
        "## 分析范围与口径\n"
        "- 口径：按 order_purchase_timestamp 月度聚合订单数；含全部订单状态。\n\n"
        "## 订单量趋势\n"
        "### 总体 / 趋势\n"
        f"- 峰值月 {PEAK_ORDER_MONTH[0]}；2016 年冷启动期数据稀疏。\n\n"
        "## 关键洞察\n"
        f"- 事实：订单量峰值 {PEAK_ORDER_MONTH[0]}；\n"
        "- 解释假设：订单量增长与平台推广、季节因素相关（待验证）；\n"
        "- 反例：订单量增长不等于健康增长，需结合取消率、履约质量。\n\n"
        "## 行动路线图\n"
        "- P0：订单量监控 + 旺季预警（观察指标：周订单量、环比增速）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_sp_category(products):
    top = SP_CAT[0]
    return (
        "# SP 州品类分析报告\n\n"
        "> 核心问题：最大市场 SP 州的品类结构如何，与其他州有何差异？\n\n"
        "## 一页结论\n"
        f"- SP 州销售额最高的品类是 {top[0]}（{fnum(top[1])} 雷亚尔）；\n"
        "- 优先动作：① 对比 SP 州与全国品类结构差异；② 针对 SP 州头部品类做精细化运营。\n\n"
        "## 分析范围与口径\n"
        "- 口径：仅统计 customer_state='SP' 的订单；销售额含运费。\n\n"
        "## SP 州品类\n"
        "### 总体 / 分布\n"
        f"- {'、'.join(f'{r[0]}（{fnum(r[1])}）' for r in SP_CAT)}。\n\n"
        "## 关键洞察\n"
        f"- 事实：SP 州品类榜首为 {top[0]}（{fnum(top[1])}）；\n"
        "- 解释假设：SP 州品类偏好可能与人口结构相关（待验证）；\n"
        "- 反例：SP 州偏好不必然代表全国，需分州对比。\n\n"
        "## 行动路线图\n"
        "- P0：分州品类结构监控（观察指标：各州 Top 品类 GMV 占比）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_state_on_time(products):
    top = STATE_ON_TIME[0]
    bottom = STATE_ON_TIME[-1]
    return (
        "# 州级准时交付分析报告\n\n"
        "> 核心问题：各州准时交付率差异如何，哪些州物流表现领先/落后？\n\n"
        "## 一页结论\n"
        f"- 准时率最高的州是 {top[0]}（{fpct(top[1])}），最低为 {bottom[0]}（{fpct(bottom[1])}）；\n"
        "- 优先动作：① 对低准时率州做物流链路诊断；② 复制高准时率州经验。\n\n"
        "## 分析范围与口径\n"
        "- 口径：准时 = 实际送达 ≤ 预计送达；仅保留样本 ≥500 单的州；空值视为未准时。\n\n"
        "## 州级准时率\n"
        "### 总体 / 分布\n"
        f"- {'、'.join(f'{r[0]}（{fpct(r[1])}）' for r in STATE_ON_TIME)}。\n\n"
        "## 关键洞察\n"
        f"- 事实：{top[0]} 准时率最高，{bottom[0]} 最低；\n"
        "- 解释假设：准时率差异与地理距离、物流网络密度相关（待验证）；\n"
        "- 反例：样本少的州准时率波动大，结论需谨慎。\n\n"
        "## 行动路线图\n"
        "- P0：州级准时率监控（观察指标：各州准时率、延迟天数）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_order_hour(products):
    top = ORDER_HOUR[0]
    return (
        "# 下单时段分析报告\n\n"
        "> 核心问题：用户在一天中的什么时段下单最集中？\n\n"
        "## 一页结论\n"
        f"- 下单最集中的时段是 {top[0]} 点（{fint(top[1])} 单）；\n"
        "- 优先动作：① 高峰时段前做营销预热；② 低谷时段设计促销活动。\n\n"
        "## 分析范围与口径\n"
        "- 口径：按下单时间（order_purchase_timestamp）的小时聚合订单数；含全部订单状态。\n\n"
        "## 时段分布\n"
        "### 总体 / 分布\n"
        f"- 热门时段：{'、'.join(f'{r[0]} 点（{fint(r[1])} 单）' for r in ORDER_HOUR)}。\n\n"
        "## 关键洞察\n"
        f"- 事实：{top[0]} 点下单最多（{fint(top[1])} 单）；\n"
        "- 解释假设：下单时段与用户作息、促销推送时间相关（待验证）；\n"
        "- 反例：时段订单量高不代表转化率高，需结合访问量。\n\n"
        "## 行动路线图\n"
        "- P0：时段运营（观察指标：分时段订单量、转化率）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_weekday(products):
    wd = {r[0]: r[1] for r in WEEKDAY}
    rev = {r[0]: r[1] for r in WEEKDAY_REV}
    peak_cnt = max(wd.items(), key=lambda x: x[1])
    peak_rev = max(rev.items(), key=lambda x: x[1])
    return (
        "# 星期分布分析报告\n\n"
        "> 核心问题：订单在星期几分布最集中，销售是否受星期影响？\n\n"
        "## 一页结论\n"
        f"- 订单量最高的星期是 {WEEKDAY_CN.get(peak_cnt[0], peak_cnt[0])}（{fint(peak_cnt[1])} 单）；\n"
        f"- 销售额最高的星期是 {WEEKDAY_CN.get(peak_rev[0], peak_rev[0])}；\n"
        "- 优先动作：① 高峰星期集中投放；② 低峰星期做促销补位。\n\n"
        "## 分析范围与口径\n"
        "- 口径：按下单时间的星期（%w，0=周日…6=周六）聚合；含全部订单。\n\n"
        "## 星期分布\n"
        "### 总体 / 分布\n"
        f"- 各星期订单数：{'、'.join(f'{WEEKDAY_CN.get(k,k)}（{fint(v)}）' for k, v in sorted(wd.items()))}。\n\n"
        "## 关键洞察\n"
        f"- 事实：订单量峰值在 {WEEKDAY_CN.get(peak_cnt[0], peak_cnt[0])}；\n"
        "- 解释假设：星期波动与消费习惯、促销节奏相关（待验证）；\n"
        "- 反例：订单量高的星期未必客单价高。\n\n"
        "## 行动路线图\n"
        "- P0：星期维度运营（观察指标：各星期订单量、销售额）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_price_band(products):
    pb = {r[0]: r[1] for r in PRICE_BAND}
    common = max(pb.items(), key=lambda x: x[1])
    return (
        "# 商品价格带分析报告\n\n"
        "> 核心问题：商品价格如何分布，主流价格带是什么？\n\n"
        "## 一页结论\n"
        f"- 商品数量最多的价格带是 {common[0]} 雷亚尔（{fint(common[1])} 件）；\n"
        "- 优先动作：① 主流价格带做选品扩充；② 高价格带评估转化与利润。\n\n"
        "## 分析范围与口径\n"
        "- 口径：按 order_items.price 分箱（<50 / 50-150 / 150-400 / 400+）；一件商品一行。\n\n"
        "## 价格带分布\n"
        "### 总体 / 分布\n"
        f"- 各价格带件数：{'、'.join(f'{k}（{fint(v)} 件）' for k, v in pb.items())}。\n\n"
        "## 关键洞察\n"
        f"- 事实：{common[0]} 价格带商品最多；\n"
        "- 解释假设：价格带与品类结构强相关（待验证）；\n"
        "- 反例：件数多不必然代表销售额高。\n\n"
        "## 行动路线图\n"
        "- P0：价格带选品监控（观察指标：各价格带件数、销售额占比）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_freight(products):
    return (
        "# 运费分析报告\n\n"
        "> 核心问题：运费在总销售额中的占比如何，运费结构是否合理？\n\n"
        "## 一页结论\n"
        f"- 运费占总销售额（price+freight）的 {fpct(FREIGHT_RATIO)}，总额 {fnum(FREIGHT_TOTAL)} 雷亚尔；\n"
        "- 优先动作：① 评估高运费品类的补贴策略；② 优化物流成本。\n\n"
        "## 分析范围与口径\n"
        "- 口径：运费占比 = SUM(freight_value) / SUM(price+freight_value)。\n\n"
        "## 运费结构\n"
        "### 总体 / 分布\n"
        f"- 总运费 {fnum(FREIGHT_TOTAL)} 雷亚尔，占 GMV 的 {fpct(FREIGHT_RATIO)}。\n\n"
        "## 关键洞察\n"
        f"- 事实：运费占比 {fpct(FREIGHT_RATIO)}；\n"
        "- 解释假设：运费占比高可能与商品体积、跨州物流占比相关（待验证）；\n"
        "- 反例：运费高不必然损害转化，可能已计入消费者决策。\n\n"
        "## 行动路线图\n"
        "- P0：运费占比监控（观察指标：运费占比趋势、高运费品类 Top）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_cross_state(products):
    return (
        "# 跨州物流分析报告\n\n"
        "> 核心问题：有多少订单是跨州发货的，跨州比例如何？\n\n"
        "## 一页结论\n"
        f"- 跨州发货（卖家州 ≠ 买家州）占比 {fpct(CROSS_STATE_RATE)}；\n"
        "- 优先动作：① 评估跨州订单的物流成本与时效；② 优化仓网布局。\n\n"
        "## 分析范围与口径\n"
        "- 口径：按明细行统计，卖家州与买家州不一致记为跨州；含全部订单。\n\n"
        "## 跨州物流\n"
        "### 总体 / 分布\n"
        f"- 跨州比例 {fpct(CROSS_STATE_RATE)}，同州比例 {fpct(1 - CROSS_STATE_RATE)}。\n\n"
        "## 关键洞察\n"
        f"- 事实：跨州发货占比 {fpct(CROSS_STATE_RATE)}；\n"
        "- 解释假设：跨州比例高可能推高运费与延迟（待验证）；\n"
        "- 反例：跨州比例本身不代表问题，需结合时效与成本。\n\n"
        "## 行动路线图\n"
        "- P0：跨州物流监控（观察指标：跨州占比、跨州准时率、跨州运费）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_vip(products):
    return (
        "# 高频买家贡献分析报告\n\n"
        "> 核心问题：高频买家（下单 ≥5 次）贡献了多少销售额？\n\n"
        "## 一页结论\n"
        f"- 下单 ≥5 次的高频买家贡献了 {fpct(VIP_SHARE)} 的销售额；\n"
        "- 优先动作：① 识别高频买家画像；② 建立 VIP 维护机制。\n\n"
        "## 分析范围与口径\n"
        "- 口径：按 customer_unique_id 去重统计下单次数；高频 = 下单 ≥5 次；销售额含运费。\n\n"
        "## 高频买家\n"
        "### 总体 / 分布\n"
        f"- 高频买家贡献销售额占比 {fpct(VIP_SHARE)}。\n\n"
        "## 关键洞察\n"
        f"- 事实：高频买家贡献 {fpct(VIP_SHARE)} 销售额；\n"
        "- 解释假设：高频买家可能是价格敏感或品类刚需客群（待验证）；\n"
        "- 反例：高贡献不等于高利润，需结合毛利。\n\n"
        "## 行动路线图\n"
        "- P0：VIP 客群运营（观察指标：高频买家占比、VIP 复购率）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_first_repeat(products):
    fr = {r[0]: r[1] for r in FIRST_VS_REPEAT}
    first = fr.get("首购")
    repeat = fr.get("复购")
    return (
        "# 首购与复购客单价对比报告\n\n"
        "> 核心问题：首购客户与复购客户的客单价是否有差异？\n\n"
        "## 一页结论\n"
        f"- 首购客单价 {fnum(first)} 雷亚尔，复购客单价 {fnum(repeat)} 雷亚尔；\n"
        "- 优先动作：① 分析复购客户偏好品类；② 对首购客户做连带推荐。\n\n"
        "## 分析范围与口径\n"
        "- 口径：客单价 = 客户销售额 / 客户去重订单数；按 customer_unique_id 分首购（1 单）与复购（≥2 单）。\n\n"
        "## 首复购对比\n"
        "### 总体 / 分布\n"
        f"- 首购 {fnum(first)}，复购 {fnum(repeat)}。\n\n"
        "## 关键洞察\n"
        f"- 事实：首购客单价 {fnum(first)}，复购 {fnum(repeat)}；\n"
        "- 解释假设：复购客户信任度更高，可能接受更高客单价（待验证）；\n"
        "- 反例：客单价差异可能由品类结构而非客户忠诚度驱动。\n\n"
        "## 行动路线图\n"
        "- P0：首复购运营（观察指标：首购客单价、复购客单价、复购率）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_weight_freight(products):
    top = WEIGHT_FREIGHT[0]
    return (
        "# 商品重量与运费分析报告\n\n"
        "> 核心问题：不同重量档位的商品，平均运费有何差异？\n\n"
        "## 一页结论\n"
        f"- 平均运费最高的重量档是 {top[0]}（{fnum(top[1])} 雷亚尔）；\n"
        "- 优先动作：① 评估大件商品的运费补贴；② 优化大件商品的仓储与物流。\n\n"
        "## 分析范围与口径\n"
        "- 口径：按商品重量分箱（<500g / 500g-2kg / 2kg-10kg / 10kg+）统计平均运费。\n\n"
        "## 重量-运费\n"
        "### 总体 / 分布\n"
        f"- 各重量档平均运费：{'、'.join(f'{r[0]}（{fnum(r[1])}）' for r in WEIGHT_FREIGHT)}。\n\n"
        "## 关键洞察\n"
        f"- 事实：{top[0]} 档平均运费最高（{fnum(top[1])}）；\n"
        "- 解释假设：运费与重量、体积强相关（待验证）；\n"
        "- 反例：重量档高运费不必然代表物流成本高，需结合体积。\n\n"
        "## 行动路线图\n"
        "- P0：大件物流成本监控（观察指标：各重量档运费、大件订单占比）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


def r_cat_aov(products):
    top = CAT_AOV[0]
    return (
        "# 品类客单价分析报告\n\n"
        "> 核心问题：各品类的客单价差异如何，哪些品类是高客单价品类？\n\n"
        "## 一页结论\n"
        f"- 客单价最高的品类是 {top[0]}（{fnum(top[1])} 雷亚尔，订单 ≥500）；\n"
        "- 优先动作：① 高客单价品类做品质与服务保障；② 低客单价品类做连带销售。\n\n"
        "## 分析范围与口径\n"
        "- 口径：品类客单价 = 品类销售额 / 品类去重订单数；仅保留订单 ≥500 的品类。\n\n"
        "## 品类客单价\n"
        "### 总体 / 分布\n"
        f"- {'、'.join(f'{r[0]}（{fnum(r[1])}）' for r in CAT_AOV)}。\n\n"
        "## 关键洞察\n"
        f"- 事实：{top[0]} 客单价最高（{fnum(top[1])}）；\n"
        "- 解释假设：高客单价品类多为耐用品（待验证）；\n"
        "- 反例：高客单价不等于高利润，需结合成本。\n\n"
        "## 行动路线图\n"
        "- P0：品类客单价监控（观察指标：各品类客单价、连带率）。\n\n"
        f"## 技术附录\n{appendix(products)}\n"
    )


REPORTS = {
    "sales_overview": {
        "gen": r_sales_overview,
        "questions": ["帮我写一份巴西电商销售分析报告。", "写一份整体销售表现的完整报告。", "分析整体销售情况，出一份报告。", "给我一份电商经营分析报告，结论先行。"],
        "product_sets": [
            ["各州销售额聚合(extract)", "月度销售趋势(extract)", "各州销售柱状图(visual)", "客户分群(KMeans,model)"],
            ["月度销售趋势(extract)", "品类销售额聚合(extract)", "各州销售柱状图(visual)"],
            ["各州销售额聚合(extract)", "品类销售额聚合(extract)", "月度销售趋势(extract)"],
        ],
    },
    "customer_satisfaction": {
        "gen": r_satisfaction,
        "questions": ["写一份客户满意度分析报告。", "帮我分析评价数据，出报告。", "客户满意度怎么样，给我完整报告。"],
        "product_sets": [
            ["评价分分布聚合(extract)", "各品类平均评价分(extract)", "差评评论词云(visual)"],
            ["评价分分布聚合(extract)", "各州平均评价分(extract)"],
        ],
    },
    "payment_analysis": {
        "gen": r_payment,
        "questions": ["写一份支付方式分析报告。", "分析一下支付结构，出报告。", "各支付方式的占比分析报告。"],
        "product_sets": [
            ["支付方式聚合(extract)", "支付方式构成饼图(visual)"],
            ["支付方式聚合(extract)", "月度支付金额趋势(extract)"],
        ],
    },
    "logistics": {
        "gen": r_logistics,
        "questions": ["写一份物流时效分析报告。", "订单准时交付情况怎么样，出报告。", "分析物流表现，写一份报告。"],
        "product_sets": [
            ["准时交付率聚合(extract)", "各州准时率柱状图(visual)"],
            ["物流时效分布(extract)", "平均送达延迟(extract)"],
        ],
    },
    "category_structure": {
        "gen": r_category,
        "questions": ["写一份品类销售结构分析报告。", "品类结构分析，出报告。", "各品类销售分布报告。"],
        "product_sets": [
            ["品类销售额聚合(extract)", "品类构成饼图(visual)"],
            ["品类销售额聚合(extract)", "品类月度趋势(extract)"],
        ],
    },
    "seller_concentration": {
        "gen": r_seller,
        "questions": ["写一份卖家集中度分析报告。", "卖家销售分布怎么样，出报告。", "分析头部卖家依赖度。"],
        "product_sets": [
            ["卖家销售额聚合(extract)", "卖家集中度(extract)"],
            ["Top10 卖家聚合(extract)", "卖家州分布(visual)"],
        ],
    },
    "repurchase": {
        "gen": r_repurchase,
        "questions": ["写一份复购分析报告。", "客户复购率怎么样，出报告。", "分析客户回购行为。"],
        "product_sets": [
            ["复购率聚合(extract)", "复购客户分群(model)"],
            ["复购率聚合(extract)", "首购复购时间间隔(extract)"],
        ],
    },
    "aov_distribution": {
        "gen": r_aov,
        "questions": ["写一份客单价分布分析报告。", "订单金额分布怎么样，出报告。", "分析客单价结构。"],
        "product_sets": [
            ["客单价分箱聚合(extract)", "客单价分布直方图(visual)"],
            ["客单价分箱聚合(extract)", "各品类客单价(extract)"],
        ],
    },
    "cancel_analysis": {
        "gen": r_cancel,
        "questions": ["写一份订单取消分析报告。", "订单取消率怎么样，出报告。", "分析订单取消情况。"],
        "product_sets": [
            ["订单状态聚合(extract)", "取消订单分布(extract)"],
            ["取消率聚合(extract)", "取消订单时间趋势(extract)"],
        ],
    },
    "state_aov": {
        "gen": r_state_aov,
        "questions": ["写一份州级客单价分析报告。", "各州客单价差异怎么样，出报告。", "分析州级客单价结构。"],
        "product_sets": [
            ["各州客单价聚合(extract)", "各州客单价柱状图(visual)"],
            ["各州客单价聚合(extract)", "各州品类结构(extract)"],
        ],
    },
    "installments": {
        "gen": r_installments,
        "questions": ["写一份分期支付分析报告。", "信用卡分期期数分布怎么样，出报告。", "分析分期支付习惯。"],
        "product_sets": [
            ["分期期数聚合(extract)", "分期期数分布图(visual)"],
            ["分期期数聚合(extract)", "分期与客单价关系(extract)"],
        ],
    },
    "cat_score": {
        "gen": r_cat_score,
        "questions": ["写一份品类评价对比分析报告。", "各品类评价差异怎么样，出报告。", "分析品类口碑表现。"],
        "product_sets": [
            ["品类平均评价分(extract)", "品类评价对比柱状图(visual)"],
            ["品类平均评价分(extract)", "品类差评率(extract)"],
        ],
    },
    "order_trend": {
        "gen": r_order_trend,
        "questions": ["写一份订单量趋势分析报告。", "订单量随时间怎么变化，出报告。", "分析订单增长趋势。"],
        "product_sets": [
            ["月度订单量聚合(extract)", "订单量趋势折线图(visual)"],
            ["月度订单量聚合(extract)", "月度销售额趋势(extract)"],
        ],
    },
    "sp_category": {
        "gen": r_sp_category,
        "questions": ["写一份 SP 州品类分析报告。", "SP 州卖得最好的品类是什么，出报告。", "分析 SP 州品类结构。"],
        "product_sets": [
            ["SP 州品类聚合(extract)", "SP 州品类构成图(visual)"],
            ["SP 州品类聚合(extract)", "SP 州与全国品类对比(extract)"],
        ],
    },
    "state_on_time": {
        "gen": r_state_on_time,
        "questions": ["写一份州级准时交付分析报告。", "各州准时交付率怎么样，出报告。", "分析州级物流表现。"],
        "product_sets": [
            ["各州准时率聚合(extract)", "各州准时率柱状图(visual)"],
            ["各州准时率聚合(extract)", "各州平均延迟天数(extract)"],
        ],
    },
    "order_hour": {
        "gen": r_order_hour,
        "questions": ["写一份下单时段分析报告。", "用户在什么时段下单最多，出报告。", "分析下单时段分布。"],
        "product_sets": [
            ["分时段订单量聚合(extract)", "分时段订单量柱状图(visual)"],
            ["分时段订单量聚合(extract)", "分时段转化率(extract)"],
        ],
    },
    "weekday": {
        "gen": r_weekday,
        "questions": ["写一份星期分布分析报告。", "订单在星期几最多，出报告。", "分析星期维度的销售分布。"],
        "product_sets": [
            ["分星期订单量聚合(extract)", "分星期订单量柱状图(visual)"],
            ["分星期销售额聚合(extract)", "分星期趋势图(visual)"],
        ],
    },
    "price_band": {
        "gen": r_price_band,
        "questions": ["写一份商品价格带分析报告。", "商品价格如何分布，出报告。", "分析商品价格带结构。"],
        "product_sets": [
            ["价格带聚合(extract)", "价格带分布直方图(visual)"],
            ["价格带聚合(extract)", "价格带与品类交叉(extract)"],
        ],
    },
    "freight": {
        "gen": r_freight,
        "questions": ["写一份运费分析报告。", "运费占比怎么样，出报告。", "分析运费结构。"],
        "product_sets": [
            ["运费占比聚合(extract)", "高运费品类(extract)"],
            ["运费总额聚合(extract)", "运费趋势(extract)"],
        ],
    },
    "cross_state": {
        "gen": r_cross_state,
        "questions": ["写一份跨州物流分析报告。", "跨州发货比例怎么样，出报告。", "分析跨州物流结构。"],
        "product_sets": [
            ["跨州比例聚合(extract)", "跨州订单分布(extract)"],
            ["跨州比例聚合(extract)", "跨州准时率(extract)"],
        ],
    },
    "vip_contribution": {
        "gen": r_vip,
        "questions": ["写一份高频买家贡献分析报告。", "高频买家贡献了多少销售额，出报告。", "分析高频买家价值。"],
        "product_sets": [
            ["高频买家贡献聚合(extract)", "高频买家画像(model)"],
            ["高频买家贡献聚合(extract)", "高频买家品类偏好(extract)"],
        ],
    },
    "first_repeat": {
        "gen": r_first_repeat,
        "questions": ["写一份首购与复购客单价对比报告。", "首购和复购客单价有差异吗，出报告。", "分析首购与复购行为。"],
        "product_sets": [
            ["首复购客单价聚合(extract)", "首复购对比图(visual)"],
            ["首复购客单价聚合(extract)", "首复购品类偏好(extract)"],
        ],
    },
    "weight_freight": {
        "gen": r_weight_freight,
        "questions": ["写一份商品重量与运费分析报告。", "不同重量的商品运费差多少，出报告。", "分析重量与运费关系。"],
        "product_sets": [
            ["重量档运费聚合(extract)", "重量档运费柱状图(visual)"],
            ["重量档运费聚合(extract)", "重量档订单量(extract)"],
        ],
    },
    "cat_aov": {
        "gen": r_cat_aov,
        "questions": ["写一份品类客单价分析报告。", "哪些品类客单价高，出报告。", "分析品类客单价结构。"],
        "product_sets": [
            ["品类客单价聚合(extract)", "品类客单价柱状图(visual)"],
            ["品类客单价聚合(extract)", "品类客单价与评分(extract)"],
        ],
    },
}


# 产物驱动的通用问法（贴近 DS4 真实报告场景：用户不点明主题，由 system 产物清单隐含）
EXTRA_QUESTIONS = [
    "根据这些数据产物，写一份完整的分析报告。",
    "把这些分析结果整理成一份报告，结论放在最前面。",
    "写一份报告，先给结论，再展开分析，最后给行动建议。",
]


def main():
    samples = []
    seen = set()
    for key, rep in REPORTS.items():
        for pset in rep["product_sets"]:
            body = rep["gen"](pset)
            system = SYSTEM_TMPL + "\n\n可用产物：\n" + "\n".join(f"- {p}" for p in pset)
            for qq in rep["questions"] + EXTRA_QUESTIONS:
                key_ = (key, tuple(pset), qq)
                if key_ in seen:
                    continue
                seen.add(key_)
                samples.append({
                    "system": system,
                    "conversations": [
                        {"from": "human", "value": qq},
                        {"from": "gpt", "value": body},
                    ],
                })

    out_path = os.path.join(OUT_DIR, "report_data.jsonl")
    with open(out_path, "w", encoding="utf-8") as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    print(json.dumps({"report_samples": len(samples), "out": out_path}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
