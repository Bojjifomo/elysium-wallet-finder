"""Read side of the wallet database: what the Streamlit app and the CLI show.

Everything here takes an open connection (db.connect()) and returns plain
dicts / lists.
"""
import json
import re
import threading
import time

import config
import metrics as M
from db import get_meta, set_meta

ADDR_RE = re.compile(r"0x[0-9a-fA-F]{40}")
VIEWS = ("raw", "real", "d1raw", "d1real")
SETTING_KEYS = ("RPC_URL", "CALL_RPC_URL", "VERCEL_PUBLISH_URL", "VERCEL_BLOB_TOKEN", "BACKFILL_DAYS", "METRIC_DAYS", "ACTIVE_DAYS",
                "SELL_SLIPPAGE_PCT", "MIN_CLOSED", "MULTIDAY_HOURS", "EARLY_MINUTES", "SCORE_POSITIONS_PER_RUN",
                "HISTORY_POSITIONS_PER_RUN", "PRICE_BOTS", "RPC_WORKERS", "SYNC_MINUTES", "PUBLISH_MINUTES",
                "RPC_CALLS_PER_DAY", "CALL_SPLIT")
SECRET_KEYS = ("RPC_URL", "CALL_RPC_URL", "VERCEL_PUBLISH_URL", "VERCEL_BLOB_TOKEN")
_cache = {}
_cache_lock = threading.Lock()


def holdings(w, m, eth_usd):
    """Net worth (ETH + USDG in the wallet + its open positions) and ROI the way
    RH Discovery reads it: the window's PnL over that net worth."""
    worth = (w["eth_bal"] or 0) * eth_usd + (w["usd_bal"] or 0) + (m.get("open_now") or 0)
    return {"worth": worth, "roi_nw": m["net"] / worth * 100 if worth >= 1 else None}


def wallet_rows(con, view, kind=None):
    """Scored wallets for one view (all, or one player class ranked on its own),
    plus labels and how close each is to the nearest reference wallet of its class."""
    scored_at = get_meta(con, "scored_at")
    labels_v = con.execute("SELECT COUNT(*), MAX(added), COUNT(ref), GROUP_CONCAT(ref) FROM labels").fetchone()
    slf_v = con.execute("SELECT COUNT(*), MAX(computed_at) FROM slf_ranks").fetchone()
    key = (view, kind, scored_at, tuple(labels_v), tuple(slf_v))
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    eth_usd = get_meta(con, "eth_usd") or 0
    labels = {r["addr"]: dict(r) for r in con.execute("SELECT * FROM labels")}
    slf = {}
    names = pool_names(con, {v["pool"] for v in slf.values()})
    rows, raw_metrics = [], []
    for r in con.execute("SELECT addr, data, eth_bal, usd_bal, first_seen, last_seen FROM wallets "
                         "WHERE data IS NOT NULL"):
        d = json.loads(r["data"])
        m = d.get(view)
        if not m:
            continue
        lab = labels.get(r["addr"], {})
        best = slf.get(r["addr"])
        rows.append({**m, **holdings(r, m, eth_usd), "kind": m.get("kind") or "degen", "addr": r["addr"],
                     "first_seen": r["first_seen"], "last_seen": r["last_seen"], "label": lab.get("label"),
                     "notes": lab.get("notes"), "starred": bool(lab.get("starred")), "ref": lab.get("ref"),
                     "slf": {**best, "pair": names.get(best["pool"])} if best else None})
        raw_metrics.append(d.get("raw") or m)
    # closest reference wallet of the same class (no reference yet: closest starred/labelled wallet)
    feats = M.feature_matrix(raw_metrics)
    name_of = lambda i: rows[i]["label"] or rows[i]["addr"][:8]  # noqa: E731
    refs = {k: [i for i, r in enumerate(rows) if r["ref"] == k] for k in M.KINDS}
    marked = [i for i, r in enumerate(rows) if r["starred"] or r["label"]]
    for i, row in enumerate(rows):
        best = None
        for j in (refs.get(row["kind"]) or marked):
            if j == i:
                continue
            s = M.similarity(feats[i], feats[j])
            if best is None or s > best[1]:
                best = (name_of(j), s)
        row["sim_label"], row["sim_pct"] = best if best else (None, None)
        row["sim_ref"] = bool(refs.get(row["kind"]))
    keep = [i for i, r in enumerate(rows) if kind is None or r["kind"] == kind]
    rows, feats = [rows[i] for i in keep], [feats[i] for i in keep]
    order = sorted(range(len(rows)), key=lambda i: -rows[i]["score"])
    rows, feats = [rows[i] for i in order], [feats[i] for i in order]
    for n, row in enumerate(rows, 1):
        row["rank"] = n
    with _cache_lock:
        if len(_cache) > 16:
            _cache.clear()
        _cache[key] = (rows, feats)
    return rows, feats


def _calls_today(con):
    u = get_meta(con, "rpc_usage") or {}
    return u.get("calls", 0) if u.get("day") == time.strftime("%Y-%m-%d", time.gmtime()) else 0


def status(con):
    cfg = config.load_env()
    n = lambda q: con.execute(q).fetchone()[0]  # noqa: E731
    data_from = get_meta(con, "data_from_ts")
    kinds = {k: 0 for k in M.KINDS}
    for r in con.execute("SELECT data FROM wallets WHERE data IS NOT NULL"):
        k = (json.loads(r[0]).get("raw") or {}).get("kind") or "degen"
        kinds[k] = kinds.get(k, 0) + 1
    return {
        "discovered": n("SELECT COUNT(*) FROM wallets"),
        "scored": n("SELECT COUNT(*) FROM wallets WHERE score IS NOT NULL"),
        "kinds": kinds, "multiday_hours": float(cfg["MULTIDAY_HOURS"]), "active_days": float(cfg["ACTIVE_DAYS"]),
        "rank_version": get_meta(con, "rank_version"), "rank_current": M.RANK_VERSION,
        "rated": get_meta(con, "rated") or 0, "queue": get_meta(con, "price_queue") or 0,
        "history_queue": get_meta(con, "history_queue") or 0, "launch": config.CHAIN_LAUNCH_TS,
        "rpc_today": _calls_today(con), "rpc_cap": int(float(cfg.get("RPC_CALLS_PER_DAY") or 0)),
        "positions": n("SELECT COUNT(*) FROM positions"),
        "pools": n("SELECT COUNT(*) FROM pools"),
        "synced_at": get_meta(con, "synced_at"), "scored_at": get_meta(con, "scored_at"),
        "data_from": data_from, "metric_days": float(cfg["METRIC_DAYS"]),
        "backfill_days": float(cfg["BACKFILL_DAYS"]),
        "eth_usd": get_meta(con, "eth_usd"), "hype_error": get_meta(con, "hype_error") or "",
        "sell_fee": get_meta(con, "avg_sell_fee"),
        "slippage": float(cfg["SELL_SLIPPAGE_PCT"]),
        "rpc": config.mask(cfg["RPC_URL"]), "has_rpc": bool(cfg["RPC_URL"]),
        "call_rpc": config.mask(cfg["CALL_RPC_URL"]), "rpc_source": cfg["RPC_SOURCE"],
        "has_lpagent_key": False, "has_publish": bool(cfg["VERCEL_PUBLISH_URL"] or cfg["VERCEL_BLOB_TOKEN"]),
        "published": get_meta(con, "published"), "publish_error": get_meta(con, "publish_error"),
        "smart_lp": {"url": "", "db": False, "saved": 0, "ranked": 0},
        "skipped_mods": get_meta(con, "skipped_mods") or 0,
        "early": n("SELECT COUNT(*) FROM positions WHERE early=1"),
        "creator_pools": n("SELECT COUNT(*) FROM pools WHERE creator_fee=1"),
        "settings": {k: (cfg[k] if k not in SECRET_KEYS else "") for k in SETTING_KEYS},
        "now": int(time.time()),
    }


def pool_names(con, pool_ids):
    """{pool id: 'TOKEN/USDG'} for pools we have indexed."""
    ids = list(pool_ids)
    if not ids:
        return {}
    tok = {r[0]: r[1] for r in con.execute("SELECT addr, symbol FROM tokens")}
    out = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for r in con.execute(f"SELECT id, c0, c1 FROM pools WHERE id IN ({','.join('?' * len(part))})", part):
            out[r[0]] = f"{tok.get(r[1]) or r[1][:6]}/{tok.get(r[2]) or r[2][:6]}"
    return out


def wallet_detail(con, addr):
    pos = []
    tok = {r["addr"]: dict(r) for r in con.execute("SELECT addr, symbol FROM tokens")}
    pools = {r["id"]: dict(r) for r in con.execute("SELECT id, c0, c1, fee FROM pools")}
    for r in con.execute("""SELECT token_id, pool, tl, tu, open_block, open_ts, close_ts, minted, valued, dep_usd, wd_usd,
                            fee_usd, now_usd, pnl_usd, cost_usd, single, eth_pair, launch FROM positions
                            WHERE owner=? ORDER BY open_ts DESC LIMIT 300""", (addr,)):
        p = dict(r)
        pl = pools.get(p["pool"]) or {}
        p["pair"] = "/".join((tok.get(pl.get(c)) or {}).get("symbol") or "?" for c in ("c0", "c1"))
        p["fee_tier"] = pl.get("fee")
        p["range"] = None if p["tu"] is None or p["tl"] is None else M.range_pct(p)  # not read from the chain yet
        pos.append(p)
    w = con.execute("SELECT * FROM wallets WHERE addr=?", (addr,)).fetchone()
    lab = con.execute("SELECT * FROM labels WHERE addr=?", (addr,)).fetchone()
    slf = [dict(r) for r in con.execute("SELECT * FROM slf_ranks WHERE addr=? ORDER BY rank, pnl_usd DESC",
                                        (addr,))]
    names = pool_names(con, {r["pool"] for r in slf})
    for r in slf:
        r["pair"] = names.get(r["pool"])
    metrics = json.loads(w["data"]) if w and w["data"] else None
    eth_usd = get_meta(con, "eth_usd") or 0
    for m in (metrics or {}).values():
        m.update(holdings(w, m, eth_usd))
    return {"addr": addr, "positions": pos, "wallet": dict(w) if w else None, "smart_lp": slf, "metrics": metrics,
            "label": dict(lab) if lab else None,
            "explorer": f"{config.EXPLORER}/address/{addr}"}


def import_text(con, text, source):
    """Lines like '0xabc…', '0xabc…,label' or a pasted LP Agent table: every
    address found is saved; text after it on the same line becomes the label."""
    added = 0
    now = int(time.time())
    for line in text.splitlines():
        m = ADDR_RE.search(line)
        if not m:
            continue
        rest = line[m.end():]
        rest = re.sub(r"https?://\S+", "", rest)
        rest = re.sub(r"0x[0-9a-fA-F.…]+", "", rest)
        label = re.sub(r"\b(ROBINHOOD|SOL)\b", "", rest).strip(" ,;\t|-") or None
        con.execute("""INSERT INTO labels(addr, label, starred, source, added) VALUES(?,?,1,?,?)
                       ON CONFLICT(addr) DO UPDATE SET label=COALESCE(excluded.label, labels.label),
                       starred=1""", (m.group(0).lower(), label[:60] if label else None, source, now))
        added += 1
    con.commit()
    return {"ok": True, "added": added}


def similar(con, addr, view):
    addr = addr.lower()
    if not ADDR_RE.fullmatch(addr):
        return {"error": "Paste a wallet address (0x + 40 hex)."}
    rows, feats = wallet_rows(con, view if view in VIEWS else "raw")
    idx = next((i for i, r in enumerate(rows) if r["addr"] == addr), None)
    if idx is None:
        return {"error": "That wallet isn't scored yet (it needs a few closed, priced positions). "
                         "Star it so it gets priced first on the next run."}
    out = []
    for i, r in enumerate(rows):
        if i != idx:
            out.append({**r, "sim": M.similarity(feats[idx], feats[i])})
    out.sort(key=lambda r: -r["sim"])
    return {"target": rows[idx], "rows": out[:100]}


def presets(con):
    """Filter presets saved from the app: [{name, filters, sort}]."""
    return get_meta(con, "presets") or []


def save_presets(con, items):
    set_meta(con, "presets", items)
    con.commit()


def set_label(con, addr, label=None, notes=None, starred=None, source="manual", ref=None):
    """Upsert one watchlist row; None leaves a field as it is. ref: 'multiday' |
    'degen' makes it a reference wallet of that class, '' stops that."""
    addr = addr.lower()
    if not ADDR_RE.fullmatch(addr):
        raise ValueError("bad address")
    if ref not in (None, "", *M.KINDS):
        raise ValueError("bad reference class")
    con.execute("""INSERT INTO labels(addr, label, notes, starred, source, added, ref) VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(addr) DO UPDATE SET label=COALESCE(excluded.label, labels.label),
                   notes=COALESCE(excluded.notes, labels.notes),
                   starred=COALESCE(?, labels.starred),
                   ref=CASE WHEN ? IS NULL THEN labels.ref ELSE NULLIF(?, '') END""",
                (addr, label, notes, 1 if starred else 0, source, int(time.time()), ref or None,
                 None if starred is None else (1 if starred else 0), ref, ref))
    con.commit()


def delete_label(con, addr):
    con.execute("DELETE FROM labels WHERE addr=?", (addr.lower(),))
    con.commit()


def filter_rows(con, rows, copyable=False, min_size=0, min_win=0, pool=None):
    """Filter ranked wallet rows by copyability, size, win rate, or active pool/symbol."""
    out = rows
    if copyable:
        out = [r for r in out if r.get("copy") == "✓"]
    if min_size and min_size > 0:
        out = [r for r in out if (r.get("size") or 0) >= min_size]
    if min_win and min_win > 0:
        out = [r for r in out if (r.get("win") or 0) >= min_win]
    if pool:
        q = pool.strip().lower()
        if q.startswith("0x"):
            pool_ids = {r[0] for r in con.execute("SELECT id FROM pools WHERE LOWER(id)=?", (q,))}
        else:
            pool_ids = {r[0] for r in con.execute(
                """SELECT p.id FROM pools p
                   LEFT JOIN tokens t0 ON t0.addr = p.c0
                   LEFT JOIN tokens t1 ON t1.addr = p.c1
                   WHERE LOWER(IFNULL(t0.symbol,'')) LIKE ? OR LOWER(IFNULL(t1.symbol,'')) LIKE ?""",
                (f"%{q}%", f"%{q}%"),
            )}
        if not pool_ids:
            return []
        ph = ",".join("?" * len(pool_ids))
        owners = {r[0] for r in con.execute(
            f"SELECT DISTINCT owner FROM positions WHERE pool IN ({ph}) AND owner IS NOT NULL",
            tuple(pool_ids),
        )}
        out = [r for r in out if r["addr"] in owners]
    return out


def db_stats(con):
    """Diagnostics on wallets.db: table sizes, pricing breakdown, oracle cache, and indexes."""
    n = lambda q: con.execute(q).fetchone()[0]  # noqa: E731
    db_file = None
    for _, name, path in con.execute("PRAGMA database_list"):
        if name == "main" and path:
            db_file = path
    import os
    size_mb = round(os.path.getsize(db_file) / (1024 * 1024), 2) if db_file and os.path.exists(db_file) else None
    ev_states = {str(r[0]): r[1] for r in con.execute("SELECT v_state, COUNT(*) FROM events GROUP BY v_state")}
    pos_states = {str(r[0]): r[1] for r in con.execute("SELECT valued, COUNT(*) FROM positions GROUP BY valued")}
    indexes = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {
        "db_file": db_file,
        "size_mb": size_mb,
        "tables": {
            "events": n("SELECT COUNT(*) FROM events"),
            "transfers": n("SELECT COUNT(*) FROM transfers"),
            "positions": n("SELECT COUNT(*) FROM positions"),
            "wallets": n("SELECT COUNT(*) FROM wallets"),
            "wallets_scored": n("SELECT COUNT(*) FROM wallets WHERE score IS NOT NULL"),
            "pools": n("SELECT COUNT(*) FROM pools"),
            "tokens": n("SELECT COUNT(*) FROM tokens"),
            "eth_prices_buckets": n("SELECT COUNT(*) FROM eth_prices"),
            "labels": n("SELECT COUNT(*) FROM labels"),
        },
        "events_by_v_state": {
            "unpriced_0": ev_states.get("0", 0),
            "priced_1": ev_states.get("1", 0),
            "unpriceable_2": ev_states.get("2", 0),
        },
        "positions_by_valued": {
            "unpriced_0": pos_states.get("0", 0),
            "priced_1": pos_states.get("1", 0),
            "unpriceable_2": pos_states.get("2", 0),
            "launch_flagged": n("SELECT COUNT(*) FROM positions WHERE IFNULL(launch, 0) = 1"),
        },
        "rpc_today": _calls_today(con),
        "price_queue": get_meta(con, "price_queue") or 0,
        "history_queue": get_meta(con, "history_queue") or 0,
        "indexes": indexes,
    }
