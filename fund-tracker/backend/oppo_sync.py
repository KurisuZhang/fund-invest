"""Background runner for live one-click OPPO Screen Mirroring sync (full or incremental)."""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import db, importers

BASE_DIR = Path(__file__).resolve().parent.parent
CRAWLER_BIN = BASE_DIR / "tools" / "oppo_crawler"

_JOBS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()


def start_sync_job(fund_id: int, mode: str = "incremental", max_items: int = 200) -> dict[str, Any]:
    if not CRAWLER_BIN.exists():
        raise RuntimeError("OPPO 投屏同步组件尚未编译")

    fund = db.get_fund(fund_id)
    if not fund:
        raise ValueError("目标基金不存在")

    with _LOCK:
        for j in _JOBS.values():
            if j["status"] == "running":
                raise RuntimeError("当前已有一个 OPPO 投屏同步任务正在运行，请等待完成")

        job_id = uuid.uuid4().hex[:10]
        job = {
            "job_id": job_id,
            "fund_id": fund_id,
            "fund_name": fund["name"],
            "mode": mode,
            "status": "running",
            "started_at": time.time(),
            "finished_at": None,
            "logs": [],
            "crawled_count": 0,
            "records": [],
            "error": None,
        }
        _JOBS[job_id] = job

    stop_ids = ""
    if mode == "incremental":
        order_ids, _ = db.get_existing_fingerprints(fund_id)
        stop_ids = ",".join(sorted(order_ids))

    t = threading.Thread(
        target=_run_job,
        args=(job_id, fund_id, max_items, stop_ids),
        daemon=True,
    )
    t.start()
    return get_job(job_id)


def _run_job(job_id: str, fund_id: int, max_items: int, stop_ids: str) -> None:
    tmp_out = Path(tempfile.gettempdir()) / f"oppo_sync_{job_id}.json"
    cmd = [str(CRAWLER_BIN), str(tmp_out), str(max_items)]
    if stop_ids:
        cmd.append(stop_ids)

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            ln = line.strip()
            if not ln:
                continue
            with _LOCK:
                job = _JOBS[job_id]
                job["logs"].append(ln)
                if len(job["logs"]) > 80:
                    job["logs"] = job["logs"][-80:]
                if ln.startswith("CRAWLED"):
                    job["crawled_count"] += 1

        rc = proc.wait()
        if rc != 0:
            err_msg = "OPPO 投屏同步失败"
            with _LOCK:
                logs = _JOBS[job_id]["logs"]
                if logs:
                    err_msg = logs[-1]
                _JOBS[job_id]["status"] = "failed"
                _JOBS[job_id]["error"] = err_msg
                _JOBS[job_id]["finished_at"] = time.time()
            return

        raw_list = json.loads(tmp_out.read_text(encoding="utf-8")) if tmp_out.exists() else []
        parsed = importers.parse_crawled_json_records(raw_list, source="oppo_sync")
        order_ids, fps = db.get_existing_fingerprints(fund_id)
        for rec in parsed:
            oid = rec.get("order_id") or ""
            rec["is_duplicate"] = bool((oid and oid in order_ids) or db.make_fingerprint(rec) in fps)

        with _LOCK:
            job = _JOBS[job_id]
            job["records"] = parsed
            job["crawled_count"] = len(parsed)
            job["status"] = "done"
            job["finished_at"] = time.time()
    except Exception as e:
        with _LOCK:
            _JOBS[job_id]["status"] = "failed"
            _JOBS[job_id]["error"] = str(e)
            _JOBS[job_id]["finished_at"] = time.time()
    finally:
        tmp_out.unlink(missing_ok=True)


def get_job(job_id: str) -> dict[str, Any] | None:
    with _LOCK:
        job = _JOBS.get(job_id)
        return dict(job) if job else None
