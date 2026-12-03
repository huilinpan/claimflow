"""容器启动时自动播种演示数据：只在报销单为空时执行。

Render 免费实例重启后磁盘是干净的，数据库会重建；没有数据时 /ui/ 打开是空列表，
演示效果很差。本脚本在应用启动前跑一次，保证每种场景都有可点的单据。

手动本地播种仍可用：python main.py seed-demo
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from claimflow import agent, storage  # noqa: E402

DEMO_SCENARIOS = [
    ("normal", "客户现场支持，市内交通费", "P001"),
    ("over_limit", "客户拜访住宿费", "P001"),
    ("missing_field", "发票信息不全，等待补充", "P001"),
    ("ambiguous", "发票抬头模糊，等待确认", "P001"),
    ("duplicate", "同一张发票重复提交", "P002"),
    ("verify_timeout", "税务平台超时，转人工核验", "P002"),
]


def main() -> int:
    storage.init_db()
    conn = storage.get_conn()
    try:
        claims = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
        if claims:
            print(f"[seed] 已有 {claims} 条报销单，跳过播种")
            return 0

        if conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 0:
            storage.generate_invoices(100)
            print("[seed] 已生成 100 张合成发票")

        created = []
        for scenario, reason, project in DEMO_SCENARIOS:
            invoice = storage.find_invoice(conn, scenario=scenario)
            if not invoice:
                print(f"[seed] 跳过 {scenario}：没有可用发票")
                continue
            claim, _ = storage.create_claim(conn, "u_emp", invoice, reason, project)
            agent.process_claim(conn, claim["id"], mode="rules")
            row = storage.fetch_claim(conn, claim["id"])
            created.append((claim["id"], scenario, row["status"]))

        print(f"[seed] 写入 {len(created)} 条演示报销单")
        for claim_id, scenario, status in created:
            print(f"  {claim_id}  {scenario:<14}{status}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
