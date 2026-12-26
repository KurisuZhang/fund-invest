"""Unified Hybrid Importer: Excel/CSV (incl. 红绿版.xlsx), Screenshot OCR, Text paste, PDF, and OPPO Crawl JSON."""

from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import openpyxl

try:
    import pdfplumber
except ImportError:
    pdfplumber = None

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

BASE_DIR = Path(__file__).resolve().parent.parent
VISION_OCR_BIN = BASE_DIR / "tools" / "vision_ocr"


def parse_num(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s or s in ("-", "--", "无"):
        return None
    s = s.replace(",", "").replace("元", "").replace("份", "").replace("¥", "").replace("￥", "")
    s = s.replace("）", "0").replace(")", "0")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def normalize_tx_type(raw: str) -> str:
    s = (raw or "").strip()
    if "红利再投" in s or "份额分红" in s:
        return "红利再投资"
    if "分红" in s:
        return "现金分红"
    if "转入" in s:
        return "转入"
    if "转出" in s:
        return "转出"
    if "定投" in s:
        return "定投"
    if "卖" in s or "赎回" in s:
        return "卖出"
    if "买" in s or "申购" in s or "认购" in s:
        return "买入"
    return s or "买入"


def self_heal_transaction(tx: dict[str, Any]) -> dict[str, Any]:
    """Cross-validate & auto-repair amount / shares / nav consistency (e.g. minor OCR dot drops)."""
    out = dict(tx)
    warnings: list[str] = list(out.get("warnings") or [])
    t = out.get("tx_type", "买入")
    status = str(out.get("status") or "确认成功")
    is_cancelled = any(k in status for k in ("撤销", "撤单", "失败"))
    out["is_active"] = 0 if is_cancelled else 1

    amt = parse_num(out.get("amount"))
    shares = parse_num(out.get("shares"))
    nav = parse_num(out.get("nav"))
    fee = parse_num(out.get("fee")) or 0.0

    if not is_cancelled:
        if t in ("买入", "定投", "转入"):
            if amt and nav and not shares:
                shares = round((amt - fee) / nav, 2)
                warnings.append("份额由买入金额与净值自动反推")
            elif shares and nav and not amt:
                amt = round(shares * nav + fee, 2)
                warnings.append("金额由份额与净值自动反推")
            elif amt and shares and not nav:
                nav = round((amt - fee) / shares, 4)
                warnings.append("净值由金额与份额自动反推")
            elif amt and shares and nav:
                exp_shares = (amt - fee) / nav
                exp_nav = (amt - fee) / shares
                if exp_shares > 0 and abs(shares - exp_shares) / exp_shares > 0.0025:
                    if abs(exp_nav - nav) < 0.015:
                        warnings.append(f"净值自校: {nav} → {exp_nav:.4f}")
                        nav = round(exp_nav, 4)
                    else:
                        warnings.append(f"份额自校: {shares} → {exp_shares:.2f}")
                        shares = round(exp_shares, 2)
        elif t in ("卖出", "转出"):
            if amt and nav and not shares:
                shares = round((amt + fee) / nav, 2)
                warnings.append("份额由到账金额与净值自动反推")
            elif shares and nav and not amt:
                amt = round(shares * nav - fee, 2)
                warnings.append("到账金额由份额与净值自动反推")
            elif amt and shares and not nav:
                nav = round((amt + fee) / shares, 4)
                warnings.append("净值由到账金额与份额自动反推")
            elif amt and shares and nav:
                exp_shares = (amt + fee) / nav
                exp_nav = (amt + fee) / shares
                if exp_shares > 0 and abs(shares - exp_shares) / exp_shares > 0.0025:
                    if abs(exp_nav - nav) < 0.025:
                        warnings.append(f"净值自校: {nav} → {exp_nav:.4f}")
                        nav = round(exp_nav, 4)
                    else:
                        warnings.append(f"份额自校: {shares} → {exp_shares:.2f}")
                        shares = round(exp_shares, 2)

    out["amount"] = round(amt or 0.0, 2)
    out["shares"] = round(shares or 0.0, 2)
    out["nav"] = round(nav or 0.0, 4)
    out["fee"] = round(fee, 2)
    out["warnings"] = warnings
    return out


def parse_crawled_json_records(raw_list: list[dict[str, Any]], source: str = "oppo_sync") -> list[dict[str, Any]]:
    """Convert raw output from oppo_crawler into normalized transaction records."""
    items: list[dict[str, Any]] = []
    for raw in raw_list:
        tx_type = normalize_tx_type(raw.get("tx_type") or raw.get("list_type") or "买入")
        status = str(raw.get("status") or "确认成功").strip() or "确认成功"
        order_time = str(raw.get("order_time") or raw.get("list_timestamp") or "").strip()
        tx_date = order_time[:10]
        if tx_type in ("买入", "定投", "转入"):
            amt = parse_num(raw.get("buy_amount")) or parse_num(raw.get("list_amount")) or parse_num(raw.get("confirm_amount"))
        else:
            amt = parse_num(raw.get("sell_amount")) or parse_num(raw.get("confirm_amount")) or parse_num(raw.get("list_amount"))
        shares = parse_num(raw.get("shares"))
        nav = parse_num(raw.get("nav"))
        fee = parse_num(raw.get("fee")) or 0.0
        rec = self_heal_transaction({
            "fund_name": str(raw.get("fund_name") or "").strip(),
            "tx_date": tx_date,
            "tx_time": order_time,
            "tx_type": tx_type,
            "amount": amt,
            "shares": shares,
            "nav": nav,
            "fee": fee,
            "status": status,
            "channel": str(raw.get("channel") or "").strip(),
            "order_id": str(raw.get("order_id") or "").strip(),
            "source": source,
            "note": "",
        })
        if rec["tx_date"]:
            items.append(rec)
    return items


def parse_excel_bytes(data: bytes, filename: str = "upload.xlsx") -> list[dict[str, Any]]:
    """Parse 红绿版.xlsx or generic Excel ledger workbooks."""
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    sheet = wb["交易流水"] if "交易流水" in wb.sheetnames else wb.active

    # Find header row automatically within top 15 rows
    header_row = None
    col_map: dict[str, int] = {}
    keywords = {
        "tx_date": ["交易日期", "日期", "确认日期", "下单日期"],
        "tx_time": ["下单时间", "交易时间", "时间"],
        "tx_type": ["交易类型", "类型", "方向", "操作"],
        "amount": ["成交金额", "金额", "实际支付", "到账金额", "买入金额", "交易金额"],
        "shares": ["确认份额", "份额", "成交份额", "份数"],
        "nav": ["确认净值", "净值", "成交净值", "单位净值"],
        "fee": ["手续费", "费用", "费率"],
        "status": ["状态", "交易状态"],
        "channel": ["渠道", "付款方式", "到账渠道"],
        "order_id": ["订单号", "流水号"],
        "note": ["备注", "说明"],
    }

    for r in range(1, min(16, sheet.max_row + 1)):
        row_vals = [str(sheet.cell(r, c).value or "").strip() for c in range(1, min(20, sheet.max_column + 1))]
        matched: dict[str, int] = {}
        for c_idx, cell_text in enumerate(row_vals, 1):
            if not cell_text:
                continue
            for field, kws in keywords.items():
                if field in matched:
                    continue
                if any(kw in cell_text for kw in kws):
                    matched[field] = c_idx
        if "tx_date" in matched and "tx_type" in matched and ("amount" in matched or "shares" in matched):
            header_row = r
            col_map = matched
            break

    if header_row is None:
        raise ValueError("未在表格前 15 行识别到标准列头（需包含交易日期、交易类型、成交金额/确认份额）")

    results: list[dict[str, Any]] = []
    for r in range(header_row + 1, sheet.max_row + 1):
        raw_dt = sheet.cell(r, col_map["tx_date"]).value
        raw_tp = sheet.cell(r, col_map["tx_type"]).value
        if not raw_dt or not raw_tp:
            continue
        if hasattr(raw_dt, "strftime"):
            dt_str = raw_dt.strftime("%Y-%m-%d")
        else:
            m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", str(raw_dt))
            if not m:
                continue
            dt_str = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"

        raw_time = sheet.cell(r, col_map["tx_time"]).value if "tx_time" in col_map else ""
        rec = self_heal_transaction({
            "tx_date": dt_str,
            "tx_time": str(raw_time or "").strip(),
            "tx_type": normalize_tx_type(str(raw_tp)),
            "amount": parse_num(sheet.cell(r, col_map["amount"]).value) if "amount" in col_map else None,
            "shares": parse_num(sheet.cell(r, col_map["shares"]).value) if "shares" in col_map else None,
            "nav": parse_num(sheet.cell(r, col_map["nav"]).value) if "nav" in col_map else None,
            "fee": parse_num(sheet.cell(r, col_map["fee"]).value) if "fee" in col_map else 0.0,
            "status": str(sheet.cell(r, col_map["status"]).value or "确认成功").strip() if "status" in col_map else "确认成功",
            "channel": str(sheet.cell(r, col_map["channel"]).value or "").strip() if "channel" in col_map else "",
            "order_id": str(sheet.cell(r, col_map["order_id"]).value or "").strip() if "order_id" in col_map else "",
            "note": str(sheet.cell(r, col_map["note"]).value or "").strip() if "note" in col_map else "",
            "source": f"excel:{filename}",
        })
        results.append(rec)
    return results


def parse_csv_bytes(data: bytes, filename: str = "upload.csv") -> list[dict[str, Any]]:
    text = None
    for enc in ("utf-8-sig", "gb18030", "gbk", "utf-8"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = data.decode("utf-8", errors="ignore")

    lines = [ln for ln in text.splitlines() if ln.strip()]
    reader_rows = list(csv.reader(lines))
    header_idx = None
    col_map: dict[str, int] = {}
    keywords = {
        "tx_date": ["交易日期", "交易时间", "日期", "时间"],
        "tx_type": ["交易类型", "类型", "方向", "收/支", "商品说明"],
        "amount": ["成交金额", "金额", "实际支付", "到账金额"],
        "shares": ["确认份额", "份额", "成交份额"],
        "nav": ["确认净值", "净值"],
        "fee": ["手续费", "费用"],
        "order_id": ["订单号", "交易订单号"],
        "note": ["备注", "商品说明"],
    }
    for i, row in enumerate(reader_rows[:25]):
        matched: dict[str, int] = {}
        for c, val in enumerate(row):
            v = val.strip()
            for f, kws in keywords.items():
                if f not in matched and any(k in v for k in kws):
                    matched[f] = c
        if "tx_date" in matched and "amount" in matched:
            header_idx = i
            col_map = matched
            break

    if header_idx is None:
        return parse_free_text(text, source=f"csv:{filename}")

    out: list[dict[str, Any]] = []
    for row in reader_rows[header_idx + 1:]:
        if len(row) <= max(col_map.values()):
            continue
        raw_dt = row[col_map["tx_date"]].strip()
        m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:\s*(\d{2}:\d{2}(?::\d{2})?))?", raw_dt)
        if not m:
            continue
        dt_str = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
        tm_str = f"{dt_str} {m.group(4)}" if m.group(4) else ""
        raw_tp = row[col_map["tx_type"]].strip() if "tx_type" in col_map else "买入"
        rec = self_heal_transaction({
            "tx_date": dt_str,
            "tx_time": tm_str,
            "tx_type": normalize_tx_type(raw_tp),
            "amount": parse_num(row[col_map["amount"]]),
            "shares": parse_num(row[col_map["shares"]]) if "shares" in col_map else None,
            "nav": parse_num(row[col_map["nav"]]) if "nav" in col_map else None,
            "fee": parse_num(row[col_map["fee"]]) if "fee" in col_map else 0.0,
            "order_id": row[col_map["order_id"]].strip() if "order_id" in col_map else "",
            "note": row[col_map["note"]].strip() if "note" in col_map else "",
            "source": f"csv:{filename}",
        })
        out.append(rec)
    return out


def parse_free_text(text: str, source: str = "text_paste") -> list[dict[str, Any]]:
    """Parse pasted Ant Fortune detail text, OCR lines, or multi-block Word/PDF extracts."""
    if not text or not text.strip():
        return []

    # Check if text contains multiple Ant Fortune detail blocks (split by 买入信息/卖出信息/记录详情/订单号)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    joined = "\n".join(lines)

    # First check tabular line-by-line format (each line has date + type + numbers, e.g. PDF table or Excel copy-paste)
    table_items: list[dict[str, Any]] = []
    for ln in lines:
        dm = re.search(r"(\d{4}[-/.]\d{1,2}[-/.]\d{1,2})", ln)
        if dm and any(k in ln for k in ("买入", "卖出", "申购", "赎回", "定投", "分红", "转入", "转出")):
            nums = [parse_num(x) for x in re.findall(r"\d{1,3}(?:,\d{3})*(?:\.\d+)?", ln[dm.end():])]
            nums = [n for n in nums if n is not None]
            if len(nums) >= 2:
                d_norm = re.sub(r"[/.]", "-", dm.group(1))
                parts = d_norm.split("-")
                dt_str = f"{parts[0]}-{int(parts[1]):02d}-{int(parts[2]):02d}"
                # Heuristic: if 3+ numbers -> amount, shares, nav[, fee]
                amt = nums[0]
                shares = nums[1] if len(nums) >= 2 else None
                nav = nums[2] if len(nums) >= 3 else None
                fee = nums[3] if len(nums) >= 4 else 0.0
                # Filter out timestamp digits accidentally matched if HH:MM:SS was right after date
                ln_clean = re.sub(r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\s*\d{2}:\d{2}(?::\d{2})?", "", ln)
                nums2 = [parse_num(x) for x in re.findall(r"\d{1,3}(?:,\d{3})*(?:\.\d+)?", ln_clean)]
                nums2 = [n for n in nums2 if n is not None]
                if len(nums2) >= 2:
                    amt = nums2[0]
                    shares = nums2[1]
                    nav = nums2[2] if len(nums2) >= 3 else None
                    fee = nums2[3] if len(nums2) >= 4 else 0.0
                    table_items.append(self_heal_transaction({
                        "tx_date": dt_str,
                        "tx_time": "",
                        "tx_type": normalize_tx_type(ln),
                        "amount": amt,
                        "shares": shares,
                        "nav": nav,
                        "fee": fee,
                        "status": "确认成功",
                        "source": source,
                        "note": "",
                    }))

    # Next check key-value Ant Fortune detail block(s)
    # Split into blocks if multiple 订单号 or multiple 买入时间/卖出时间 appear
    kv_items = _parse_ant_detail_blocks(joined, source=source)
    if kv_items:
        return kv_items
    return table_items


def _parse_ant_detail_blocks(text: str, source: str) -> list[dict[str, Any]]:
    # Split by occurrences of "记录详情" or after each "订单号..." line
    blocks: list[str] = []
    cur: list[str] = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            continue
        if ("记录详情" in s or "交易详情" in s) and cur:
            blocks.append("\n".join(cur))
            cur = [s]
            continue
        cur.append(s)
        if re.search(r"订单号[:：\s]*\d{16,40}", s):
            blocks.append("\n".join(cur))
            cur = []
    if cur:
        blocks.append("\n".join(cur))

    items: list[dict[str, Any]] = []
    for blk in blocks:
        rec = _parse_single_detail_text(blk, source=source)
        if rec:
            items.append(rec)
    return items


def _parse_single_detail_text(blk: str, source: str) -> dict[str, Any] | None:
    def find_after(labels: list[str], numeric_only: bool = False) -> str:
        for lbl in labels:
            # First try same-line match (label + horizontal space/colon + value)
            for m in re.finditer(rf"(?:^|\n)[ \t]*{lbl}(?:[ \t]*[⑦?？])?[ \t：:]+([^\n]+)", blk):
                val = m.group(1).strip()
                if numeric_only and re.match(r"^\d{4}[-/.]\d{2}[-/.]\d{2}", val):
                    continue
                if numeric_only and parse_num(val) is None:
                    continue
                return val
            # Fallback: label alone on a line followed by value on the next line (e.g. raw copied text)
            for m in re.finditer(rf"(?:^|\n)[ \t]*{lbl}(?:[ \t]*[⑦?？])?[ \t]*\n[ \t]*([^\n]+)", blk):
                val = m.group(1).strip()
                if numeric_only and re.match(r"^\d{4}[-/.]\d{2}[-/.]\d{2}", val):
                    continue
                if numeric_only and parse_num(val) is None:
                    continue
                return val
        return ""

    status = "确认成功"
    if "已撤销" in blk or "已撤单" in blk:
        status = "交易已撤销"
    elif "买入成功" in blk:
        status = "买入成功"
    elif "卖出成功" in blk:
        status = "卖出成功"

    order_id_m = re.search(r"订单号[:：\s]*(\d{16,40})", blk)
    order_id = order_id_m.group(1) if order_id_m else ""

    buy_amt = parse_num(find_after(["实际支付", "买入金额", "申请金额"], numeric_only=True))
    sell_amt = parse_num(find_after(["到账金额"], numeric_only=True))
    conf_amt = parse_num(find_after(["确认金额"], numeric_only=True))
    shares = parse_num(find_after(["确认份额", "确认卖出份额", "确认买入份额", "卖出份额", "买入份额"], numeric_only=True))
    nav = parse_num(find_after(["确认净值", "成交净值"], numeric_only=True))
    fee = parse_num(find_after(["手续费"], numeric_only=True)) or 0.0
    channel = find_after(["付款方式", "支付方式", "到账渠道", "到账方式"])
    fund_name = find_after(["买入产品", "卖出产品", "基金产品", "产品名称"]).rstrip(">＞〉›» ")
    if not fund_name:
        fm = re.search(r"(?:^|\n)[ \t]*(?:买入|卖出|定投)[ \t]+([^\s\d][^\s]*)", blk)
        if fm:
            fund_name = fm.group(1).rstrip(">＞〉›» ")

    time_raw = find_after(["买入时间", "卖出时间", "交易时间"])
    if not time_raw:
        tm = re.search(r"(\d{4}-\d{2}-\d{2})\s*(\d{2}:\d{2}(?::\d{2})?)", blk)
        if tm:
            time_raw = f"{tm.group(1)} {tm.group(2)}"
    if not time_raw:
        return None
    dm = re.search(r"(\d{4}-\d{2}-\d{2})(?:\s*(\d{2}:\d{2}(?::\d{2})?))?", time_raw)
    if not dm:
        return None
    tx_date = dm.group(1)
    tx_time = f"{dm.group(1)} {dm.group(2)}" if dm.group(2) else ""

    if "卖出" in blk or "确认卖出份额" in blk or sell_amt is not None:
        tx_type = "卖出"
        amt = sell_amt if sell_amt is not None else conf_amt
    elif "红利再投" in blk:
        tx_type = "红利再投资"
        amt = 0.0
    elif "分红" in blk:
        tx_type = "现金分红"
        amt = conf_amt or sell_amt or buy_amt
    else:
        tx_type = "买入"
        amt = buy_amt if buy_amt is not None else conf_amt

    if amt is None and shares is None:
        return None

    return self_heal_transaction({
        "fund_name": fund_name,
        "tx_date": tx_date,
        "tx_time": tx_time,
        "tx_type": tx_type,
        "amount": amt,
        "shares": shares,
        "nav": nav,
        "fee": fee,
        "status": status,
        "channel": channel,
        "order_id": order_id,
        "source": source,
        "note": "",
    })


def parse_image_bytes(data: bytes, filename: str = "screenshot.png") -> dict[str, Any]:
    """Run local macOS Vision OCR on an uploaded screenshot and parse Ant Fortune layout."""
    if not VISION_OCR_BIN.exists():
        raise RuntimeError("本地 Vision OCR 组件尚未编译")

    suffix = Path(filename).suffix or ".png"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(data)
        tmp_path = Path(tmp.name)

    try:
        proc = subprocess.run(
            [str(VISION_OCR_BIN), str(tmp_path)],
            capture_output=True,
            text=True,
            timeout=25,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Vision OCR 执行失败: {proc.stderr.strip()}")
        ocr_items = json.loads(proc.stdout or "[]")
    finally:
        tmp_path.unlink(missing_ok=True)

    # Reconstruct structured label-value text using y-alignment (handles both Ant Fortune Layout A & B!)
    pairs_lines: list[str] = []
    used_indices: set[int] = set()
    for i, item in enumerate(ocr_items):
        if i in used_indices:
            continue
        row_group = [item]
        used_indices.add(i)
        for j in range(i + 1, len(ocr_items)):
            if j in used_indices:
                continue
            if abs(ocr_items[j]["y"] - item["y"]) < 0.015:
                row_group.append(ocr_items[j])
                used_indices.add(j)
        row_group.sort(key=lambda x: x["x"])
        pairs_lines.append(" ".join(x["text"] for x in row_group))

    raw_text = "\n".join(pairs_lines)
    records = parse_free_text(raw_text, source=f"ocr:{filename}")

    # Fallback: if screenshot is a transaction LIST screen rather than a single detail page!
    if not records:
        records = _parse_list_ocr_items(ocr_items, source=f"ocr_list:{filename}")

    return {"raw_text": raw_text, "records": records}


def _parse_list_ocr_items(items: list[dict[str, Any]], source: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for it in items:
        m = re.search(r"(\d{4}-\d{2}-\d{2})\s*(\d{2}:\d{2}(?::\d{2})?)", it["text"])
        if not m:
            continue
        tx_date = m.group(1)
        tx_time = f"{m.group(1)} {m.group(2)}"
        y_ts = it["y"]
        tx_type = "买入"
        amt = None
        shares = None
        for other in items:
            if y_ts - 0.055 <= other["y"] <= y_ts + 0.015:
                if other["x"] < 0.18:
                    for kw in ("卖出", "买入", "定投", "分红", "转换"):
                        if kw in other["text"]:
                            tx_type = kw
                            break
                if other["x"] > 0.55:
                    if "元" in other["text"]:
                        amt = parse_num(other["text"])
                    elif "份" in other["text"]:
                        shares = parse_num(other["text"])
        if amt is not None or shares is not None:
            records.append(self_heal_transaction({
                "tx_date": tx_date,
                "tx_time": tx_time,
                "tx_type": normalize_tx_type(tx_type),
                "amount": amt,
                "shares": shares,
                "nav": None,
                "fee": 0.0,
                "status": "确认成功",
                "source": source,
                "note": "列表截图识别（建议补充确认净值/份额）",
                "warnings": ["来自列表截图，缺少确认净值与手续费，请补全或点击“查当日净值”"],
            }))
    return records


def parse_pdf_bytes(data: bytes, filename: str = "statement.pdf") -> dict[str, Any]:
    """Parse official Ant Fortune / fund company PDF transaction statement."""
    texts: list[str] = []
    if pdfplumber is not None:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page in pdf.pages:
                t = page.extract_text() or ""
                if t:
                    texts.append(t)
                for tbl in page.extract_tables() or []:
                    for row in tbl:
                        if row:
                            texts.append(" ".join(str(c or "").strip() for c in row))
    elif PdfReader is not None:
        reader = PdfReader(io.BytesIO(data))
        for page in reader.pages:
            texts.append(page.extract_text() or "")
    else:
        raise RuntimeError("未安装 PDF 解析库 (pdfplumber / pypdf)")

    raw_text = "\n".join(texts)
    records = parse_free_text(raw_text, source=f"pdf:{filename}")
    return {"raw_text": raw_text, "records": records}
