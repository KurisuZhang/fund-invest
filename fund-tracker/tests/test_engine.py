"""Comprehensive unit tests for LIFO cost engine, liquidation cycles, Excel/OCR importers, and DB export."""

import io
import tempfile
import unittest
from pathlib import Path

import openpyxl

from backend import db, engine, importers


class TestFundCostEngine(unittest.TestCase):
    def test_multi_lot_lifo_example(self):
        """Day 0 base 10000@1.10; Day 1 buy 1000@0.90; Day 2 buy 500@0.92; Day 3 sell 1500@0.95."""
        txs = [
            {"id": 1, "tx_date": "2026-01-01", "tx_type": "买入", "amount": 11000.0, "shares": 10000.0, "nav": 1.10, "fee": 0, "is_active": 1},
            {"id": 2, "tx_date": "2026-01-02", "tx_type": "买入", "amount": 900.0, "shares": 1000.0, "nav": 0.90, "fee": 0, "is_active": 1},
            {"id": 3, "tx_date": "2026-01-03", "tx_type": "买入", "amount": 460.0, "shares": 500.0, "nav": 0.92, "fee": 0, "is_active": 1},
            {"id": 4, "tx_date": "2026-01-04", "tx_type": "卖出", "amount": 1425.0, "shares": 1500.0, "nav": 0.95, "fee": 0, "is_active": 1},
        ]
        res = engine.analyze_fund(txs, effective_nav=1.00, scope="current")
        m = res["metrics"]
        self.assertEqual(m["current_shares"], 10000.0)
        self.assertEqual(m["open_base_avg_cost"], 1.1000)
        self.assertEqual(m["lifo_realized_pnl"], 65.00)
        self.assertEqual(m["true_holding_cost"], 1.0935)
        self.assertEqual(len(m["t_rounds"]), 1)
        tr = m["t_rounds"][0]
        self.assertEqual(tr["leg_count"], 2)
        self.assertEqual(tr["legs"][0]["buy_date"], "2026-01-03")
        self.assertEqual(tr["legs"][0]["matched_shares"], 500.0)
        self.assertEqual(tr["legs"][1]["buy_date"], "2026-01-02")
        self.assertEqual(tr["legs"][1]["matched_shares"], 1000.0)

    def test_excel_import_and_export_roundtrip(self):
        """Importing a multi-sheet Excel ledger matches diluted cost & LIFO identity and exports validly."""
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "交易流水"
        ws.append(["交易日期", "交易类型", "成交金额(元)", "确认份额(份)", "确认净值", "手续费(元)"])
        ws.append(["2026-04-01", "买入", 10000.00, 9997.00, 1.0000, 3.00])
        ws.append(["2026-04-08", "买入", 5000.00, 5261.58, 0.9500, 1.50])
        ws.append(["2026-04-09", "卖出", 5366.81, 5261.58, 1.0200, 0.00])
        buf = io.BytesIO()
        wb.save(buf)

        records = importers.parse_excel_bytes(buf.getvalue(), "sample.xlsx")
        self.assertEqual(len(records), 3)

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "test.db"
            db.init_db(db_path)
            fund = db.create_fund(name="示例基金A", code="000001", latest_nav=0.9800, db_path=db_path)
            ins = db.bulk_insert_transactions(fund["id"], records, skip_duplicates=True, db_path=db_path)
            self.assertEqual(ins["inserted"], 3)

            # Deduplication check
            ins2 = db.bulk_insert_transactions(fund["id"], records, skip_duplicates=True, db_path=db_path)
            self.assertEqual(ins2["inserted"], 0)
            self.assertEqual(ins2["skipped"], 3)

            txs = db.list_transactions(fund["id"], db_path)
            an = engine.analyze_fund(txs, effective_nav=0.9800, scope="current")
            m = an["metrics"]
            self.assertAlmostEqual(m["current_shares"], 9997.00, places=2)
            self.assertAlmostEqual(m["lifo_realized_pnl"], 366.81, places=2)
            # Identity: (open_base_cost - lifo_realized_pnl) / shares == net_invested / shares
            self.assertAlmostEqual(
                (m["open_base_cost"] - m["lifo_realized_pnl"]) / m["current_shares"],
                m["true_holding_cost"],
                places=4,
            )

            fname, xbytes = db.export_fund_excel(fund["id"], scope="current", db_path=db_path)
            self.assertTrue(fname.endswith(".xlsx"))
            self.assertGreater(len(xbytes), 4000)

    def test_liquidation_cycles_and_partial_lot_split(self):
        """Full liquidation creates closed cycle; scope toggle switches current vs all-time diluted cost."""
        txs = [
            # Cycle 1: buy 1000 @ 1.0, sell 1000 @ 1.2 -> closed +200
            {"id": 1, "tx_date": "2025-03-01", "tx_type": "买入", "amount": 1000.0, "shares": 1000.0, "nav": 1.0, "fee": 0, "is_active": 1},
            {"id": 2, "tx_date": "2025-04-01", "tx_type": "卖出", "amount": 1200.0, "shares": 1000.0, "nav": 1.2, "fee": 0, "is_active": 1},
            # Cycle 2: buy 1000 @ 2.0, buy 1000 @ 1.8, sell 1500 @ 2.1 -> eats all 1000@1.8 + half of 1000@2.0
            {"id": 3, "tx_date": "2026-01-01", "tx_type": "买入", "amount": 2000.0, "shares": 1000.0, "nav": 2.0, "fee": 0, "is_active": 1},
            {"id": 4, "tx_date": "2026-01-10", "tx_type": "买入", "amount": 1800.0, "shares": 1000.0, "nav": 1.8, "fee": 0, "is_active": 1},
            {"id": 5, "tx_date": "2026-01-20", "tx_type": "卖出", "amount": 3150.0, "shares": 1500.0, "nav": 2.1, "fee": 0, "is_active": 1},
            # Cancelled order should be ignored
            {"id": 6, "tx_date": "2026-01-21", "tx_type": "卖出", "amount": 0.0, "shares": 500.0, "nav": 0.0, "fee": 0, "status": "交易已撤销", "is_active": 0},
        ]
        an_cur = engine.analyze_fund(txs, effective_nav=2.0, scope="current")
        an_all = engine.analyze_fund(txs, effective_nav=2.0, scope="all")

        self.assertEqual(an_cur["cycle_count"], 2)
        self.assertEqual(len(an_cur["closed_cycles"]), 1)
        self.assertEqual(an_cur["historical_closed_pnl"], 200.0)
        self.assertEqual(an_cur["inactive_tx_count"], 1)

        # Current cycle: buy 3800 - sell 3150 = net 650 / 500 shares = 1.3000
        self.assertAlmostEqual(an_cur["metrics"]["current_shares"], 500.0, places=2)
        self.assertAlmostEqual(an_cur["metrics"]["true_holding_cost"], 1.3000, places=4)
        self.assertAlmostEqual(an_cur["metrics"]["lifo_realized_pnl"], 350.0, places=2)
        self.assertEqual(an_cur["metrics"]["open_lots"][0]["is_partial"], True)

        # All-time combined: includes +200 from Cycle 1 -> net 450 / 500 shares = 0.9000
        self.assertAlmostEqual(an_all["metrics"]["true_holding_cost"], 0.9000, places=4)
        self.assertAlmostEqual(an_all["metrics"]["lifo_realized_pnl"], 550.0, places=2)

    def test_dividends_and_negative_cost(self):
        """Cash dividends reduce net invested; dividend reinvestment adds zero-cost shares; negative cost handled safely."""
        txs = [
            {"id": 1, "tx_date": "2026-01-01", "tx_type": "买入", "amount": 1000.0, "shares": 1000.0, "nav": 1.0, "fee": 0, "is_active": 1},
            {"id": 2, "tx_date": "2026-02-01", "tx_type": "现金分红", "amount": 100.0, "shares": 0.0, "nav": 0.0, "fee": 0, "is_active": 1},
            {"id": 3, "tx_date": "2026-03-01", "tx_type": "红利再投资", "amount": 0.0, "shares": 100.0, "nav": 1.0, "fee": 0, "is_active": 1},
            {"id": 4, "tx_date": "2026-04-01", "tx_type": "卖出", "amount": 1200.0, "shares": 600.0, "nav": 2.0, "fee": 0, "is_active": 1},
        ]
        res = engine.analyze_fund(txs, effective_nav=2.0, scope="current")
        m = res["metrics"]
        self.assertEqual(m["current_shares"], 500.0)
        self.assertEqual(m["net_invested"], -300.0)
        self.assertTrue(m["is_negative_cost"])
        self.assertAlmostEqual(m["true_pnl"], 1300.0, places=2)

    def test_ant_fortune_layout_b_buy_parser(self):
        """Ant Fortune Layout B Buy detail screenshot text parses cleanly without reading timeline dates as shares."""
        sample = """＜ 记录详情
买入 示例黄金ETF联接C 5,000.00元
2026-06-25 14:58:46
申请已受理
2026-06-25 14:58:46 星期四
确认买入份额
2026-06-26星期五
（实际成交以06月25日净值为准）
优惠金额 0.00元
实际支付 5000.00元
确认净值 2.7842元
确认份额 1795.85份
手续费 0.00元
订单号：20260625000000000000000000000001"""
        recs = importers.parse_free_text(sample, source="ocr:test.png")
        self.assertEqual(len(recs), 1)
        r = recs[0]
        self.assertEqual(r["fund_name"], "示例黄金ETF联接C")
        self.assertEqual(r["tx_type"], "买入")
        self.assertEqual(r["tx_date"], "2026-06-25")
        self.assertAlmostEqual(r["amount"], 5000.00, places=2)
        self.assertAlmostEqual(r["shares"], 1795.85, places=2)
        self.assertAlmostEqual(r["nav"], 2.7842, places=4)
        self.assertEqual(r["fee"], 0.0)
        self.assertEqual(r["order_id"], "20260625000000000000000000000001")
        self.assertEqual(r["warnings"], [])


if __name__ == "__main__":
    unittest.main()
