"""LP Smart Money Strategy DNA Decompiler (stdlib only).

Reverse-engineers how profitable LP wallets actually make money from `wallets.db`:
- Expectancy, Payoff Ratio, Recovery Math & Investor-A Trap detection
- Fee vs Price/IL PnL Attribution (PURE FEE FARMER vs DIRECTIONAL LUCKY)
- Range Width Distribution & Archetype (TIGHT SNIPER / ASYMMETRIC LADDER / MID-RANGE / WIDE)
- Hold Duration, Position Sizing, Early-Launch Habit & Top Pools
- Cohort Playbook aggregating the top consistent, non-trap wallets
"""
from __future__ import annotations

import math
import statistics
import time
from collections import defaultdict
from typing import Any

import chain


def _median(xs: list[float], default: float | None = None) -> float | None:
    vals = [float(x) for x in xs if x is not None and math.isfinite(float(x))]
    return statistics.median(vals) if vals else default


def _quantile(xs: list[float], q: float) -> float | None:
    vals = sorted(float(x) for x in xs if x is not None and math.isfinite(float(x)))
    if not vals:
        return None
    idx = max(0, min(len(vals) - 1, int(round((len(vals) - 1) * q))))
    return vals[idx]


def recovery_math(loss_pct: float | None) -> float:
    if loss_pct is None:
        return 0.0
    loss = abs(float(loss_pct))
    if loss <= 0.0:
        return 0.0
    if loss >= 100.0:
        return 9999.0
    return round((loss / (100.0 - loss)) * 100.0, 1)


def _range_pct(tl: int | None, tu: int | None) -> float | None:
    if tl is None or tu is None or tu <= tl:
        return None
    try:
        return float(chain.range_width_pct(int(tl), int(tu)))
    except Exception:
        return None


def _pool_label(con, pool_addr: str) -> str:
    if not pool_addr:
        return "?"
    row = con.execute(
        """SELECT t0.symbol, t1.symbol, p.fee
           FROM pools p
           LEFT JOIN tokens t0 ON LOWER(t0.addr) = LOWER(p.c0)
           LEFT JOIN tokens t1 ON LOWER(t1.addr) = LOWER(p.c1)
           WHERE LOWER(p.id) = LOWER(?)""",
        (pool_addr,),
    ).fetchone()
    if row and (row[0] or row[1]):
        s0, s1 = row[0] or "?", row[1] or "?"
        fee_s = f" {row[2]/10000:g}%" if row[2] else ""
        return f"{s0}/{s1}{fee_s}"
    return pool_addr[:10] + "…"


def wallet_strategy_dna(con, addr: str, days: int = 30, now: float | None = None) -> dict[str, Any]:
    """Decompile a single wallet's LP strategy DNA from valued positions in SQLite."""
    now_ts = float(now if now is not None else time.time())
    cut_ts = now_ts - max(1, int(days)) * 86400 if days and days > 0 else 0.0
    owner = str(addr or "").strip().lower()

    rows = con.execute(
        """SELECT token_id, pool, tl, tu, open_ts, close_ts, dep_usd, fee_usd,
                  pnl_usd, cost_usd, single, early, venue
           FROM positions
           WHERE LOWER(owner) = ?
             AND valued = 1
             AND COALESCE(launch, 0) = 0
             AND (close_ts IS NOT NULL AND close_ts >= ?)
           ORDER BY close_ts DESC""",
        (owner, cut_ts),
    ).fetchall()

    n = len(rows)
    if n == 0:
        return {
            "addr": owner,
            "days": days,
            "n_closed": 0,
            "verdict": "NO DATA",
            "alpha_source": "NO DATA",
            "range_archetype": "UNKNOWN",
            "investor_a_trap": False,
            "playbook_bullets": ["Belum ada posisi closed yang ter-valuasi pada window ini."],
        }

    wins = 0
    losses = 0
    win_usds: list[float] = []
    loss_usds: list[float] = []
    neg_pcts: list[float] = []
    ranges: list[float] = []
    holds_h: list[float] = []
    sizes: list[float] = []
    single_cnt = 0
    early_cnt = 0

    total_pnl = 0.0
    total_fee = 0.0
    by_pool: dict[str, dict[str, Any]] = defaultdict(lambda: {"n": 0, "pnl": 0.0, "fee": 0.0, "ranges": []})

    for r in rows:
        _, pool, tl, tu, open_ts, close_ts, dep_usd, fee_usd, pnl_usd, cost_usd, single, early, _ = r
        pnl = float(pnl_usd or 0.0)
        fee = float(fee_usd or 0.0)
        basis = float(cost_usd or dep_usd or 0.0)
        total_pnl += pnl
        total_fee += fee

        if pnl > 0:
            wins += 1
            win_usds.append(pnl)
        elif pnl < 0:
            losses += 1
            loss_usds.append(abs(pnl))
            if basis > 0:
                neg_pcts.append((pnl / basis) * 100.0)

        if basis > 0:
            sizes.append(basis)
        rp = _range_pct(tl, tu)
        if rp is not None and rp > 0:
            ranges.append(rp)
            by_pool[pool]["ranges"].append(rp)
        if open_ts and close_ts and close_ts > open_ts:
            holds_h.append((float(close_ts) - float(open_ts)) / 3600.0)
        if single:
            single_cnt += 1
        if early:
            early_cnt += 1

        bp = by_pool[pool]
        bp["n"] += 1
        bp["pnl"] += pnl
        bp["fee"] += fee

    win_rate = wins / n
    loss_rate = losses / n
    win_rate_pct = round(win_rate * 100.0, 1)
    avg_win = round(sum(win_usds) / len(win_usds), 2) if win_usds else 0.0
    avg_loss = round(sum(loss_usds) / len(loss_usds), 2) if loss_usds else 0.0
    payoff_ratio = round(avg_win / avg_loss, 2) if avg_loss > 0 else None
    expectancy_usd = round((win_rate * avg_win) - (loss_rate * avg_loss), 2)
    profit_factor = round(sum(win_usds) / sum(loss_usds), 2) if loss_usds and sum(loss_usds) > 0 else None
    worst_loss_pct = round(min(neg_pcts), 2) if neg_pcts else 0.0
    recov_pct = recovery_math(worst_loss_pct)

    investor_a_trap = bool(
        (win_rate_pct >= 65.0 and expectancy_usd < 0.0)
        or (payoff_ratio is not None and payoff_ratio < 0.5 and losses >= 2)
    )

    if investor_a_trap:
        exp_verdict = "INVESTOR-A TRAP (TAIL LOSS)"
    elif expectancy_usd > 0.0 and (payoff_ratio is None or payoff_ratio >= 1.0):
        exp_verdict = "ASYMMETRIC EDGE"
    elif expectancy_usd > 0.0:
        exp_verdict = "POSITIVE · WATCH TAIL LOSS"
    else:
        exp_verdict = "NEGATIVE EXPECTANCY"

    # Fee vs Price/IL Attribution
    price_il_pnl = round(total_pnl - total_fee, 2)
    if total_pnl <= 0:
        fee_share_pct = 0.0
        alpha_source = "BLEEDING"
    else:
        fee_share_pct = round(min(150.0, max(0.0, (total_fee / total_pnl) * 100.0)), 1)
        if fee_share_pct >= 70.0:
            alpha_source = "PURE FEE FARMER"
        elif fee_share_pct >= 35.0:
            alpha_source = "FEE + DIRECTIONAL"
        else:
            alpha_source = "DIRECTIONAL LUCKY"

    # Range Width & Shape DNA
    med_range = round(_median(ranges, 0.0) or 0.0, 2) if ranges else None
    pct_tight = round(sum(1 for x in ranges if x <= 5.0) / len(ranges) * 100.0, 1) if ranges else 0.0
    pct_mid = round(sum(1 for x in ranges if 5.0 < x <= 20.0) / len(ranges) * 100.0, 1) if ranges else 0.0
    pct_wide = round(sum(1 for x in ranges if x > 20.0) / len(ranges) * 100.0, 1) if ranges else 0.0
    pct_single = round((single_cnt / n) * 100.0, 1)
    pct_early = round((early_cnt / n) * 100.0, 1)

    if med_range is not None and med_range <= 6.0:
        archetype = "TIGHT SNIPER"
    elif pct_single >= 60.0:
        archetype = "ASYMMETRIC LADDER"
    elif med_range is not None and med_range <= 25.0:
        archetype = "MID-RANGE FARMER"
    else:
        archetype = "WIDE PASSIVE"

    med_hold = round(_median(holds_h, 0.0) or 0.0, 2) if holds_h else None
    p25_hold = round(_quantile(holds_h, 0.25) or 0.0, 2) if holds_h else None
    p75_hold = round(_quantile(holds_h, 0.75) or 0.0, 2) if holds_h else None
    med_size = round(_median(sizes, 0.0) or 0.0, 2) if sizes else None

    top_pools = []
    for p_addr, info in sorted(by_pool.items(), key=lambda kv: -kv[1]["pnl"])[:5]:
        top_pools.append({
            "pool": p_addr,
            "label": _pool_label(con, p_addr),
            "n": info["n"],
            "pnl_usd": round(info["pnl"], 2),
            "fee_usd": round(info["fee"], 2),
            "median_range_pct": round(_median(info["ranges"], 0.0) or 0.0, 2) if info["ranges"] else None,
        })

    # Human-readable Indonesian strategy recipe
    bullets: list[str] = []
    bullets.append(
        f"Style: {archetype} (median range {med_range if med_range is not None else '–'}% · "
        f"single-sided {pct_single}% · early launch {pct_early}%)."
    )
    bullets.append(
        f"Sumber Profit: {alpha_source} — total PnL ${total_pnl:+,.2f} "
        f"(Fee ${total_fee:,.2f} [{fee_share_pct}%] vs Price/IL ${price_il_pnl:+,.2f})."
    )
    bullets.append(
        f"Ritme & Sizing: median hold {med_hold if med_hold is not None else '–'} jam "
        f"(IQR {p25_hold}–{p75_hold}j), median size ${med_size:,.0f}."
        if med_size is not None else f"Ritme: median hold {med_hold if med_hold is not None else '–'} jam."
    )
    if investor_a_trap:
        bullets.append(
            f"JANGAN DITIRU MENTAH: Investor-A Trap (win {win_rate_pct}%, payoff {payoff_ratio}x, "
            f"worst {worst_loss_pct}% butuh +{recov_pct}% balik modal)."
        )
    elif alpha_source == "DIRECTIONAL LUCKY":
        bullets.append("Hati-hati: mayoritas profit dari kenaikan harga token (directional), bukan murni fee LP.")
    else:
        bullets.append(
            f"Edge Terverifikasi: {exp_verdict} — Expectancy ${expectancy_usd:+,.2f}/posisi "
            f"(win {win_rate_pct}%, payoff {payoff_ratio if payoff_ratio is not None else '∞'}x)."
        )

    return {
        "addr": owner,
        "days": days,
        "n_closed": n,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": win_rate_pct,
        "avg_win_usd": avg_win,
        "avg_loss_usd": avg_loss,
        "payoff_ratio": payoff_ratio,
        "expectancy_usd": expectancy_usd,
        "profit_factor": profit_factor,
        "worst_loss_pct": worst_loss_pct,
        "recovery_needed_pct": recov_pct,
        "investor_a_trap": investor_a_trap,
        "verdict": exp_verdict,
        "total_pnl_usd": round(total_pnl, 2),
        "total_fee_usd": round(total_fee, 2),
        "price_il_pnl_usd": price_il_pnl,
        "fee_share_pct": fee_share_pct,
        "alpha_source": alpha_source,
        "median_range_pct": med_range,
        "pct_tight": pct_tight,
        "pct_medium": pct_mid,
        "pct_wide": pct_wide,
        "pct_single_sided": pct_single,
        "pct_early_entry": pct_early,
        "range_archetype": archetype,
        "median_hold_hours": med_hold,
        "p25_hold_hours": p25_hold,
        "p75_hold_hours": p75_hold,
        "median_size_usd": med_size,
        "top_pools": top_pools,
        "playbook_bullets": bullets,
    }


def top_wallets_playbook(
    con,
    limit: int = 15,
    days: int = 30,
    min_closed: int = 5,
    exclude_traps: bool = True,
    now: float | None = None,
) -> dict[str, Any]:
    """Aggregate Strategy DNA across the top profitable wallets to extract a winning cohort playbook."""
    now_ts = float(now if now is not None else time.time())
    cut_ts = now_ts - max(1, int(days)) * 86400 if days and days > 0 else 0.0

    cand = con.execute(
        """SELECT LOWER(owner) AS w, COUNT(*) AS n, SUM(COALESCE(pnl_usd, 0)) AS tot_pnl
           FROM positions
           WHERE valued = 1
             AND COALESCE(launch, 0) = 0
             AND close_ts IS NOT NULL AND close_ts >= ?
           GROUP BY LOWER(owner)
           HAVING COUNT(*) >= ? AND SUM(COALESCE(pnl_usd, 0)) > 0
           ORDER BY tot_pnl DESC
           LIMIT ?""",
        (cut_ts, int(min_closed), max(int(limit) * 3, 40)),
    ).fetchall()

    studied: list[dict[str, Any]] = []
    traps_skipped = 0
    for w, _, _ in cand:
        dna = wallet_strategy_dna(con, w, days=days, now=now_ts)
        if exclude_traps and dna["investor_a_trap"]:
            traps_skipped += 1
            continue
        studied.append(dna)
        if len(studied) >= int(limit):
            break

    # Sort study-worthy wallets by expectancy * sqrt(n_closed) favoring fee farmers
    def _rank_key(d: dict[str, Any]) -> float:
        fee_mult = 1.25 if d["alpha_source"] == "PURE FEE FARMER" else (1.0 if d["alpha_source"] == "FEE + DIRECTIONAL" else 0.7)
        return float(d.get("expectancy_usd") or 0.0) * math.sqrt(max(1, d.get("n_closed") or 1)) * fee_mult

    studied.sort(key=_rank_key, reverse=True)

    arch_counts: dict[str, int] = defaultdict(int)
    for d in studied:
        arch_counts[d["range_archetype"]] += 1
    dom_arch = max(arch_counts.items(), key=lambda kv: kv[1])[0] if arch_counts else "UNKNOWN"

    cohort = {
        "wallets_studied": len(studied),
        "traps_filtered_out": traps_skipped,
        "dominant_archetype": dom_arch,
        "median_range_pct": round(_median([d["median_range_pct"] for d in studied if d["median_range_pct"] is not None], 0.0) or 0.0, 2) if studied else None,
        "median_hold_hours": round(_median([d["median_hold_hours"] for d in studied if d["median_hold_hours"] is not None], 0.0) or 0.0, 2) if studied else None,
        "median_size_usd": round(_median([d["median_size_usd"] for d in studied if d["median_size_usd"] is not None], 0.0) or 0.0, 2) if studied else None,
        "median_fee_share_pct": round(_median([d["fee_share_pct"] for d in studied], 0.0) or 0.0, 1) if studied else None,
        "median_win_rate_pct": round(_median([d["win_rate_pct"] for d in studied if d["win_rate_pct"] is not None], 0.0) or 0.0, 1) if studied else None,
    }

    return {
        "days": days,
        "min_closed": min_closed,
        "cohort": cohort,
        "wallets": studied,
    }
