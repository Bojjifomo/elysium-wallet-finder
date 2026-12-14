"""Unit tests for LP Smart Money Strategy DNA Decompiler."""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
import strategy_dna


def _seed_db(con, now: float):
    con.execute("INSERT INTO tokens(addr, symbol, decimals) VALUES ('0xtok1', 'PUNCH', 18), ('0xusdc', 'USDC', 6)")
    con.execute("INSERT INTO pools(id, c0, c1, fee) VALUES ('0xpool1', '0xtok1', '0xusdc', 3000)")

    # Wallet A: PURE FEE FARMER, TIGHT SNIPER, ASYMMETRIC EDGE (6 closed positions)
    for i, (pnl, fee, dep) in enumerate([
        (45.0, 42.0, 500.0),
        (55.0, 50.0, 500.0),
        (40.0, 38.0, 500.0),
        (60.0, 52.0, 500.0),
        (-20.0, 15.0, 500.0),
        (35.0, 32.0, 500.0),
    ], 1):
        con.execute(
            """INSERT INTO positions(token_id, owner, pool, tl, tu, open_ts, close_ts, minted, valued,
                                     dep_usd, fee_usd, pnl_usd, cost_usd, single, launch, venue)
               VALUES (?, '0xwallet_pro', '0xpool1', 0, 400, ?, ?, 1, 1, ?, ?, ?, ?, 1, 0, 'v4')""",
            (i, int(now - 3600 * (i + 4)), int(now - 3600 * i), dep, fee, pnl, dep),
        )

    # Wallet B: INVESTOR-A TRAP (80% win rate, payoff < 0.5, 2 losses -> trap)
    for i, (pnl, fee, dep) in enumerate([
        (20.0, 18.0, 500.0),
        (20.0, 18.0, 500.0),
        (20.0, 18.0, 500.0),
        (20.0, 18.0, 500.0),
        (20.0, 18.0, 500.0),
        (20.0, 18.0, 500.0),
        (-55.0, 5.0, 500.0),
        (-55.0, 5.0, 500.0),
    ], 100):
        con.execute(
            """INSERT INTO positions(token_id, owner, pool, tl, tu, open_ts, close_ts, minted, valued,
                                     dep_usd, fee_usd, pnl_usd, cost_usd, single, launch, venue)
               VALUES (?, '0xwallet_trap', '0xpool1', 0, 2000, ?, ?, 1, 1, ?, ?, ?, ?, 0, 0, 'v4')""",
            (i, int(now - 7200 * (i - 95)), int(now - 3600 * (i - 95)), dep, fee, pnl, dep),
        )
    con.commit()


def test_wallet_strategy_dna_and_playbook(tmp_path):
    now = time.time()
    con = db.connect(tmp_path / "wallets.db")
    _seed_db(con, now)

    pro = strategy_dna.wallet_strategy_dna(con, "0xwallet_pro", days=30, now=now)
    assert pro["n_closed"] == 6
    assert pro["investor_a_trap"] is False
    assert pro["verdict"] == "ASYMMETRIC EDGE"
    assert pro["alpha_source"] == "PURE FEE FARMER"
    assert pro["range_archetype"] == "TIGHT SNIPER"
    assert pro["top_pools"][0]["label"] == "PUNCH/USDC 0.3%"
    assert len(pro["playbook_bullets"]) >= 4

    trap = strategy_dna.wallet_strategy_dna(con, "0xwallet_trap", days=30, now=now)
    assert trap["n_closed"] == 8
    assert trap["investor_a_trap"] is True
    assert trap["verdict"] == "INVESTOR-A TRAP (TAIL LOSS)"

    pb = strategy_dna.top_wallets_playbook(con, limit=10, days=30, min_closed=5, exclude_traps=True, now=now)
    assert pb["cohort"]["wallets_studied"] == 1
    assert pb["cohort"]["traps_filtered_out"] == 1
    assert pb["cohort"]["dominant_archetype"] == "TIGHT SNIPER"
    assert pb["wallets"][0]["addr"] == "0xwallet_pro"
