"""Optional idempotent local seeder: loads any crawled JSON files placed in data/seed_crawled/."""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import db, importers, nav_service

BASE_DIR = Path(__file__).resolve().parent.parent
SEED_DIR = BASE_DIR / "data" / "seed_crawled"


def seed_initial_funds(db_path: Path = db.DB_PATH) -> dict:
    db.init_db(db_path)
    if not SEED_DIR.exists():
        return {}

    existing = {(f["code"] or f["name"]): f for f in db.list_funds(db_path)}
    report = {}

    for json_file in sorted(SEED_DIR.glob("*.json")):
        raw = json.loads(json_file.read_text(encoding="utf-8"))
        if not isinstance(raw, list) or not raw:
            continue
        parsed = importers.parse_crawled_json_records(raw, source="local_seed")
        fund_name = next((r.get("fund_name") for r in parsed if r.get("fund_name")), json_file.stem)
        code_m = re.search(r"(\d{6})", json_file.stem)
        code = code_m.group(1) if code_m else ""
        key = code or fund_name

        if key in existing:
            fund = existing[key]
        else:
            nav = None
            nav_date = ""
            pct = None
            if code:
                try:
                    nv = nav_service.fetch_latest_nav(code)
                    nav = nv["latest_nav"]
                    nav_date = nv["latest_nav_date"]
                    pct = nv["latest_nav_change_pct"]
                except Exception:
                    pass
            fund = db.create_fund(
                name=fund_name,
                code=code,
                latest_nav=nav,
                latest_nav_date=nav_date,
                latest_nav_change_pct=pct,
                db_path=db_path,
            )
            existing[key] = fund

        res = db.bulk_insert_transactions(fund["id"], parsed, skip_duplicates=True, db_path=db_path)
        report[key] = {"fund_id": fund["id"], "name": fund["name"], **res}

    return report


if __name__ == "__main__":
    print(json.dumps(seed_initial_funds(), ensure_ascii=False, indent=2))
