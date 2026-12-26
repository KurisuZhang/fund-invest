"""Local HTTP server (REST API + Static Frontend SPA) for Fund True Cost Tracker."""

from __future__ import annotations

import email.parser
import email.policy
import io
import json
import mimetypes
import socket
import sys
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import db, engine, importers, nav_service, oppo_sync

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"


import subprocess


def _get_lan_ip() -> str:
    # Prefer macOS physical Wi-Fi/Ethernet interface over VPN virtual tun (198.18.x.x)
    for iface in ("en0", "en1"):
        try:
            ip = subprocess.check_output(["ipconfig", "getifaddr", iface], stderr=subprocess.DEVNULL, text=True).strip()
            if ip and not ip.startswith("198.18."):
                return ip
        except Exception:
            continue
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _attach_duplicate_flags(fund_id: int, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    order_ids, fps = db.get_existing_fingerprints(fund_id)
    for r in records:
        oid = str(r.get("order_id") or "").strip()
        r["is_duplicate"] = bool((oid and oid in order_ids) or db.make_fingerprint(r) in fps)
    return records


class FundRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # Clean concise logging
        sys.stderr.write(f"[API] {self.address_string()} - {format % args}\n")

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, data: bytes, content_type: str, filename: str | None = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if filename:
            quoted = urllib.parse.quote(filename)
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quoted}")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _read_multipart(self) -> tuple[dict[str, str], dict[str, tuple[str, bytes]]]:
        content_type = self.headers.get("Content-Type", "")
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        raw_msg = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
        msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(raw_msg)
        fields: dict[str, str] = {}
        files: dict[str, tuple[str, bytes]] = {}
        if msg.is_multipart():
            for part in msg.iter_parts():
                name = part.get_param("name", header="content-disposition")
                if not name:
                    continue
                filename = part.get_filename()
                payload = part.get_payload(decode=True) or b""
                if filename:
                    files[name] = (filename, payload)
                else:
                    fields[name] = payload.decode("utf-8", errors="ignore")
        return fields, files

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        try:
            if path == "/api/health":
                self._send_json({"ok": True, "lan_ip": _get_lan_ip()})
                return

            if path == "/api/overview":
                scope = (qs.get("scope") or ["current"])[0]
                funds = db.list_funds()
                items = []
                tot_net = 0.0
                tot_mv = 0.0
                tot_pnl = 0.0
                tot_t_pnl = 0.0
                tot_buy = 0.0
                tot_sell = 0.0
                has_all_mv = True

                for f in funds:
                    txs = db.list_transactions(f["id"])
                    eff_nav = f["manual_nav"] if f["manual_nav"] is not None else f["latest_nav"]
                    an = engine.analyze_fund(txs, eff_nav, scope=scope)
                    m = an["metrics"]
                    tot_net += m["net_invested"]
                    tot_buy += m["total_buy"]
                    tot_sell += m["total_sell"]
                    tot_t_pnl += m["lifo_realized_pnl"]
                    if m["market_value"] is not None:
                        tot_mv += m["market_value"]
                        tot_pnl += m["true_pnl"] or 0.0
                    elif m["current_shares"] > 0:
                        has_all_mv = False
                    items.append({
                        "fund": f,
                        "analysis": {
                            "scope": an["scope"],
                            "has_closed_cycles": an["has_closed_cycles"],
                            "cycle_count": an["cycle_count"],
                            "current_cycle": an["current_cycle"],
                            "historical_closed_pnl": an["historical_closed_pnl"],
                            "inactive_tx_count": an["inactive_tx_count"],
                            "metrics": {k: v for k, v in m.items() if k not in ("t_rounds", "open_lots", "running_map")},
                        },
                    })

                tot_roi = (tot_pnl / tot_net * 100.0) if (has_all_mv and tot_net > 1e-2) else None
                self._send_json({
                    "scope": scope,
                    "summary": {
                        "fund_count": len(funds),
                        "total_buy": round(tot_buy, 2),
                        "total_sell": round(tot_sell, 2),
                        "total_net_invested": round(tot_net, 2),
                        "total_market_value": round(tot_mv, 2) if has_all_mv else None,
                        "total_true_pnl": round(tot_pnl, 2) if has_all_mv else None,
                        "total_true_roi_pct": round(tot_roi, 2) if tot_roi is not None else None,
                        "total_lifo_realized_pnl": round(tot_t_pnl, 2),
                    },
                    "funds": items,
                })
                return

            if path.startswith("/api/funds/"):
                parts = [p for p in path.split("/") if p]
                # /api/funds/{id}
                if len(parts) == 3:
                    fid = int(parts[2])
                    scope = (qs.get("scope") or ["current"])[0]
                    fund = db.get_fund(fid)
                    if not fund:
                        self._send_json({"error": "基金不存在"}, 404)
                        return
                    txs = db.list_transactions(fid)
                    eff_nav = fund["manual_nav"] if fund["manual_nav"] is not None else fund["latest_nav"]
                    an = engine.analyze_fund(txs, eff_nav, scope=scope)
                    rmap = an["metrics"].pop("running_map", {})
                    enriched_txs = []
                    for tx in reversed(txs):
                        r = rmap.get(tx["id"]) or {}
                        enriched_txs.append({
                            **tx,
                            "share_delta": r.get("share_delta"),
                            "cash_flow": r.get("cash_flow"),
                            "cum_shares": r.get("cum_shares"),
                            "cum_net_invested": r.get("cum_net_invested"),
                        })
                    self._send_json({"fund": fund, "analysis": an, "transactions": enriched_txs})
                    return

                # /api/funds/{id}/export/excel
                if len(parts) == 5 and parts[3] == "export" and parts[4] == "excel":
                    fid = int(parts[2])
                    scope = (qs.get("scope") or ["current"])[0]
                    fname, xls_bytes = db.export_fund_excel(fid, scope=scope)
                    self._send_bytes(
                        xls_bytes,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        filename=fname,
                    )
                    return

            if path == "/api/search-fund":
                q = (qs.get("q") or [""])[0]
                self._send_json({"items": nav_service.search_funds(q)})
                return

            if path == "/api/nav-by-date":
                code = (qs.get("code") or [""])[0]
                dt = (qs.get("date") or [""])[0]
                res = nav_service.fetch_nav_by_date(code, dt)
                self._send_json({"data": res})
                return

            if path == "/api/export/json":
                payload = json.dumps(db.export_all_json(), ensure_ascii=False, indent=2).encode("utf-8")
                self._send_bytes(payload, "application/json; charset=utf-8", filename="fund_ledger_backup.json")
                return

            if path.startswith("/api/oppo-sync/"):
                job_id = path.split("/")[-1]
                job = oppo_sync.get_job(job_id)
                if not job:
                    self._send_json({"error": "同步任务不存在"}, 404)
                    return
                self._send_json(job)
                return

            # Serve static frontend files
            rel = path.lstrip("/") or "index.html"
            file_path = (FRONTEND_DIR / rel).resolve()
            if not str(file_path).startswith(str(FRONTEND_DIR.resolve())) or not file_path.is_file():
                file_path = FRONTEND_DIR / "index.html"
            ctype, _ = mimetypes.guess_type(str(file_path))
            self._send_bytes(file_path.read_bytes(), ctype or "application/octet-stream")
        except Exception as e:
            self._send_json({"error": str(e)}, 500)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/funds":
                body = self._read_json()
                name = str(body.get("name") or "").strip()
                if not name:
                    self._send_json({"error": "基金名称不能为空"}, 400)
                    return
                code = str(body.get("code") or "").strip()
                latest_nav = body.get("latest_nav")
                latest_nav_date = str(body.get("latest_nav_date") or "")
                change_pct = body.get("latest_nav_change_pct")
                if code and latest_nav is None:
                    try:
                        nv = nav_service.fetch_latest_nav(code)
                        latest_nav = nv["latest_nav"]
                        latest_nav_date = nv["latest_nav_date"]
                        change_pct = nv["latest_nav_change_pct"]
                    except Exception:
                        pass
                fund = db.create_fund(
                    name=name,
                    code=code,
                    latest_nav=latest_nav,
                    latest_nav_date=latest_nav_date,
                    latest_nav_change_pct=change_pct,
                    notes=str(body.get("notes") or ""),
                )
                self._send_json({"fund": fund}, 201)
                return

            if path == "/api/refresh-all-nav":
                funds = db.list_funds()
                updated = []
                errors = []
                for f in funds:
                    if not f.get("code"):
                        continue
                    try:
                        nv = nav_service.fetch_latest_nav(f["code"], force=True)
                        db.update_fund(f["id"], {
                            "latest_nav": nv["latest_nav"],
                            "latest_nav_date": nv["latest_nav_date"],
                            "latest_nav_change_pct": nv["latest_nav_change_pct"],
                        })
                        updated.append({"fund_id": f["id"], **nv})
                    except Exception as e:
                        errors.append({"fund_id": f["id"], "error": str(e)})
                self._send_json({"updated": updated, "errors": errors})
                return

            parts = [p for p in path.split("/") if p]
            # /api/funds/{id}/refresh-nav
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "funds" and parts[3] == "refresh-nav":
                fid = int(parts[2])
                fund = db.get_fund(fid)
                if not fund:
                    self._send_json({"error": "基金不存在"}, 404)
                    return
                if not fund.get("code"):
                    self._send_json({"error": "请先绑定 6 位基金代码"}, 400)
                    return
                nv = nav_service.fetch_latest_nav(fund["code"], force=True)
                updated = db.update_fund(fid, {
                    "latest_nav": nv["latest_nav"],
                    "latest_nav_date": nv["latest_nav_date"],
                    "latest_nav_change_pct": nv["latest_nav_change_pct"],
                })
                self._send_json({"fund": updated, "nav_info": nv})
                return

            # /api/funds/{id}/transactions
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "funds" and parts[3] == "transactions":
                fid = int(parts[2])
                body = self._read_json()
                rec = importers.self_heal_transaction(body)
                tx = db.insert_transaction(fid, rec)
                self._send_json({"transaction": tx}, 201)
                return

            # /api/funds/{id}/import/preview
            if len(parts) == 5 and parts[0] == "api" and parts[1] == "funds" and parts[3] == "import" and parts[4] == "preview":
                fid = int(parts[2])
                ctype = self.headers.get("Content-Type", "")
                raw_text = ""
                records: list[dict[str, Any]] = []

                if "multipart/form-data" in ctype:
                    fields, files = self._read_multipart()
                    if "file" in files:
                        fname, fbytes = files["file"]
                        lower = fname.lower()
                        if lower.endswith((".xlsx", ".xlsm")):
                            records = importers.parse_excel_bytes(fbytes, fname)
                        elif lower.endswith(".csv"):
                            records = importers.parse_csv_bytes(fbytes, fname)
                        elif lower.endswith(".pdf"):
                            res = importers.parse_pdf_bytes(fbytes, fname)
                            raw_text = res["raw_text"]
                            records = res["records"]
                        elif lower.endswith((".png", ".jpg", ".jpeg", ".webp", ".heic", ".bmp")):
                            res = importers.parse_image_bytes(fbytes, fname)
                            raw_text = res["raw_text"]
                            records = res["records"]
                        elif lower.endswith(".json"):
                            obj = json.loads(fbytes.decode("utf-8"))
                            if isinstance(obj, list):
                                records = importers.parse_crawled_json_records(obj, source=f"json:{fname}")
                            elif isinstance(obj, dict) and "transactions" in obj:
                                records = [importers.self_heal_transaction(x) for x in obj["transactions"]]
                        else:
                            raise ValueError(f"暂不支持的文件格式: {fname}")
                    elif fields.get("text"):
                        records = importers.parse_free_text(fields["text"])
                else:
                    body = self._read_json()
                    if body.get("text"):
                        records = importers.parse_free_text(str(body["text"]))
                    elif body.get("image_base64"):
                        import base64
                        b64 = str(body["image_base64"]).split(",")[-1]
                        res = importers.parse_image_bytes(base64.b64decode(b64), body.get("filename") or "paste.png")
                        raw_text = res["raw_text"]
                        records = res["records"]

                _attach_duplicate_flags(fid, records)
                self._send_json({"records": records, "raw_text": raw_text})
                return

            # /api/funds/{id}/import/commit
            if len(parts) == 5 and parts[0] == "api" and parts[1] == "funds" and parts[3] == "import" and parts[4] == "commit":
                fid = int(parts[2])
                body = self._read_json()
                rows = body.get("records") or []
                skip_dup = bool(body.get("skip_duplicates", True))
                cleaned = [importers.self_heal_transaction(r) for r in rows]
                res = db.bulk_insert_transactions(fid, cleaned, skip_duplicates=skip_dup)
                self._send_json(res)
                return

            # /api/funds/{id}/oppo-sync
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "funds" and parts[3] == "oppo-sync":
                fid = int(parts[2])
                body = self._read_json()
                mode = str(body.get("mode") or "incremental")
                job = oppo_sync.start_sync_job(fid, mode=mode)
                self._send_json(job, 202)
                return

            # /api/import/backup-json (restore full JSON backup)
            if path == "/api/import/backup-json":
                body = self._read_json()
                funds_in = body.get("funds") or []
                restored_funds = 0
                restored_txs = 0
                existing = {f["code"] or f["name"]: f for f in db.list_funds()}
                for f in funds_in:
                    key = f.get("code") or f.get("name")
                    if key in existing:
                        target = existing[key]
                    else:
                        target = db.create_fund(
                            name=f["name"],
                            code=f.get("code") or "",
                            latest_nav=f.get("latest_nav"),
                            latest_nav_date=f.get("latest_nav_date") or "",
                            latest_nav_change_pct=f.get("latest_nav_change_pct"),
                            notes=f.get("notes") or "",
                        )
                        restored_funds += 1
                    res = db.bulk_insert_transactions(target["id"], f.get("transactions") or [], skip_duplicates=True)
                    restored_txs += res["inserted"]
                self._send_json({"restored_funds": restored_funds, "restored_txs": restored_txs})
                return

            self._send_json({"error": "Not Found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 400)

    def do_PUT(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        try:
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "funds":
                fid = int(parts[2])
                body = self._read_json()
                updated = db.update_fund(fid, body)
                if not updated:
                    self._send_json({"error": "基金不存在"}, 404)
                    return
                self._send_json({"fund": updated})
                return

            if len(parts) == 3 and parts[0] == "api" and parts[1] == "transactions":
                tid = int(parts[2])
                body = self._read_json()
                updated = db.update_transaction(tid, body)
                if not updated:
                    self._send_json({"error": "记录不存在"}, 404)
                    return
                self._send_json({"transaction": updated})
                return

            self._send_json({"error": "Not Found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 400)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        try:
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "funds":
                ok = db.delete_fund(int(parts[2]))
                self._send_json({"deleted": ok})
                return
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "transactions":
                ok = db.delete_transaction(int(parts[2]))
                self._send_json({"deleted": ok})
                return
            self._send_json({"error": "Not Found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 400)


def run_server(host: str = "0.0.0.0", port: int = 8788) -> None:
    db.init_db()
    server = ThreadingHTTPServer((host, port), FundRequestHandler)
    lan_ip = _get_lan_ip()
    print(f"==========================================")
    print(f"  基金真实持仓成本看板 已启动!")
    print(f"  本机访问:   http://127.0.0.1:{port}")
    print(f"  局域网手机: http://{lan_ip}:{port}")
    print(f"==========================================", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭服务...")
        server.server_close()


if __name__ == "__main__":
    p = int(sys.argv[1]) if len(sys.argv) > 1 else 8788
    run_server(port=p)
