"""Token prices read from a pool with no liquidity left near its price.

Such a pool can be swept to any price for nothing (seen on Ink: $175 -> $174,393
in one 9-minute position), and a few cents of fees then read as thousands of
dollars. A price is only called a spike when it is far off what the same token
cost both just before and just after, preferably in its other pools. A token
that really runs up stays up afterwards, so it is left alone. Prices are only
ever brought down: raising one could invent a profit.
"""
import bisect
import statistics

FACTOR = 5            # times off the prices before and after it
FACTOR_ONE_SIDED = 20  # the same when there are prices on one side only (the newest events)
WINDOW_S = 6 * 3600   # neighbours older or newer than this say nothing
NEAREST = 5           # prices per side
MIN_PRICES = 3        # both sides together, to judge by
MAX_PASSES = 5        # one spike can hide the next, so look again once it is fixed
MAX_STEPS = 40        # how far to look for another pool's price
INF = float("inf")


class PriceCheck:
    def __init__(self, rows):
        """rows: (token, ts, pool, block, usd price). One price counts per pool and block:
        a ladder closed in one transaction is one reading, not ten."""
        self.seen = seen = {}
        for tok, ts, pool, block, u in rows:
            if u and u > 0:
                seen[(tok, pool, block)] = (ts, pool, u)
        self._sort()

    def _sort(self):
        self.series = {}
        for (tok, _, _), v in self.seen.items():
            self.series.setdefault(tok, []).append(v)
        for s in self.series.values():
            s.sort()

    def _side(self, s, i, step, ts, pool, other):
        """The NEAREST prices from s[i] on, in one direction."""
        out = []
        for _ in range(MAX_STEPS):
            if not 0 <= i < len(s) or abs(s[i][0] - ts) > WINDOW_S or len(out) == NEAREST:
                break
            if not (s[i][1] == pool if other else (s[i][0] == ts and s[i][1] == pool)):
                out.append(s[i][2])
            i += step
        return out

    def fair(self, tok, ts, pool, u):
        """u, or what the token cost around then if u is a spike."""
        s = self.series.get(tok) or []
        i = bisect.bisect_left(s, (ts,))
        for other in (True, False):  # its other pools first; its own only if there are none to ask
            before = self._side(s, i - 1, -1, ts, pool, other)
            after = self._side(s, i, 1, ts, pool, other)
            if len(before) + len(after) < MIN_PRICES:
                continue
            mids = [statistics.median(x) for x in (before, after) if x]
            factor = FACTOR if len(mids) == 2 else FACTOR_ONE_SIDED
            if u > factor * max(mids):
                return statistics.median(before + after)
            return u
        return u

    def spikes(self):
        """{(token, pool, block): the price to use instead}"""
        out = {}
        for _ in range(MAX_PASSES):
            found = {k: v for k, (ts, pool, u) in self.seen.items() if (v := self.fair(k[0], ts, pool, u)) != u}
            if not found:
                break
            out.update(found)
            for k, v in found.items():
                self.seen[k] = (*self.seen[k][:2], v)
            self._sort()
        return out
