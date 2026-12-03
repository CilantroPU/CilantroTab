"""代理出口记录缓存：按代理链接存一份实测出口（IP/地区/时区/协议/加密）。

出口是代理的属性、不是环境的属性：多个环境共用一条代理只需测一次，
记录可复用于跟随代理解析、同出口检测与导出迁移。文件 proxy_exits.json，
键为规范化后的代理链接原文（strip 后）。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from . import paths

_LOCK = threading.RLock()
FRESH_SECONDS = 24 * 3600  # 24 小时内的记录视为新鲜（同出口比对/跟随复用）


def _file() -> Path:
    return paths.app_home() / "proxy_exits.json"


def _load() -> dict:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    paths.ensure_dirs()
    f = _file()
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def key_of(link: str) -> str:
    return (link or "").strip()


def get(link: str) -> dict | None:
    k = key_of(link)
    if not k:
        return None
    with _LOCK:
        rec = _load().get(k)
    return dict(rec) if isinstance(rec, dict) else None


def all_records() -> dict:
    with _LOCK:
        return {k: dict(v) for k, v in _load().items() if isinstance(v, dict)}


def put(link: str, record: dict) -> dict:
    """写入/覆盖一条记录（本机实测或拨测失败都走这里）。"""
    k = key_of(link)
    rec = dict(record)
    rec.setdefault("checked_at", int(time.time()))
    rec.setdefault("source", "local")
    with _LOCK:
        data = _load()
        data[k] = rec
        _save(data)
    return rec


def put_import(link: str, record: dict) -> dict:
    """导入包带回的记录：标 source=import；已有更新的本机记录时不覆盖。"""
    k = key_of(link)
    rec = dict(record)
    rec["source"] = "import"
    with _LOCK:
        data = _load()
        cur = data.get(k)
        if isinstance(cur, dict) and int(cur.get("checked_at") or 0) >= int(rec.get("checked_at") or 0):
            return dict(cur)
        data[k] = rec
        _save(data)
    return rec


def is_fresh(record: dict | None, max_age: int = FRESH_SECONDS) -> bool:
    if not record:
        return False
    return int(time.time()) - int(record.get("checked_at") or 0) <= max_age
