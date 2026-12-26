"""Core LIFO (就近原则) + Cash-Flow Diluted Cost + Cycle Accounting Engine."""

from __future__ import annotations

from datetime import datetime
from typing import Any

BUY_TYPES = {"买入", "定投", "转入"}
SELL_TYPES = {"卖出", "转出"}
REINVEST_TYPES = {"红利再投资"}
CASH_DIV_TYPES = {"现金分红"}
SHARE_EPS = 0.01


def _parse_date(d: str) -> datetime | None:
    if not d:
        return None
    s = d.strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _sort_key(tx: dict[str, Any]) -> tuple:
    tx_date = (tx.get("tx_date") or "")[:10]
    tx_time = (tx.get("tx_time") or "").strip()
    # If time is missing on same day, process inflows/buys before sells
    if len(tx_time) >= 16:
        time_part = tx_time
    else:
        t = tx.get("tx_type") or ""
        order = 0 if t in BUY_TYPES or t in REINVEST_TYPES else 1
        time_part = f"{tx_date} {order:02d}:00:00"
    return (tx_date, time_part, int(tx.get("id") or 0))


def _is_active_tx(tx: dict[str, Any]) -> bool:
    if tx.get("is_active") is not None and int(tx["is_active"]) == 0:
        return False
    status = str(tx.get("status") or "")
    if any(k in status for k in ("撤销", "撤单", "失败")):
        return False
    return True


def split_cycles(active_txs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Split chronologically sorted active transactions into holding cycles.
    A cycle closes whenever cumulative shares returns to ~0 (<= 0.01).
    """
    cycles: list[dict[str, Any]] = []
    cur_txs: list[dict[str, Any]] = []
    cum_shares = 0.0

    for tx in active_txs:
        t = tx["tx_type"]
        sh = float(tx.get("shares") or 0.0)
        cur_txs.append(tx)
        if t in BUY_TYPES or t in REINVEST_TYPES:
            cum_shares += sh
        elif t in SELL_TYPES:
            cum_shares -= sh

        if len(cur_txs) > 0 and t in SELL_TYPES and cum_shares <= SHARE_EPS:
            cycles.append({
                "cycle_index": len(cycles) + 1,
                "status": "closed",
                "start_date": cur_txs[0]["tx_date"],
                "end_date": cur_txs[-1]["tx_date"],
                "transactions": cur_txs,
            })
            cur_txs = []
            cum_shares = 0.0

    if cur_txs:
        cycles.append({
            "cycle_index": len(cycles) + 1,
            "status": "active",
            "start_date": cur_txs[0]["tx_date"],
            "end_date": cur_txs[-1]["tx_date"],
            "transactions": cur_txs,
        })

    return cycles


def _compute_slice(txs: list[dict[str, Any]], effective_nav: float | None) -> dict[str, Any]:
    """Compute exact cash-flow diluted cost + LIFO T-trade pairings + open lots on a slice of transactions."""
    stack: list[dict[str, Any]] = []
    t_rounds: list[dict[str, Any]] = []
    running_rows: list[dict[str, Any]] = []

    total_buy = 0.0
    total_sell = 0.0
    total_cash_div = 0.0
    total_fees = 0.0
    running_shares = 0.0
    running_net_invested = 0.0

    for tx in txs:
        t = tx["tx_type"]
        amt = float(tx.get("amount") or 0.0)
        sh = float(tx.get("shares") or 0.0)
        nav = float(tx.get("nav") or 0.0)
        fee = float(tx.get("fee") or 0.0)
        tx_date = tx["tx_date"]
        tx_time = tx.get("tx_time") or tx_date
        total_fees += fee

        share_delta = 0.0
        cash_flow = 0.0  # investor perspective: negative = out, positive = in

        if t in BUY_TYPES:
            total_buy += amt
            share_delta = sh
            cash_flow = -amt
            running_shares += sh
            running_net_invested += amt
            if sh > 0:
                stack.append({
                    "tx_id": tx.get("id"),
                    "tx_date": tx_date,
                    "tx_time": tx_time,
                    "tx_type": t,
                    "nav": nav,
                    "orig_shares": sh,
                    "orig_amount": amt,
                    "rem_shares": sh,
                    "unit_cost": amt / sh,
                    "fee": fee,
                })
        elif t in REINVEST_TYPES:
            share_delta = sh
            cash_flow = 0.0
            running_shares += sh
            if sh > 0:
                stack.append({
                    "tx_id": tx.get("id"),
                    "tx_date": tx_date,
                    "tx_time": tx_time,
                    "tx_type": t,
                    "nav": nav,
                    "orig_shares": sh,
                    "orig_amount": 0.0,
                    "rem_shares": sh,
                    "unit_cost": 0.0,
                    "fee": 0.0,
                })
        elif t in CASH_DIV_TYPES:
            total_cash_div += amt
            share_delta = 0.0
            cash_flow = amt
            running_net_invested -= amt
        elif t in SELL_TYPES:
            total_sell += amt
            share_delta = -sh
            cash_flow = amt
            running_shares -= sh
            running_net_invested -= amt

            need = sh
            legs: list[dict[str, Any]] = []
            matched_cost = 0.0
            sell_dt = _parse_date(tx_date)

            while need > 1e-6 and stack:
                top = stack[-1]
                take = min(need, top["rem_shares"])
                leg_cost = take * top["unit_cost"]
                buy_dt = _parse_date(top["tx_date"])
                days = (sell_dt - buy_dt).days if (sell_dt and buy_dt) else 0
                leg_sell_proceeds = (amt * (take / sh)) if sh > 0 else 0.0
                leg_pnl = leg_sell_proceeds - leg_cost
                leg_roi = (leg_pnl / leg_cost * 100.0) if leg_cost > 1e-6 else None

                legs.append({
                    "buy_tx_id": top["tx_id"],
                    "buy_date": top["tx_date"],
                    "buy_time": top["tx_time"],
                    "buy_type": top["tx_type"],
                    "buy_nav": round(top["nav"], 4),
                    "matched_shares": round(take, 2),
                    "lot_orig_shares": round(top["orig_shares"], 2),
                    "is_partial": abs(take - top["orig_shares"]) > 0.02,
                    "matched_cost": round(leg_cost, 2),
                    "leg_sell_amount": round(leg_sell_proceeds, 2),
                    "leg_pnl": round(leg_pnl, 2),
                    "leg_roi_pct": round(leg_roi, 2) if leg_roi is not None else None,
                    "holding_days": days,
                })
                matched_cost += leg_cost
                top["rem_shares"] -= take
                need -= take
                if top["rem_shares"] <= 1e-4:
                    stack.pop()

            pnl = amt - matched_cost
            roi_pct = (pnl / matched_cost * 100.0) if matched_cost > 1e-6 else None
            matched_shares_total = sum(l["matched_shares"] for l in legs)
            w_days = (
                sum(l["holding_days"] * l["matched_shares"] for l in legs) / matched_shares_total
                if matched_shares_total > 0 else 0.0
            )
            min_days = min((l["holding_days"] for l in legs), default=0)
            max_days = max((l["holding_days"] for l in legs), default=0)

            t_rounds.append({
                "round_no": len(t_rounds) + 1,
                "sell_tx_id": tx.get("id"),
                "sell_date": tx_date,
                "sell_time": tx_time,
                "sell_type": t,
                "sell_shares": round(sh, 2),
                "sell_nav": round(nav, 4),
                "sell_amount": round(amt, 2),
                "sell_fee": round(fee, 2),
                "matched_buy_cost": round(matched_cost, 2),
                "matched_buy_avg_cost": round(matched_cost / sh, 4) if sh > 0 else 0.0,
                "pnl": round(pnl, 2),
                "roi_pct": round(roi_pct, 2) if roi_pct is not None else None,
                "is_win": pnl > 1e-6,
                "leg_count": len(legs),
                "min_days": min_days,
                "max_days": max_days,
                "weighted_days": round(w_days, 1),
                "unmatched_shares": round(need, 2) if need > 0.01 else 0.0,
                "legs": legs,
            })

        running_rows.append({
            "tx_id": tx.get("id"),
            "share_delta": round(share_delta, 2),
            "cash_flow": round(cash_flow, 2),
            "cum_shares": round(max(running_shares, 0.0) if abs(running_shares) < SHARE_EPS else running_shares, 2),
            "cum_net_invested": round(running_net_invested, 2),
        })

    if abs(running_shares) < SHARE_EPS:
        running_shares = 0.0

    net_invested = total_buy - total_sell - total_cash_div
    open_base_cost = sum(l["rem_shares"] * l["unit_cost"] for l in stack)
    open_base_avg = (open_base_cost / running_shares) if running_shares > 0 else 0.0
    lifo_sell_pnl = sum(r["pnl"] for r in t_rounds)
    lifo_realized_pnl = lifo_sell_pnl + total_cash_div
    true_holding_cost = (net_invested / running_shares) if running_shares > 0 else 0.0

    nav_val = float(effective_nav) if (effective_nav is not None and float(effective_nav) > 0) else None
    market_value = (running_shares * nav_val) if nav_val is not None else None
    if market_value is not None:
        true_pnl = market_value - net_invested
        if net_invested > 1e-2:
            true_roi_pct = true_pnl / net_invested * 100.0
        elif total_buy > 1e-2:
            # Zero or negative net cost (already recouped principal!)
            true_roi_pct = true_pnl / total_buy * 100.0
        else:
            true_roi_pct = None
    else:
        true_pnl = None
        true_roi_pct = None

    if nav_val is not None and running_shares > 0 and true_holding_cost > 0:
        breakeven_gap_pct = (true_holding_cost - nav_val) / nav_val * 100.0
    else:
        breakeven_gap_pct = None

    win_count = sum(1 for r in t_rounds if r["is_win"])
    loss_count = sum(1 for r in t_rounds if r["pnl"] < -1e-6)
    win_rate_pct = (win_count / len(t_rounds) * 100.0) if t_rounds else None

    open_lots = [
        {
            "tx_id": l["tx_id"],
            "tx_date": l["tx_date"],
            "tx_time": l["tx_time"],
            "tx_type": l["tx_type"],
            "nav": round(l["nav"], 4),
            "orig_shares": round(l["orig_shares"], 2),
            "rem_shares": round(l["rem_shares"], 2),
            "rem_cost": round(l["rem_shares"] * l["unit_cost"], 2),
            "unit_cost": round(l["unit_cost"], 4),
            "is_partial": abs(l["rem_shares"] - l["orig_shares"]) > 0.02,
        }
        for l in stack
    ]

    return {
        "tx_count": len(txs),
        "current_shares": round(running_shares, 2),
        "total_buy": round(total_buy, 2),
        "total_sell": round(total_sell, 2),
        "total_cash_dividend": round(total_cash_div, 2),
        "total_fees": round(total_fees, 2),
        "net_invested": round(net_invested, 2),
        "is_negative_cost": running_shares > 0 and net_invested <= 0,
        "open_base_cost": round(open_base_cost, 2),
        "open_base_avg_cost": round(open_base_avg, 4),
        "lifo_sell_pnl": round(lifo_sell_pnl, 2),
        "lifo_realized_pnl": round(lifo_realized_pnl, 2),
        "true_holding_cost": round(true_holding_cost, 4),
        "cost_reduction_by_t": round(open_base_avg - true_holding_cost, 4) if running_shares > 0 else 0.0,
        "effective_nav": round(nav_val, 4) if nav_val is not None else None,
        "market_value": round(market_value, 2) if market_value is not None else None,
        "true_pnl": round(true_pnl, 2) if true_pnl is not None else None,
        "true_roi_pct": round(true_roi_pct, 2) if true_roi_pct is not None else None,
        "breakeven_gap_pct": round(breakeven_gap_pct, 2) if breakeven_gap_pct is not None else None,
        "t_stats": {
            "round_count": len(t_rounds),
            "win_count": win_count,
            "loss_count": loss_count,
            "win_rate_pct": round(win_rate_pct, 1) if win_rate_pct is not None else None,
            "total_t_pnl": round(lifo_sell_pnl, 2),
        },
        "t_rounds": list(reversed(t_rounds)),  # Newest first for UI display
        "open_lots": open_lots,
        "running_map": {r["tx_id"]: r for r in running_rows if r["tx_id"] is not None},
    }


def analyze_fund(
    transactions: list[dict[str, Any]],
    effective_nav: float | None,
    scope: str = "current",
) -> dict[str, Any]:
    """Full analytics for a fund, supporting `current` cycle (default) and `all` history."""
    active_txs = sorted([tx for tx in transactions if _is_active_tx(tx)], key=_sort_key)
    inactive_count = len(transactions) - len(active_txs)

    cycles = split_cycles(active_txs)
    closed_cycles_summary: list[dict[str, Any]] = []
    historical_closed_pnl = 0.0

    for c in cycles:
        if c["status"] == "closed":
            cs = _compute_slice(c["transactions"], effective_nav=None)
            realized = round(cs["total_sell"] + cs["total_cash_dividend"] - cs["total_buy"], 2)
            roi = round(realized / cs["total_buy"] * 100.0, 2) if cs["total_buy"] > 0 else None
            historical_closed_pnl += realized
            closed_cycles_summary.append({
                "cycle_index": c["cycle_index"],
                "start_date": c["start_date"],
                "end_date": c["end_date"],
                "tx_count": cs["tx_count"],
                "total_buy": cs["total_buy"],
                "total_sell": cs["total_sell"],
                "realized_pnl": realized,
                "roi_pct": roi,
                "t_round_count": cs["t_stats"]["round_count"],
            })

    all_metrics = _compute_slice(active_txs, effective_nav)

    active_cycle = next((c for c in cycles if c["status"] == "active"), None)
    if active_cycle is not None:
        current_metrics = _compute_slice(active_cycle["transactions"], effective_nav)
        current_cycle_info = {
            "cycle_index": active_cycle["cycle_index"],
            "status": "active",
            "start_date": active_cycle["start_date"],
            "end_date": active_cycle["end_date"],
        }
    else:
        # All cycles closed (or no transactions yet)
        current_metrics = _compute_slice([], effective_nav)
        current_cycle_info = {
            "cycle_index": len(cycles),
            "status": "cleared" if cycles else "empty",
            "start_date": cycles[-1]["start_date"] if cycles else None,
            "end_date": cycles[-1]["end_date"] if cycles else None,
        }

    selected = all_metrics if scope == "all" else current_metrics

    return {
        "scope": scope,
        "has_closed_cycles": len(closed_cycles_summary) > 0,
        "cycle_count": len(cycles),
        "current_cycle": current_cycle_info,
        "closed_cycles": closed_cycles_summary,
        "historical_closed_pnl": round(historical_closed_pnl, 2),
        "inactive_tx_count": inactive_count,
        "metrics": selected,
        "current_metrics": {k: v for k, v in current_metrics.items() if k not in ("t_rounds", "open_lots", "running_map")},
        "all_metrics": {k: v for k, v in all_metrics.items() if k not in ("t_rounds", "open_lots", "running_map")},
    }
