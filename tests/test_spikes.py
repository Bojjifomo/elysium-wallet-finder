"""Prices read from an empty pool (spikes.py). Offline."""
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
import db  # noqa: E402
import scorer  # noqa: E402
import spikes  # noqa: E402

TOK = "0x" + "11" * 20
A, B, C = ("0x" + c * 64 for c in "abc")


def found(*prices):
    """prices: (ts, pool, usd) -> {(ts, pool): the price used instead}"""
    got = spikes.PriceCheck((TOK, ts, p, ts, u) for ts, p, u in prices).spikes()
    return {(ts, p): v for (_, p, ts), v in got.items()}


class SpikesTest(unittest.TestCase):
    def test_lone_spike_comes_down_to_the_other_pools(self):
        self.assertEqual(found((100, B, 100), (200, C, 110), (300, A, 170_000), (400, B, 105), (500, C, 120)),
                         {(300, A): 107.5})

    def test_a_real_run_up_or_crash_is_left_alone(self):
        self.assertEqual(found(*((100 * i, (A, B, C)[i % 3], 2.0 ** i) for i in range(12))), {})
        self.assertEqual(found(*((100 * i, (A, B, C)[i % 3], 2.0 ** -i) for i in range(12))), {})
        self.assertEqual(found((100, B, 1), (200, C, 1), (300, A, 30), (400, B, 32), (500, C, 31)), {})

    def test_never_raises_a_price(self):
        self.assertEqual(found((100, B, 100), (200, C, 110), (300, A, 0.001), (400, B, 105), (500, C, 120)), {})

    def test_two_spikes_close_together(self):
        got = found((100, B, 100), (200, C, 110), (300, A, 170_000), (301, "0x" + "d" * 64, 60_000), (400, B, 105),
                    (500, C, 120))
        self.assertEqual(set(got), {(300, A), (301, "0x" + "d" * 64)})
        self.assertTrue(all(100 <= v <= 120 for v in got.values()))

    def test_too_little_to_judge_by(self):
        self.assertEqual(found((100, B, 1), (200, A, 1000)), {})                       # two prices
        self.assertEqual(found((100, B, 1), (200, C, 1), (99_999, A, 1000)), {})       # a day later
        # the newest event has nothing after it yet: 10x may be real, 1000x isn't
        self.assertEqual(found((100, B, 1), (200, C, 1), (250, B, 1), (300, A, 10)), {})
        self.assertEqual(found((100, B, 1), (200, C, 1), (250, B, 1), (300, A, 1000)), {(300, A): 1})

    def test_one_ladder_is_one_price(self):
        # ten ranges closed in one block of the empty pool don't outvote the others
        rows = [(TOK, 300, A, 300, 5000.0)] * 10 + [(TOK, t, A, t, 1.0) for t in (100, 200, 400, 500)]
        self.assertEqual(spikes.PriceCheck(rows).spikes(), {(TOK, A, 300): 1.0})


class ScorerSpikeTest(unittest.TestCase):
    def test_events_are_corrected_and_named(self):
        with tempfile.TemporaryDirectory() as d:
            con = db.connect(Path(d) / "t.db")
            usd = sorted(config.STABLES)[0]
            con.executemany("INSERT INTO pools(id, c0, c1) VALUES(?,?,?)", [(p, usd, TOK) for p in (A, B, C)])
            now = int(time.time()) - 600

            def add(tid, ts, pool, u):
                con.execute("""INSERT INTO events(block, log_index, tx, ts, token_id, pool, tl, tu, delta, v_state, u0, u1)
                               VALUES(?,0,'0x',?,?,?,-60,60,'1',1,1.0,?)""", (ts, ts, tid, pool, u))
            for i, (dt, pool, u) in enumerate(((0, B, 100.0), (10, C, 110.0), (20, A, 170_000.0), (30, B, 105.0),
                                               (40, C, 120.0))):
                add(i, now + dt, pool, u)
            key = con.execute("SELECT pos_key FROM events WHERE token_id=2").fetchone()[0]
            sc = scorer.Scorer(con, None, dict(config.DEFAULTS), log=lambda *a: None)
            self.assertEqual(sc.fix_spikes(set()), {key})  # the first time: everything already priced
            self.assertEqual([r[0] for r in con.execute("SELECT u1 FROM events ORDER BY block")],
                             [100.0, 110.0, 107.5, 105.0, 120.0])
            self.assertEqual(sc.fix_spikes(set()), set())
            add(9, now + 25, A, 90_000.0)  # afterwards: the tokens just priced
            key = con.execute("SELECT pos_key FROM events WHERE token_id=9").fetchone()[0]
            self.assertEqual(sc.fix_spikes({key}), {key})
            # and what an open position is worth now
            got = sc.fair_now(A, {"c0": usd, "c1": TOK}, (1.0, 170_000.0))
            self.assertEqual(got[0], 1.0)
            self.assertLess(got[1], 121)
            self.assertEqual(sc.fair_now(A, {"c0": usd, "c1": TOK}, (1.0, 130.0)), [1.0, 130.0])
            con.close()


if __name__ == "__main__":
    unittest.main()
