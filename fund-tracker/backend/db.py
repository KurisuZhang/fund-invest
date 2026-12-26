"""SQLite storage, CRUD, seeding, and Excel/JSON export."""

from __future__ import annotations

import io
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

from .engine import analyze_fund

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "ledger.db"


def get_conn(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: Path = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS funds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                code TEXT DEFAULT '',
                latest_nav REAL,
                latest_nav_date TEXT DEFAULT '',
                latest_nav_change_pct REAL,
                manual_nav REAL,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fund_id INTEGER NOT NULL REFERENCES funds(id) ON DELETE CASCADE,
                tx_date TEXT NOT NULL,
                tx_time TEXT DEFAULT '',
                tx_type TEXT NOT NULL,
                amount REAL NOT NULL DEFAULT 0,
                shares REAL NOT NULL DEFAULT 0,
                nav REAL NOT NULL DEFAULT 0,
                fee REAL NOT NULL DEFAULT 0,
                status TEXT DEFAULT '确认成功',
                is_active INTEGER NOT NULL DEFAULT 1,
                channel TEXT DEFAULT '',
                order_id TEXT DEFAULT '',
                source TEXT DEFAULT 'manual',
                note TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_tx_fund_date ON transactions(fund_id, tx_date, tx_time);
            CREATE INDEX IF NOT EXISTS idx_tx_order_id ON transactions(order_id);
        """)


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def list_funds(db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM funds ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]


def get_fund(fund_id: int, db_path: Path = DB_PATH) -> dict[str, Any] | None:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM funds WHERE id = ?", (fund_id,)).fetchone()
        return dict(row) if row else None


def create_fund(
    name: str,
    code: str = "",
    latest_nav: float | None = None,
    latest_nav_date: str = "",
    latest_nav_change_pct: float | None = None,
    notes: str = "",
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    now = _now_iso()
    with get_conn(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO funds (name, code, latest_nav, latest_nav_date, latest_nav_change_pct, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (name.strip(), code.strip(), latest_nav, latest_nav_date, latest_nav_change_pct, notes, now, now),
        )
        fid = cur.lastrowid
        row = conn.execute("SELECT * FROM funds WHERE id = ?", (fid,)).fetchone()
        return dict(row)


def update_fund(fund_id: int, fields: dict[str, Any], db_path: Path = DB_PATH) -> dict[str, Any] | None:
    allowed = {"name", "code", "latest_nav", "latest_nav_date", "latest_nav_change_pct", "manual_nav", "notes"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_fund(fund_id, db_path)
    updates["updated_at"] = _now_iso()
    sets = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [fund_id]
    with get_conn(db_path) as conn:
        conn.execute(f"UPDATE funds SET {sets} WHERE id = ?", vals)
        row = conn.execute("SELECT * FROM funds WHERE id = ?", (fund_id,)).fetchone()
        return dict(row) if row else None


def delete_fund(fund_id: int, db_path: Path = DB_PATH) -> bool:
    with get_conn(db_path) as conn:
        cur = conn.execute("DELETE FROM funds WHERE id = ?", (fund_id,))
        return cur.rowcount > 0


def list_transactions(fund_id: int, db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM transactions WHERE fund_id = ? ORDER BY tx_date ASC, tx_time ASC, id ASC",
            (fund_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_existing_fingerprints(fund_id: int, db_path: Path = DB_PATH) -> tuple[set[str], set[str]]:
    """Return (order_ids, fuzzy_fingerprints) for deduplication."""
    txs = list_transactions(fund_id, db_path)
    order_ids: set[str] = set()
    fps: set[str] = set()
    for tx in txs:
        oid = (tx.get("order_id") or "").strip()
        if oid:
            order_ids.add(oid)
        fp = make_fingerprint(tx)
        fps.add(fp)
    return order_ids, fps


def make_fingerprint(tx: dict[str, Any]) -> str:
    tx_date = str(tx.get("tx_date") or "")[:10]
    tx_type = str(tx.get("tx_type") or "").strip()
    amt = round(float(tx.get("amount") or 0.0), 2)
    sh = round(float(tx.get("shares") or 0.0), 2)
    tx_time = str(tx.get("tx_time") or "").strip()
    # Include minute-level timestamp when available so two identical-amount same-day trades don't collide!
    t_sig = tx_time[:16] if len(tx_time) >= 16 else tx_date
    return f"{t_sig}|{tx_type}|{amt:.2f}|{sh:.2f}"


def insert_transaction(fund_id: int, data: dict[str, Any], db_path: Path = DB_PATH) -> dict[str, Any]:
    now = _now_iso()
    status = str(data.get("status") or "确认成功").strip()
    is_active = data.get("is_active")
    if is_active is None:
        is_active = 0 if any(k in status for k in ("撤销", "撤单", "失败")) else 1
    with get_conn(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO transactions
                (fund_id, tx_date, tx_time, tx_type, amount, shares, nav, fee, status, is_active, channel, order_id, source, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fund_id,
                str(data.get("tx_date") or "")[:10],
                str(data.get("tx_time") or "").strip(),
                str(data.get("tx_type") or "买入").strip(),
                round(float(data.get("amount") or 0.0), 2),
                round(float(data.get("shares") or 0.0), 2),
                round(float(data.get("nav") or 0.0), 4),
                round(float(data.get("fee") or 0.0), 2),
                status,
                int(is_active),
                str(data.get("channel") or "").strip(),
                str(data.get("order_id") or "").strip(),
                str(data.get("source") or "manual").strip(),
                str(data.get("note") or "").strip(),
                now,
            ),
        )
        tid = cur.lastrowid
        row = conn.execute("SELECT * FROM transactions WHERE id = ?", (tid,)).fetchone()
        return dict(row)


def bulk_insert_transactions(
    fund_id: int,
    rows: list[dict[str, Any]],
    skip_duplicates: bool = True,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    order_ids, fps = get_existing_fingerprints(fund_id, db_path)
    inserted = 0
    skipped = 0
    for r in rows:
        oid = str(r.get("order_id") or "").strip()
        fp = make_fingerprint(r)
        if skip_duplicates:
            if (oid and oid in order_ids) or fp in fps:
                skipped += 1
                continue
        insert_transaction(fund_id, r, db_path)
        if oid:
            order_ids.add(oid)
        fps.add(fp)
        inserted += 1
    return {"inserted": inserted, "skipped": skipped}


def update_transaction(tx_id: int, fields: dict[str, Any], db_path: Path = DB_PATH) -> dict[str, Any] | None:
    allowed = {"tx_date", "tx_time", "tx_type", "amount", "shares", "nav", "fee", "status", "is_active", "channel", "order_id", "note"}
    updates: dict[str, Any] = {}
    for k, v in fields.items():
        if k not in allowed:
            continue
        if k in ("amount", "shares", "fee"):
            updates[k] = round(float(v or 0.0), 2)
        elif k == "nav":
            updates[k] = round(float(v or 0.0), 4)
        elif k == "tx_date":
            updates[k] = str(v or "")[:10]
        elif k == "is_active":
            updates[k] = int(v)
        else:
            updates[k] = str(v or "").strip()
    if "status" in updates and "is_active" not in updates:
        updates["is_active"] = 0 if any(w in updates["status"] for w in ("撤销", "撤单", "失败")) else 1
    if not updates:
        with get_conn(db_path) as conn:
            row = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
            return dict(row) if row else None
    sets = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [tx_id]
    with get_conn(db_path) as conn:
        conn.execute(f"UPDATE transactions SET {sets} WHERE id = ?", vals)
        row = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
        return dict(row) if row else None


def delete_transaction(tx_id: int, db_path: Path = DB_PATH) -> bool:
    with get_conn(db_path) as conn:
        cur = conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
        return cur.rowcount > 0


def export_all_json(db_path: Path = DB_PATH) -> dict[str, Any]:
    funds = list_funds(db_path)
    out_funds = []
    for f in funds:
        out_funds.append({
            **f,
            "transactions": list_transactions(f["id"], db_path),
        })
    return {
        "exported_at": _now_iso(),
        "version": 1,
        "funds": out_funds,
    }


def export_fund_excel(fund_id: int, scope: str = "current", db_path: Path = DB_PATH) -> tuple[str, bytes]:
    """Export a fund ledger in clean 红绿版-compatible multi-sheet Excel format."""
    fund = get_fund(fund_id, db_path)
    if not fund:
        raise ValueError("基金不存在")
    txs = list_transactions(fund_id, db_path)
    eff_nav = fund["manual_nav"] if fund["manual_nav"] is not None else fund["latest_nav"]
    analysis = analyze_fund(txs, eff_nav, scope=scope)
    m = analysis["metrics"]

    wb = openpyxl.Workbook()
    header_fill = PatternFill("solid", fgColor="17365D")
    title_fill = PatternFill("solid", fgColor="1F4E78")
    header_font = Font(color="FFFFFF", bold=True)
    title_font = Font(color="FFFFFF", bold=True, size=13)

    # Sheet 1: 盈亏看板
    ws1 = wb.active
    ws1.title = "盈亏看板"
    ws1["A1"] = f"{fund['name']} ({fund['code'] or '未绑定代码'}) · 真实持仓成本看板 ({'当前周期' if scope == 'current' else '历史全周期'})"
    ws1.merge_cells("A1:F1")
    ws1["A1"].fill = title_fill
    ws1["A1"].font = title_font

    kpi_rows = [
        ("最新/测算净值", m["effective_nav"], "0.0000"),
        ("当前持有份额(份)", m["current_shares"], "#,##0.00"),
        ("累计买入支付(元)", m["total_buy"], "#,##0.00"),
        ("累计卖出到账(元)", m["total_sell"], "#,##0.00"),
        ("当前净投入(元)", m["net_invested"], "#,##0.00"),
        ("未卖出底仓原始均价(元/份)", m["open_base_avg_cost"], "0.0000"),
        ("LIFO 累计落袋盈亏(元)", m["lifo_realized_pnl"], "[RED]+#,##0.00;[GREEN]-#,##0.00;-"),
        ("真实持仓成本 / 回本净值(元/份)", m["true_holding_cost"], "0.0000"),
        ("当前市值(元)", m["market_value"], "#,##0.00"),
        ("真实盈亏(元)", m["true_pnl"], "[RED]+#,##0.00;[GREEN]-#,##0.00;-"),
        ("真实收益率(%)", (m["true_roi_pct"] / 100.0) if m["true_roi_pct"] is not None else None, "[RED]+0.00%;[GREEN]-0.00%;-"),
    ]
    for idx, (label, val, fmt) in enumerate(kpi_rows, 3):
        ws1.cell(idx, 1, label).font = Font(bold=True)
        c = ws1.cell(idx, 2, val)
        c.number_format = fmt
    ws1.column_dimensions["A"].width = 30
    ws1.column_dimensions["B"].width = 20

    # Sheet 2: 交易流水
    ws2 = wb.create_sheet("交易流水")
    cols2 = ["交易日期", "下单时间", "交易类型", "成交金额(元)", "确认份额(份)", "确认净值", "手续费(元)", "状态", "渠道", "订单号", "备注"]
    for c_idx, title in enumerate(cols2, 1):
        cell = ws2.cell(1, c_idx, title)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")
    for r_idx, tx in enumerate(txs, 2):
        ws2.cell(r_idx, 1, tx["tx_date"])
        ws2.cell(r_idx, 2, tx["tx_time"])
        ws2.cell(r_idx, 3, tx["tx_type"])
        c4 = ws2.cell(r_idx, 4, tx["amount"]); c4.number_format = "#,##0.00"
        c5 = ws2.cell(r_idx, 5, tx["shares"]); c5.number_format = "#,##0.00"
        c6 = ws2.cell(r_idx, 6, tx["nav"]); c6.number_format = "0.0000"
        c7 = ws2.cell(r_idx, 7, tx["fee"]); c7.number_format = "#,##0.00"
        ws2.cell(r_idx, 8, tx["status"])
        ws2.cell(r_idx, 9, tx["channel"])
        ws2.cell(r_idx, 10, tx["order_id"])
        ws2.cell(r_idx, 11, tx["note"])
    for col_letter, width in zip("ABCDEFGHIJK", [13, 21, 10, 15, 15, 12, 12, 12, 12, 34, 24]):
        ws2.column_dimensions[col_letter].width = width

    # Sheet 3: T交易复盘
    ws3 = wb.create_sheet("T交易复盘")
    cols3 = ["卖出日期", "卖出份额(份)", "配对买入明细", "合并买入成本(元)", "卖出到账(元)", "加权持有天数", "T收益(元)", "T收益率"]
    for c_idx, title in enumerate(cols3, 1):
        cell = ws3.cell(1, c_idx, title)
        cell.fill = header_fill
        cell.font = header_font
    for r_idx, tr in enumerate(m["t_rounds"], 2):
        legs_desc = " + ".join(f"{l['buy_date']}({l['matched_shares']:.2f}份,{l['holding_days']}天)" for l in tr["legs"])
        ws3.cell(r_idx, 1, tr["sell_date"])
        c2 = ws3.cell(r_idx, 2, tr["sell_shares"]); c2.number_format = "#,##0.00"
        ws3.cell(r_idx, 3, legs_desc)
        c4 = ws3.cell(r_idx, 4, tr["matched_buy_cost"]); c4.number_format = "#,##0.00"
        c5 = ws3.cell(r_idx, 5, tr["sell_amount"]); c5.number_format = "#,##0.00"
        ws3.cell(r_idx, 6, tr["weighted_days"])
        c7 = ws3.cell(r_idx, 7, tr["pnl"]); c7.number_format = "[RED]+#,##0.00;[GREEN]-#,##0.00;-"
        c8 = ws3.cell(r_idx, 8, (tr["roi_pct"] / 100.0) if tr["roi_pct"] is not None else None)
        c8.number_format = "[RED]+0.00%;[GREEN]-0.00%;-"
    for col_letter, width in zip("ABCDEFGH", [13, 15, 42, 18, 16, 14, 15, 13]):
        ws3.column_dimensions[col_letter].width = width

    buf = io.BytesIO()
    wb.save(buf)
    safe_name = f"{fund['name']}_{fund['code'] or 'ledger'}.xlsx"
    return safe_name, buf.getvalue()
