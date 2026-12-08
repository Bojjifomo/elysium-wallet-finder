"""Offline RPC & SQLite EXPLAIN QUERY PLAN regression harness (ported from Capstone1 PR #127)."""
import math
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import chain as C  # noqa: E402
import config  # noqa: E402
import db  # noqa: E402
import queries  # noqa: E402
import scorer as S  # noqa: E402


def _agg_calls(data):
    d = data[10:]
    off = int(d[:64], 16) * 2
    n = int(d[off:off + 64], 16)
    out = []
    for i in range(n):
        head = off + 64 + 64 * i
        el = off + 64 + int(d[head:head + 64], 16) * 2
        target = "0x" + d[el + 24:el + 64]
        cd_off = el + int(d[el + 128:el + 192], 16) * 2
        clen = int(d[cd_off:cd_off + 64], 16) * 2
        out.append((target, "0x" + d[cd_off + 64:cd_off + 64 + clen]))
    return out


def _agg_reply(items):
    parts = []
    for r in items:
        b = (r or "").removeprefix("0x")
        pad = b + "0" * (-len(b) % 64)
        parts.append(C.word(1 if r is not None else 0) + C.word(0x40) + C.word(len(b) // 2) + pad)
    pos, heads = 0x20 * len(parts), []
    for p in parts:
        heads.append(C.word(pos))
        pos += len(p) // 2
    return "0x" + C.word(0x20) + C.word(len(parts)) + "".join(heads) + "".join(parts)


class _BenchRPC:
    def __init__(self, liq, sqrtp):
        self.liq = liq
        self.sqrtp = sqrtp
        self.calls = 0
        self.subcalls = 0
        self.oracle_subcalls = 0
        self.slot0_subcalls = 0

    def call(self, method, params):
        return self.batch([(method, params)])[0]

    def batch(self, calls, size=40):
        out = []
        oracle_pools = set(config.ETH_USD_POOLS)
        for _, (tx, _) in calls:
            self.calls += 1
            subs = _agg_calls(tx["data"])
            self.subcalls += len(subs)
            res = []
            for target, cd in subs:
                sel = cd[2:10]
                if sel == C.SEL_GET_SLOT0:
                    pool = "0x" + cd[10:74]
                    self.slot0_subcalls += 1
                    if pool in oracle_pools:
                        self.oracle_subcalls += 1
                        sp = int(math.sqrt(2000.0 / 1e12) * C.Q96)
                        res.append("0x" + C.word(sp) + C.word(0) + C.word(0) + C.word(500))
                    else:
                        res.append("0x" + C.word(self.sqrtp) + C.word(0) + C.word(0) + C.word(3000))
                elif hasattr(C, "SEL_V3_SLOT0") and sel == C.SEL_V3_SLOT0:
                    self.slot0_subcalls += 1
                    if target.lower() in oracle_pools:
                        self.oracle_subcalls += 1
                        sp = int(math.sqrt(1e12 / 30.0) * C.Q96)
                        res.append("0x" + C.word(sp) + C.word(0) * 6)
                    else:
                        res.append("0x" + C.word(self.sqrtp) + C.word(0) * 6)
                elif sel == C.SEL_POSITION_INFO:
                    res.append("0x" + C.word(self.liq) + C.word(0) + C.word(0))
                elif sel == C.SEL_FEE_GROWTH_INSIDE:
                    res.append("0x" + C.word(0) + C.word(10 ** 6 * C.Q128 // self.liq + 1))
                else:
                    res.append("0x" + C.word(0))
            out.append(_agg_reply(res))
        return out


class RpcAndDbBenchTest(unittest.TestCase):
    def test_rpc_efficiency_and_query_plans(self):
        liq = 10 ** 12
        now = int(time.time())
        usd_pool = "0x" + "11" * 32
        eth_pool = "0x" + "22" * 32
        bad_pool = "0x" + "33" * 32
        tok_a, tok_b = "0x" + "aa" * 20, "0x" + "bb" * 20
        human = "0x" + "1a" * 20
        bot = "0x" + "2b" * 20
        launcher = getattr(config, "LOCKER", "0x" + "3c" * 20)

        with tempfile.TemporaryDirectory() as d:
            con = db.connect(Path(d) / "bench.db")
            con.execute("DELETE FROM labels")
            con.executemany(
                "INSERT INTO pools(id, c0, c1, fee, spacing, hooks) VALUES(?,?,?,3000,60,?)",
                [
                    (usd_pool, tok_a, config.USDG, config.ZERO),
                    (eth_pool, config.ZERO, tok_a, config.ZERO),
                    (bad_pool, tok_a, tok_b, config.ZERO),
                ],
            )
            con.executemany(
                "INSERT INTO tokens(addr, symbol, decimals, supply) VALUES(?,?,?,?)",
                [
                    (config.ZERO, "GAS", 18, None),
                    (config.USDG, "USD", 6, 1e9),
                    (tok_a, "TOKA", 6, 1e5),
                    (tok_b, "TOKB", 6, 1e5),
                ],
            )
            for w in (human, bot, launcher):
                con.execute("INSERT INTO wallets(addr, first_seen, last_seen) VALUES(?,?,?)", (w, now - 86400 * 5, now))

            tid = 0
            for i in range(10):
                tid += 1
                b0, b1 = 1000 + i * 20, 1010 + i * 20
                t0, t1 = now - 86400 + i * 3600, now - 86400 + i * 3600 + 1800
                con.execute(
                    """INSERT INTO positions(token_id, owner, pool, tl, tu, open_block, open_ts, close_block, close_ts, minted)
                       VALUES(?,?,?,-600,600,?,?,?,?,1)""",
                    (tid, human, usd_pool, b0, t0, b1, t1),
                )
                for b, sgn in ((b0, 1), (b1, -1)):
                    con.execute(
                        """INSERT INTO events(block, log_index, tx, ts, token_id, pool, tl, tu, delta)
                           VALUES(?,?,?,?,?,?,-600,600,?)""",
                        (b, tid, "0x", t0, tid, usd_pool, str(sgn * liq)),
                    )

            for i in range(6):
                tid += 1
                b0, b1 = 2000 + i * 10, 2005 + i * 10
                t0, t1 = now - 43200 + i * 3600, now - 43200 + i * 3600 + 1800
                con.execute(
                    """INSERT INTO positions(token_id, owner, pool, tl, tu, open_block, open_ts, close_block, close_ts, minted)
                       VALUES(?,?,?,-600,600,?,?,?,?,1)""",
                    (tid, human, eth_pool, b0, t0, b1, t1),
                )
                for b, sgn in ((b0, 1), (b1, -1)):
                    con.execute(
                        """INSERT INTO events(block, log_index, tx, ts, token_id, pool, tl, tu, delta)
                           VALUES(?,?,?,?,?,?,-600,600,?)""",
                        (b, tid, "0x", t0, tid, eth_pool, str(sgn * liq)),
                    )

            bad_tids = []
            for i in range(5):
                tid += 1
                bad_tids.append(tid)
                con.execute(
                    """INSERT INTO positions(token_id, owner, pool, tl, tu, open_block, open_ts, close_block, close_ts, minted)
                       VALUES(?,?,?,-600,600,?,?,?,?,1)""",
                    (tid, human, bad_pool, 3000 + i * 10, now - 7200, 3005 + i * 10, now - 3600),
                )
                con.execute(
                    """INSERT INTO events(block, log_index, tx, ts, token_id, pool, tl, tu, delta)
                       VALUES(?,?,?,?,?,?,-600,600,?)""",
                    (3000 + i * 10, tid, "0x", now - 7200, tid, bad_pool, str(liq)),
                )

            for i in range(10):
                tid += 1
                con.execute(
                    """INSERT INTO positions(token_id, owner, pool, tl, tu, open_block, open_ts, close_block, close_ts, minted)
                       VALUES(?,?,?,-600,600,?,?,?,?,1)""",
                    (tid, bot, usd_pool, 4000 + i * 10, now - 3600 + i * 60, 4001 + i * 10, now - 3590 + i * 60),
                )
                con.execute(
                    """INSERT INTO events(block, log_index, tx, ts, token_id, pool, tl, tu, delta)
                       VALUES(?,?,?,?,?,?,-600,600,?)""",
                    (4000 + i * 10, tid, "0x", now - 3600, tid, usd_pool, str(liq)),
                )

            for i in range(5):
                tid += 1
                con.execute(
                    """INSERT INTO positions(token_id, owner, pool, tl, tu, open_block, open_ts, close_block, close_ts, minted, launch)
                       VALUES(?,?,?,-600,600,?,?,?,?,1,1)""",
                    (tid, launcher, usd_pool, 5000 + i * 10, now - 7200, 5005 + i * 10, now - 3600),
                )
                con.execute(
                    """INSERT INTO events(block, log_index, tx, ts, token_id, pool, tl, tu, delta)
                       VALUES(?,?,?,?,?,?,-600,600,?)""",
                    (5000 + i * 10, tid, "0x", now - 7200, tid, usd_pool, str(liq)),
                )

            open_tids = []
            for i in range(10):
                tid += 1
                open_tids.append(tid)
                con.execute(
                    """INSERT INTO positions(token_id, owner, pool, tl, tu, open_block, open_ts, minted)
                       VALUES(?,?,?,-600,600,?,?,1)""",
                    (tid, human, usd_pool, 6000 + i, now - 600),
                )

            con.commit()
            rpc = _BenchRPC(liq, C.Q96)
            sc = S.Scorer(con, rpc, dict(config.DEFAULTS), log=lambda *a: None)

            # 1) Unpriceable pools cost 0 RPC calls
            c0 = rpc.calls
            sc.value_events(bad_tids)
            self.assertEqual(rpc.calls, c0)

            # 2) USD pool events spend 0 oracle subcalls
            o0 = rpc.oracle_subcalls
            sc.value_events(list(range(1, 11)))
            self.assertEqual(rpc.oracle_subcalls, o0)

            # 3) Gas-token pool events in same 600-block bucket reuse eth_prices cache
            sc.value_events(list(range(11, 14)))
            o_before = rpc.oracle_subcalls
            sc.value_events(list(range(14, 17)))
            self.assertEqual(rpc.oracle_subcalls, o_before)

            # 4) value_open deduplicates slot0 across 10 positions in same pool
            s0_before, o_before = rpc.slot0_subcalls, rpc.oracle_subcalls
            sc.value_open(open_tids)
            self.assertEqual(rpc.slot0_subcalls - s0_before, 1)
            self.assertEqual(rpc.oracle_subcalls, o_before)

            # 5) Scorer.run() skips unlabelled bots & launch positions
            con.commit()
            sc.run()
            self.assertEqual(con.execute("SELECT COUNT(*) FROM positions WHERE owner=? AND valued=1", (bot,)).fetchone()[0], 0)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM positions WHERE owner=? AND valued=1", (launcher,)).fetchone()[0], 0)

            # 6) EXPLAIN QUERY PLAN verifies index usage on hot queries
            hot_queries = {
                "events_unpriced": ("SELECT block FROM events WHERE pos_key = ? AND v_state = 0", ("v4:1",)),
                "positions_owner_window": ("SELECT pool FROM positions WHERE owner = ? AND minted = 1 AND close_ts >= ?", (human, now - 86400)),
                "positions_by_pool": ("SELECT owner FROM positions WHERE pool = ?", (usd_pool,)),
                "wallets_scored": ("SELECT addr FROM wallets WHERE score >= ?", (50,)),
                "wallets_active": ("SELECT addr FROM wallets WHERE last_seen >= ?", (now - 86400,)),
            }
            for qname, (sql, params) in hot_queries.items():
                plan = [r[3] for r in con.execute(f"EXPLAIN QUERY PLAN {sql}", params)]
                self.assertTrue(any("USING" in line and "INDEX" in line for line in plan), f"{qname} did not use index: {plan}")

            st = queries.db_stats(con)
            self.assertGreaterEqual(st["tables"]["eth_prices_buckets"], 1)
            con.close()


if __name__ == "__main__":
    unittest.main()
