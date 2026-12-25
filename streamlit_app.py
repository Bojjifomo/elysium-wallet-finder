"""Elysium Wallet Finder, Streamlit app.

Run it on the Mac that keeps the database (sync runs in the background of
this process and the page refreshes itself):
  python3 finder.py                       (from this folder)
  streamlit run streamlit_app.py          (same thing)
Keys come from .env, the Settings tab, or st.secrets (RPC_URL, CALL_RPC_URL,
LPAGENT_API_KEY).
"""
import base64
import inspect
import os
import re
import sys
import time
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import config  # noqa: E402
import db  # noqa: E402
import queries as Q  # noqa: E402
import ui  # noqa: E402

LOGO = HERE / "assets" / "logo.svg"
st.set_page_config(page_title="Elysium Wallet Finder", page_icon=str(LOGO), layout="wide",
                   initial_sidebar_state="collapsed")

ST_VER = tuple(int(x) for x in re.findall(r"\d+", st.__version__)[:2])
if ST_VER < (1, 56):
    st.error(f"Streamlit {st.__version__} is too old for this app. In Terminal run:\n\n"
             "`python3 -m pip install -U -r requirements.txt`\n\nthen start it again.")
    st.stop()


def _accepts(fn, name):
    try:
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def stretch(fn):
    """Full-width keyword for fn on this Streamlit: width="stretch" on new
    versions, use_container_width=True on older ones (it's deprecated later)."""
    if ST_VER >= (1, 50) and _accepts(fn, "width"):
        return {"width": "stretch"}
    if _accepts(fn, "use_container_width"):
        return {"use_container_width": True}
    return {}


def col(kind, label, **kw):
    """st.column_config.<kind>(...) minus keywords this Streamlit doesn't have (pinned)."""
    fn = getattr(st.column_config, kind)
    return fn(label, **{k: v for k, v in kw.items() if _accepts(fn, k)})


def auto_height(n_rows, cap):
    """Table height that fits n_rows (old Streamlit only takes a number)."""
    if n_rows > 16:
        return cap
    return "auto" if ST_VER >= (1, 50) else 38 + 35 * max(1, n_rows)

# st.secrets (.streamlit/secrets.toml) feed the same settings as .env. Only
# touched when such a file exists: older Streamlit shows an error box otherwise.
if any(p.exists() for p in (Path.home() / ".streamlit" / "secrets.toml", Path.cwd() / ".streamlit" / "secrets.toml",
                            HERE / ".streamlit" / "secrets.toml")):
    try:
        for _k in Q.SETTING_KEYS:
            if _k in st.secrets and not os.environ.get(_k):
                os.environ[_k] = str(st.secrets[_k])
    except Exception:  # noqa: BLE001 - a broken secrets file shouldn't stop the app
        pass

LIVE_SECONDS = 15
ACCENT = "#ffc533"  # also primaryColor in .streamlit/config.toml
BLUE, RED = "57,135,229", "230,103,103"  # better / worse
STEPS = (0.16, 0.30, 0.44)
VERDICT_BG = {"Elite": f"rgba({BLUE},0.46)", "Strong": f"rgba({BLUE},0.24)", "Decent": "rgba(255,255,255,0.07)",
              "Weak": f"rgba({RED},0.24)", "Avoid": f"rgba({RED},0.46)"}
FOLLOW = {"✓": "✓ yes", "✗": "✗ bot", "?": "? maybe"}


# --------------------------------------------------------------- format ---
def num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def compact(v, d=1):
    a = abs(v)
    if a >= 1e9:
        return f"{v / 1e9:.{d}f}B"
    if a >= 1e6:
        return f"{v / 1e6:.{d}f}M"
    if a >= 1e4:
        return f"{v / 1e3:.{d}f}K"
    if a >= 100:
        return f"{v:.0f}"
    return f"{v:.{1 if a >= 10 else 2}f}"


def usd(v):
    v = num(v)
    if v is None:
        return "–"
    return "$0" if abs(v) < 0.005 else ("-$" if v < 0 else "$") + (f"{abs(v):,.0f}" if 1000 <= abs(v) < 9999.5 else compact(abs(v)))


def pct(v, d=0):
    v = num(v)
    if v is None:
        return "–"
    return f"{0 if abs(v) < 0.5 / 10 ** d else v:.{d}f}%"


def f1(v):
    v = num(v)
    return "–" if v is None else ("0.0" if abs(v) < 0.05 else f"{v:.1f}")


def dur(s):
    s = num(s)
    if s is None:
        return "–"
    s = max(0, s)
    if s < 60:
        return f"{s:.0f}s"
    if s < 3600:
        return f"{s / 60:.0f}m"
    if s < 86400:
        return f"{s / 3600:.0f}h"
    return f"{s / 86400:.{1 if s < 864000 else 0}f}d"


def ago(ts, now):
    if not ts:
        return "never"
    s = now - ts
    if s < 60:
        return "now"
    if s < 3600:
        return f"{s // 60:.0f}m ago"
    if s < 86400:
        return f"{s // 3600:.0f}h ago"
    return f"{s / 86400:.0f}d ago"


def range_fmt(v):
    v = num(v)
    if v is None:
        return "–"
    return "full" if v >= 1e6 else (compact(v, 0) + "%" if v >= 1e4 else f"{v:.0f}%")


def short(a):
    return f"{a[:6]}…{a[-4:]}"


def pf_fmt(v):
    v = num(v)
    return "–" if v is None else "∞" if v >= 99 else f"{v:.2f}" if v < 10 else f"{v:.0f}"


KIND_LABEL = {"multiday": "Multiday", "degen": "Degen"}
KIND_BLURB = {
    "multiday": "Multiday players: median hold ≥ {h:g} h, scored against each other on total PnL (open positions "
                "count), ROI, green days and drawdown.",
    "degen": "Degen players: median hold under {h:g} h, scored against each other on realized PnL, ROI, profit "
             "factor and win rate. Bots stay hidden unless you tick Show bots.",
}


# ---------------------------------------------------------------- data ----
@st.cache_resource
def background_worker():
    """One sync + scoring loop per Streamlit server, shared by every tab."""
    if os.environ.get("ELYWF_NO_WORKER") or os.environ.get("RHWF_NO_WORKER"):
        return None
    from worker import Worker
    w = Worker()
    w.start()
    ui.heartbeat("Elysium")
    return w


def conn():
    return db.connect()


# (key, label, group, heat, help); {d} in a label is the window in days
COLS = [
    ("rank", "#", "Wallet", None, "Place on the board, by score."),
    ("score", "Score", "Wallet", "up", "0–100, against wallets of the same class only. Degen: realized PnL, ROI, profit factor, win rate, green days, max drawdown, fees, trade count. Multiday: total PnL (open positions count), ROI, green days, max drawdown, win rate, fees, recovery, trade count. Few trades pull it toward 50; a losing wallet is capped at 45."),
    ("wallet", "Wallet", "Wallet", None, "Select a row to open the wallet dossier: PnL curve, positions, label, LP Agent check. ◆ = a reference wallet of its class."),
    ("kind", "Class", "Wallet", None, "Multiday: its trades' median hold is at least the line in Settings (2 h by default); Degen: below it. A reference wallet keeps the class you gave it."),
    ("verdict", "Tier", "Wallet", "tier", "Elite ≥ 70, Strong ≥ 60, Decent ≥ 50, Weak ≥ 40, else Avoid."),
    ("worth", "Net worth", "Wallet", None, "HYPE + USDC in the wallet + what its open positions are worth (other tokens it holds aren't counted)."),
    ("net", "PnL {d}D", "Performance", "signed", "Realized: positions closed in the window, everything taken out + fees − everything put in. A wallet whose older positions are still being priced is measured over part of the window (its dossier says how much)."),
    ("roi_nw", "ROI {d}D", "Performance", "signed", "PnL {d}D ÷ net worth now, the way RH Discovery reads ROI. A wallet that took its profit out reads high."),
    ("net_7d", "PnL 7D", "Performance", "signed", "Realized PnL of positions closed in the last 7 days."),
    ("momentum", "7D/{d}D", "Performance", None, "Share of the window's PnL made in the last 7 days (when that PnL is positive). About 0.23 is an even pace; higher = heating up, near 0 = gone quiet."),
    ("net_1d", "PnL 24h", "Performance", "signed", "Realized PnL of positions closed in the last 24 hours."),
    ("avg_month", "Avg / month", "History", "signed", "PnL ALL ÷ calendar months since its first LP (first LP on 14 Aug, now October = 3 months)."),
    ("pnl_3m", "PnL 3M", "History", "signed", "Realized PnL of positions closed in the last 90 days."),
    ("pnl_all", "PnL ALL", "History", "signed", "Realized PnL of every priced position. For a wallet already active when our data starts it runs from there (the header's History), not from its first LP: load more with Backfill days in Settings."),
    ("roi_all", "ROI ALL", "History", "signed", "PnL ALL ÷ everything those positions ever deposited."),
    ("float", "Open PnL", "Performance", "signed", "PnL of positions still open: current value + unclaimed fees − deposits."),
    ("total", "Total {d}D", "Performance", "signed", "PnL {d}D + open PnL."),
    ("win_pos", "Win", "Performance", "up", "Winning positions out of positions that won or lost, as RH Discovery counts it. A range that ended within ±0.05% of its deposit (one the price never reached) is flat and left out."),
    ("win", "Trade win", "Performance", "up", "The same per trade: what opened in one transaction counts once (a 5-range ladder is one trade), so a ladder with one losing leg can still be a winning trade. The score uses this one."),
    ("pf", "Profit factor", "Performance", "up", "What winning trades made ÷ what losing trades lost. Above 1 makes money; ∞ = no losing trade yet."),
    ("roi_win", "Capital ROI {d}D", "Performance", "signed", "PnL {d}D over the capital it kept deployed in that time (time-weighted, never below its median trade). Unlike ROI {d}D it doesn't change when the wallet moves money out."),
    ("roi", "ROI/mo", "Performance", "signed", "PnL per month over the capital it keeps deployed, measured over the days it has been active: a wallet active for 5 days isn't counted as idle for the other 25."),
    ("daily", "Green days", "Performance", "up", "Share of days with closes that ended in profit."),
    ("fees", "Fees {d}D", "Performance", "up", "LP fees earned (claimed + unclaimed), USD."),
    ("dd", "Max DD", "Risk", "up", "Deepest drop of the realized PnL curve, as % of deployed capital."),
    ("recover", "Recovery", "Risk", "down", "How long the deepest drawdown took to win back (or has lasted so far, if it hasn't)."),
    ("usdg", "USDC %", "Style", None, "Share of its deposits in USDC-paired pools (the rest HYPE-paired)."),
    ("size", "Avg size", "Style", None, "Median USD deposited per trade."),
    ("duration", "Hold", "Style", None, "Median time a trade stays open."),
    ("trades", "Trades", "Style", None, "Trades in the window (closed in it, or still open). Ranges opened in one transaction count once."),
    ("style", "Style", "Style", None, "How its trades are built, and the share that fit: Ladder ×N (N ranges opened together) or Single range · bid (only USDC/HYPE in: buys the token as price falls into it), ask (only the token in: sells it on the way up) or 2-sided."),
    ("sim", "Like ref", "Style", None, "Closest reference wallet of its class (set in a dossier; the app starts with one of each), and how close its LP style is. Without a reference: the closest starred / labelled wallet."),
    ("range", "Range", "Style", None, "Median range a trade covers (a ladder: lowest to highest price): upper / lower − 1."),
    ("mcap", "Entry mcap", "Style", None, "Median market cap of the token when it opened a trade (supply × pool price then)."),
    ("open", "Open", "Style", None, "Positions open right now."),
    ("concur", "Parallel", "Style", None, "Average number of trades open at the same time."),
    ("copy", "Followable", "Copy-trade", None, "Can a person follow it by hand? yes: median hold ≥ 30 min and ≤ 30 trades/day. bot: hold < 5 min or > 100 trades/day."),
    ("copiers", "Copiers", "Copy-trade", None, "Other wallets that opened the same pool with the exact same range within 60 s after this wallet, at least twice."),
    ("exposure", "Crowding", "Copy-trade", None, "Liquidity copiers add per open, as a share of the wallet's own. ⚠ from 50%: following it means sharing the range."),
    ("early", "Early", "Copy-trade", None, "How many of its positions joined an ElysiumPad launch pool within the early window (Settings → Early window)."),
    ("open_now", "Deployed", "Holdings", None, "USD sitting in open positions now."),
    ("age", "Seen", "Holdings", None, "Since its first LP in our data (it may be older than our history)."),
    ("last", "Active", "Holdings", None, "Since its last LP action."),
    ("star", "★", "Links", None, "On your watchlist."),
    ("scan", "Explorer", "Links", None, "The wallet on Elyscan."),
]
SHORT_WINDOW_ONLY = ("net_7d", "momentum", "net_1d")  # meaningless on the 24 h board
NUM_KEYS = ["score", "net", "float", "total", "roi", "win", "win_pos", "pf", "daily", "fees", "dd", "recover", "copiers",
            "duration", "range", "size", "usdg", "mcap", "trades", "open", "concur", "open_now", "worth", "net_7d",
            "net_1d", "momentum", "roi_win", "roi_nw", "closed_trades", "pnl_all", "pnl_3m", "avg_month", "roi_all"]


def frame(rows, now, data_from):
    """wallet rows -> DataFrame indexed by address, one column per COLS key."""
    if not rows:
        return pd.DataFrame(columns=[c[0] for c in COLS])
    recs = []
    for r in rows:
        slf = r.get("slf")
        recs.append({
            **{k: r.get(k) for k in ("rank", "verdict", "copy", *NUM_KEYS)},
            "addr": r["addr"], "label": r.get("label"), "starred": r.get("starred"),
            "kind": KIND_LABEL.get(r.get("kind"), "–"),
            "wallet": ("◆ " if r.get("ref") else "") + short(r["addr"]) + (f"  {r['label']}" if r.get("label") else ""),
            "slf_rank": slf["rank"] if slf else None,
            "slf": (f"#{slf['rank']}/{slf['total']} · {slf.get('pair') or short(slf['pool'])}"
                    + (f" +{slf['pools'] - 1}" if slf.get("pools", 0) > 1 else "")) if slf else "–",
            "exposure": (r.get("exposure") or 0) * 100, "exposure_usd": r.get("exposure_usd"),
            "recover_open": r.get("recover_open"),
            "style": f"{r['style']} {r.get('style_conf')}%" if r.get("style") else "–",
            "sim": (f"{r['sim_label']} {r['sim_pct']}%" + ("" if r.get("sim_ref") else " ·")) if r.get("sim_label") else "–",
            "age": now - r["first_seen"] if r.get("first_seen") else None,
            "last": now - r["last_seen"] if r.get("last_seen") else None,
            "star": "★" if r.get("starred") else "",
            "early": r.get("early") or 0,
            "scan": f"{config.EXPLORER}/address/{r['addr']}",
        })
    df = pd.DataFrame(recs).set_index("addr", drop=False)
    nums = NUM_KEYS + ["age", "last", "exposure"]
    df[nums] = df[nums].apply(pd.to_numeric, errors="coerce")  # a missing figure is NaN ("–"), never "None"
    return df


def heat(df):
    """CSS per cell: blue better, red worse, middle uncoloured (equal steps per arm)."""
    out = pd.DataFrame("", index=df.index, columns=df.columns)
    for k, _, _, mode, _ in COLS:
        if k not in df.columns or not mode:
            continue
        if mode == "tier":
            out[k] = df[k].map(lambda v: f"background-color: {VERDICT_BG[v]}" if v in VERDICT_BG else "")
            continue
        vals = pd.to_numeric(df[k], errors="coerce")
        if mode == "signed":
            pos = vals[vals > 0].sort_values().to_numpy()
            neg = (-vals[vals < 0]).sort_values().to_numpy()
            css = []
            for v in vals:
                if pd.isna(v) or abs(v) < 0.005:
                    css.append("")
                    continue
                ref = pos if v > 0 else neg
                q = (ref < abs(v)).sum() / (len(ref) - 1) if len(ref) > 1 else 1
                a = STEPS[0 if q < 0.34 else 1 if q < 0.67 else 2]
                css.append(f"background-color: rgba({BLUE if v > 0 else RED},{a})")
            out[k] = css
            continue
        valid = vals.dropna()
        if valid.nunique() < 2:
            continue
        p = (vals.rank(method="average") - 1) / (valid.size - 1)
        if mode == "down":
            p = 1 - p
        css = []
        for x in p:
            if pd.isna(x) or abs(x - 0.5) < 0.12:
                css.append("")
                continue
            d = abs(x - 0.5)
            a = STEPS[0 if d < 0.25 else 1 if d < 0.38 else 2]
            css.append(f"background-color: rgba({BLUE if x > 0.5 else RED},{a})")
        out[k] = css
    out["copy"] = df["copy"].map({"✓": "color: #5aa2ff", "✗": "color: #ff7b7b"}).fillna("")
    out["exposure"] = df["exposure"].map(lambda v: "color: #fab219" if num(v) and v >= 50 else "")
    return out


def formatters():
    return {
        "rank": lambda v: f"{v:.0f}", "score": f1, "net": usd, "float": usd, "total": usd, "net_7d": usd, "net_1d": usd,
        "roi_win": lambda v: pct(v, 1), "roi_nw": lambda v: pct(v, 1), "momentum": lambda v: f"{v:.2f}", "usdg": pct,
        "pnl_all": usd, "pnl_3m": usd, "avg_month": usd, "roi_all": lambda v: pct(v, 1),
        "roi": lambda v: pct(v, 1), "win": pct, "win_pos": pct, "pf": pf_fmt, "daily": pct, "fees": usd, "dd": lambda v: pct(v, 1),
        "recover": lambda v: dur(v) if num(v) else "–",
        "copy": lambda v: FOLLOW.get(v, "–"), "copiers": lambda v: f"{v:.0f}" if num(v) is not None else "–",
        "exposure": lambda v: f"⚠ {v:.0f}%" if num(v) and v >= 50 else f"{num(v) or 0:.0f}%",
        "duration": dur, "range": range_fmt, "size": usd, "mcap": usd,
        "trades": lambda v: f"{v:.0f}", "open": lambda v: f"{v:.0f}", "concur": lambda v: f"{v:.1f}×" if num(v) is not None else "–",
        "open_now": usd, "worth": usd, "age": dur, "last": lambda v: dur(v) + " ago" if num(v) is not None else "–",
    }


def column_config(keys, days):
    """Column titles + help; {d} in a title is the window in days."""
    cfg = {}
    if "curve" in keys:
        cfg["curve"] = st.column_config.LineChartColumn("PnL line", width="small", help="Realized PnL adding up over the window, from every "
                                                        "position read so far. PnL can cover fewer days while a wallet is still being read.",
                                                        **({"color": ui.POS} if _accepts(st.column_config.LineChartColumn, "color") else {}))
    for k, label, group, _, helptext in COLS:
        if k not in keys:
            continue
        label = label.format(d=f"{days:g}")
        if k == "scan":
            cfg[k] = col("LinkColumn", label, help=helptext, display_text="open ↗", width="small")
        else:
            width = 44 if k == "rank" else "small" if k in ("star", "copiers", "open", "trades", "momentum", "usdg") else \
                "medium" if k in ("slf", "wallet", "style", "sim") else None
            cfg[k] = col("Column", label, help=f"{group} · {helptext}", pinned=k in ("rank", "wallet"),
                         width=width)
    return cfg


def styled(df, css_full):
    sty = df.style.apply(lambda _: css_full.loc[df.index, df.columns], axis=None)
    return sty.format({k: v for k, v in formatters().items() if k in df.columns}, na_rep="–")


# ------------------------------------------------------------- filters ----
# What the Filters box offers; ui.py draws it. Session keys carry the board's key.
# Each select: (key, label, options, how an option reads, help); ANY = no limit.
ANY = ui.ANY


def _money(v):
    return f"${v / 1000:g}k" if v >= 1000 else f"${v:g}"


SELECTS = [
    ("f_closed", "Min closed", [ANY, 3, 10, 30, 100], lambda v: f"{v} trades",
     "Closed trades in the window (ranges opened together count once)."),
    ("f_active", "Active within", [ANY, 1, 3, 7], lambda v: "24h" if v == 1 else f"{v}d",
     "Last LP action (open, add, remove, close) this recent. Wallets idle past Settings' limit are never ranked."),
    ("f_size_min", "Min avg size", [ANY, 100, 300, 1000, 5000], _money, "Median USD per trade at least this."),
    ("f_size_max", "Max avg size", [ANY, 1000, 5000, 20000, 100000], _money, "Median USD per trade at most this."),
    ("f_worth", "Min net worth", [ANY, 1000, 10000, 100000], _money, "HYPE + USDC in the wallet + open positions."),
    ("f_roi", "Min ROI {d}D", [ANY, 0, 10, 25, 50, 100], lambda v: f"{v}%", "PnL over the window ÷ net worth now."),
    ("f_mom", "7D/{d}D at least", [ANY, 0.1, 0.25, 0.5], lambda v: f"{v:g}",
     "Share of the window's PnL made in the last 7 days: still making money now, not just weeks ago."),
    ("f_usdg", "Min USDC %", [ANY, 50, 90, 100], lambda v: f"{v}%", "Share of deposits in USDC-paired pools."),
    ("f_win", "Min win", [ANY, 50, 60, 70, 80, 90], lambda v: f"{v}%", "Winning positions out of decided ones."),
    ("f_float", "Max open loss", [ANY, 100, 1000, 10000], lambda v: "-" + _money(v), "Open PnL no worse than this."),
    ("f_dd", "Max drawdown", [ANY, 5, 10, 25, 50], lambda v: f"-{v}%", "Deepest drop no worse than this."),
    ("f_tier", "Min tier", [ANY, "Elite", "Strong", "Decent"], lambda v: f"{v}+" if v != "Elite" else v, ""),
    ("f_follow", "Followable", [ANY, "yes", "yes or maybe"], str, "Hand-followable pace (see the Followable column)."),
    ("f_style", "Style", [ANY, "ladder", "single", "bid", "ask", "2-sided"], str, "Words in the Style column."),
]
CHECKS = [
    ("f_p30", "{d}D profit only", "PnL over the window above zero."),
    ("f_p7", "7D profit only", "PnL of the last 7 days above zero."),
    ("f_usdg_only", "USDC pairs only", "Every deposit in USDC-paired pools."),
    ("f_watch", "Watchlist only", "Starred wallets."),
    ("f_slf", "Smart LP top 10", "Placed top 10 in an RH Smart LP Finder pool ranking."),
    ("f_bots", "Show bots", "Hold < 5 min or > 100 trades a day: nobody can follow those."),
]
FILTER_DEFAULTS = {**{k: ANY for k, *_ in SELECTS}, **{k: False for k, *_ in CHECKS}}
TIERS = ["Elite", "Strong", "Decent", "Weak", "Avoid"]
BUILTIN = {
    "All wallets": {},
    "Proven earners": {"f_closed": 30, "f_active": 7, "f_size_min": 300, "f_worth": 1000, "f_p30": True,
                       "f_usdg_only": True},
    "Hot this week": {"f_active": 3, "f_p7": True, "f_mom": 0.25},
    "Followable winners": {"f_follow": "yes", "f_p30": True, "f_win": 60},
    "Low drawdown": {"f_p30": True, "f_dd": 10},
    "Size $1k+": {"f_size_min": 1000},
    "Ladders": {"f_style": "ladder"},
    "Smart LP top 10": {"f_slf": True},
    "Watchlist only": {"f_watch": True},
}


def load_presets():
    con = conn()
    try:
        return Q.presets(con)
    finally:
        con.close()


def save_presets(items):
    con = conn()
    Q.save_presets(con, items)
    con.close()


OVERVIEW = ('rank', 'wallet', 'score', 'verdict', 'net', 'curve', 'net_7d', 'float', 'win_pos', 'dd', 'duration', 'size', 'style', 'copy', 'open', 'last', 'star')
ui.setup(selects=SELECTS, checks=CHECKS, builtin=BUILTIN, overview=OVERVIEW, load_presets=load_presets, save_presets=save_presets)


def apply_filters(df, board):
    s = {name: st.session_state.get(ui.fk(board, name), v) for name, v in {**FILTER_DEFAULTS, "quick": ""}.items()}
    s = {name: None if v == ANY else v for name, v in s.items()}
    m = pd.Series(True, index=df.index)
    if s["quick"]:
        q = s["quick"].strip().lower()
        m &= df["addr"].str.contains(q, regex=False) | df["label"].fillna("").str.lower().str.contains(q, regex=False)
    if not s["f_bots"]:
        m &= df["copy"] != "✗"
    at_least = {"f_closed": "closed_trades", "f_size_min": "size", "f_worth": "worth", "f_roi": "roi_nw",
                "f_mom": "momentum", "f_usdg": "usdg", "f_win": "win_pos"}
    for f, c in at_least.items():
        if s[f] is not None:
            m &= df[c] >= s[f]
    if s["f_active"] is not None:
        m &= df["last"] <= s["f_active"] * 86400
    if s["f_size_max"] is not None:
        m &= df["size"] <= s["f_size_max"]
    if s["f_float"] is not None:
        m &= df["float"].fillna(0) >= -s["f_float"]
    if s["f_dd"] is not None:
        m &= df["dd"] >= -s["f_dd"]
    if s["f_tier"]:
        m &= df["verdict"].isin(TIERS[:TIERS.index(s["f_tier"]) + 1])
    if s["f_follow"]:
        m &= df["copy"].isin(["✓"] if s["f_follow"] == "yes" else ["✓", "?"])
    if s["f_style"]:
        m &= df["style"].str.lower().str.contains(s["f_style"], regex=False)
    if s["f_p30"]:
        m &= df["net"] > 0
    if s["f_p7"]:
        m &= df["net_7d"] > 0
    if s["f_usdg_only"]:
        m &= df["usdg"] >= 99.95
    if s["f_watch"]:
        m &= df["starred"].fillna(False).astype(bool)
    if s["f_slf"]:
        m &= df["slf_rank"].notna() & (df["slf_rank"] <= 10)
    return df[m]


# -------------------------------------------------------------- header ----
def header(stt, w):
    logo = base64.b64encode(LOGO.read_bytes()).decode()
    now, state = stt["now"], w.state if w else "off"
    hist = (now - stt["data_from"]) / 86400 if stt["data_from"] else 0
    ranked = f"Ranked {ago(stt['scored_at'], now)}" if stt["scored_at"] else "Nothing ranked yet"
    led, line = ("warn", "Not connected yet") if not stt["has_rpc"] else ("bad", "Sync problem") if w and w.error else \
        ("busy", ("Ranking" if state == "scoring" else "Syncing") + (f" · {ranked.lower()}" if stt["scored_at"] else "")) \
        if state in ("syncing", "scoring") else ("ok" if stt["scored_at"] and now - stt["scored_at"] < 3 * 3600 else "warn", ranked)
    price = f"${stt['eth_usd']:,.0f}" if stt["eth_usd"] else "–"
    rows = [("Worker", state), ("Last sync", ago(stt["synced_at"], now)), ("Last ranking", ago(stt["scored_at"], now)),
            ("History loaded", f"{hist:.1f} of {stt['backfill_days']:.0f} days" if stt["backfill_days"] else f"{hist:.1f} days"),
            ("Figures cover", f"{stt['metric_days']:g} days"), ("Wallets found", f"{stt['discovered']:,}"),
            ("Priced / ranked", f"{stt['rated']:,} / {stt['scored']:,}"), ("V4 + v3 positions", f"{stt['positions']:,}"),
            ("Waiting for a price", f"{stt['queue'] + (stt.get('history_queue') or 0):,}"),
            ("RPC calls today", f"{stt.get('rpc_today', 0):,}" + (f" of {stt['rpc_cap']:,}" if stt.get("rpc_cap") else "")),
            ("HYPE", price)]
    ui.topbar(logo, "ELYSIUM", "Elysium", led, f"{line} · HYPE {price}", rows)
    if w and w.error:
        ui.notice(f"Sync stopped on an error: {ui.esc(w.error)}. It tries again by itself; the log is in Settings.")
    elif w and getattr(w, "notice", None):
        ui.notice(ui.esc(w.notice))
    elif stt.get("hype_error") and not stt.get("eth_usd"):
        ui.notice(f"No HYPE price yet, so HYPE-paired positions can't be priced: {ui.esc(stt['hype_error'])}.")
    if stt["scored"] and stt["rank_version"] != stt["rank_current"]:
        ui.notice("These rankings come from an older version of the app. The worker re-ranks right after it starts; if this "
                  "note stays, close the old Terminal window and open <b>Buka Wallet Finder.command</b> again.")


@st.fragment(run_every=LIVE_SECONDS)
def live_header():
    con = conn()
    stt = Q.status(con)
    con.close()
    first = "status" not in st.session_state
    changed = not first and (stt["scored_at"], stt["discovered"]) != (
        st.session_state["status"]["scored_at"], st.session_state["status"]["discovered"])
    st.session_state["status"] = stt
    header(stt, background_worker())
    if changed:  # new ranking landed: redraw the tables too
        st.rerun()


# --------------------------------------------------------------- board ----
def get_status(con):
    return Q.status(con)


def get_rows(con, view, kind=None):
    return Q.wallet_rows(con, view, kind)[0]


@st.cache_data(ttl=900, show_spinner=False)
def pnl_lines(addrs, days, real, _venue, scored_at):
    """Realized PnL over the window as a small line per wallet."""
    con, now, rows = conn(), int(time.time()), []
    since = now - int(days * 86400)
    for i in range(0, len(addrs), 500):
        part = addrs[i:i + 500]
        rows += con.execute(f"""SELECT owner, close_ts, pnl_usd - {'IFNULL(cost_usd, 0)' if real else '0'} FROM positions
                                WHERE owner IN ({','.join('?' * len(part))}) AND close_ts >= ? AND minted=1 AND valued=1
                                AND IFNULL(launch, 0)=0""", (*part, since)).fetchall()
    con.close()
    return ui.curves(rows, addrs, since, now)


def partial_note(stt, days):
    """What the figures leave out while history is still loading."""
    hist = (stt["now"] - stt["data_from"]) / 86400 if stt["data_from"] else 0
    return f" · {hist:.1f} of {days:g} days loaded so far" if days > 1 and hist < days - 0.5 else ""


def board_note(stt, kind, days):
    hist = (stt["now"] - stt["data_from"]) / 86400 if stt["data_from"] else 0
    cut = stt["data_from"] and stt["data_from"] > stt["launch"] + 86400
    who = KIND_BLURB[kind].format(h=stt["multiday_hours"]) if kind else "Every class together, on positions closed in the last 24 hours."
    return (who + f" Figures cover the last {days:g} day{'s' * (days != 1)}. Ranked: wallets with {stt['settings']['MIN_CLOSED']}+ "
            "closed positions" + (f" and an LP action within {stt['active_days']:g} days." if stt["active_days"] else ".")
            + (f" PnL ALL / 3M / Avg per month see {hist:.0f} days back (since {time.strftime('%d %b', time.gmtime(stt['data_from']))}), "
               "not to the chain's launch: raise History to load in Settings for more." if cut else ""))


def check_rpc(link):
    """Try an RPC before it is saved. -> (usable, what to tell the user)"""
    from rpc import RPC
    if not link.startswith(("https://", "http://")):
        return False, "An RPC link starts with https://"
    r = RPC(link, workers=1, timeout=12)
    r.patient = False
    try:
        cid = int(r.call("eth_chainId", []), 16)
    except Exception as e:  # noqa: BLE001 - whatever went wrong, say it
        return False, f"No answer from that RPC: {e}"
    if cid != config.CHAIN_ID:
        return False, f"That link is for another chain (id {cid}). Elysium is {config.CHAIN_ID}."
    try:
        head = int(r.call("eth_blockNumber", []), 16)
        r.call("eth_getBalance", ["0x" + "0" * 40, hex(int(head * 0.95))])
    except Exception:  # noqa: BLE001
        return True, "Connected to Elysium, but it couldn't read an old block. Ranking needs an archive RPC, so wallets may stay unranked."
    return True, "Connected to Elysium, old blocks included."


def connect_form():
    with st.form("connect", width=760):
        url = st.text_input("Your Elysium RPC link", type="password", placeholder="https://rpc.elysium.kinetiq.xyz", help="The public one works: https://rpc.elysium.kinetiq.xyz")
        if st.form_submit_button("Connect", type="primary") and url.strip():
            link = config.rpc_link(url)
            with st.spinner("Checking the RPC…"):
                ok, text = check_rpc(link)
            if not ok:
                st.error(text)
                return
            config.save_env({"RPC_URL": link})
            w = background_worker()
            if w:
                w.kick()
            st.success(text + " The first sync is starting.")
    st.caption("The public one works: https://rpc.elysium.kinetiq.xyz It is saved on this computer only, in .env.")


def first_run(stt):
    """The Wallets page until there is something to rank: what is done, what is running."""
    want = stt["backfill_days"] or (stt["now"] - stt["launch"]) / 86400
    hist = (stt["now"] - stt["data_from"]) / 86400 if stt["data_from"] else 0
    st.markdown("### Setting up")
    ui.steps([
        ("done" if stt["has_rpc"] else "now", "Connect to Elysium",
         f"Using {stt['rpc']}" if stt["has_rpc"] else "Paste an RPC link below. Everything else runs by itself.", None),
        ("wait" if not stt["has_rpc"] else "done" if hist >= want - 0.5 else "now", "Read LP history",
         f"{hist:.1f} of {want:.0f} days, newest first. {stt['discovered']:,} wallets and {stt['positions']:,} positions found so far.",
         min(1, hist / max(want, 1)) if stt["has_rpc"] else None),
        ("now" if stt["discovered"] and stt["has_rpc"] else "wait", "Price positions and rank wallets",
         (f"{stt['queue']:,} positions waiting for a price. " if stt["queue"] else "")
         + "The first wallets show up here while history is still loading.", None)])
    if not stt["has_rpc"]:
        connect_form()
    w = background_worker()
    if w and w.logs:
        with st.expander("What it is doing now"):
            st.code("\n".join(list(w.logs)[-15:]), language=None)


@st.fragment
def wallets_page():
    ui.keep("board")
    con = conn()
    stt = get_status(con)
    if not stt["scored"]:
        con.close()
        first_run(stt)
        return
    real, v = st.session_state.get("real", False), stt.get("venue", "")
    counts = {**stt["kinds"], "day": None}
    names = {**KIND_LABEL, "day": "Last 24h"}
    with st.container(horizontal=True, vertical_alignment="center", key="tools"):
        cls = ui.choice("Class", list(names), "cls", max(KIND_LABEL, key=lambda k: (k == "multiday" and bool(stt["kinds"].get(k)),
                        stt["kinds"].get(k, 0))), group="board",
                        fmt=lambda k: names[k] + (f"  {counts[k]:,}" if counts.get(k) is not None else ""))
        kind = cls if cls in KIND_LABEL else None
        key = f"{v}_{cls}" if v else cls
        days = stt["metric_days"] if kind else 1
        ui.filter_bar(key, days)
        table = st.selectbox("Columns", list(ui.VIEWS), key=ui.K("table_view", "Overview", "board"), width=170,
                             label_visibility="collapsed", help="Which columns the table shows")
    ui.preset_row(key)
    rows = get_rows(con, ("" if kind else "d1") + ("real" if real else "raw"), kind)
    df = frame(rows, stt["now"], stt["data_from"])
    if df.empty:
        con.close()
        st.info(f"No {KIND_LABEL[kind].lower()} wallet is ranked yet." if kind else
                "No wallet closed a position in the last 24 h yet.")
        return
    shown = apply_filters(df, key)
    bots = 0 if st.session_state.get(ui.fk(key, "f_bots")) else int((df["copy"] == "✗").sum())
    if not kind:
        shown = shown.head(100)
    ui.chips(key, days, len(shown), len(df), f"{KIND_LABEL[kind].lower() + ' ' if kind else ''}wallets"
             + ("" if kind else " with a close in the last 24 h") + (f" · {bots:,} too fast to follow left out" if bots else "")
             + partial_note(stt, days))
    if shown.empty:
        con.close()
        st.info("No wallet matches these filters. Take one off above, or pick “All wallets”.")
        return
    css_full, shown = heat(df), shown.head(1500).copy()
    keys = [c[0] for c in COLS if not (kind and c[0] == "kind") and not (days == 1 and c[0] in SHORT_WINDOW_ONLY)]
    keys = ui.view_keys(table, COLS, keys)
    if table == "Overview":
        css_full = ui.calm(css_full, df, COLS)
        lines = pnl_lines(tuple(df["addr"]), days, real, v, stt["scored_at"])
        shown["curve"] = [lines[a] for a in shown["addr"]]
        css_full["curve"] = ""
    con.close()
    ui.wallet_table(styled(shown[keys], css_full), shown["addr"], f"grid_{key}_{table}", dossier,
                    column_config=column_config(keys, days), height=auto_height(len(shown), 700))
    st.caption("Click a row to open the wallet. Hover a column title for what it means.")
    with st.expander("How this board works, and what every column means"):
        st.markdown(board_note(stt, kind, days))
        field_guide()


# ------------------------------------------------------------- dossier ----
@st.dialog("Wallet", width="large", on_dismiss=ui.closed)
def dossier(addr):
    addr = ui.dossier_addr(addr)
    con = conn()
    d = Q.wallet_detail(con, addr)
    stt = Q.status(con)
    now = stt["now"]
    real = st.session_state.get("real", False)
    m = (d["metrics"] or {}).get("real" if real else "raw")
    lab = d["label"] or {}
    bits = [lab["label"]] if lab.get("label") else []
    if m:
        bits += [KIND_LABEL.get(m.get("kind"), "") + (" reference" if m.get("kind_set") else ""), m.get("style"),
                 {"✓": "followable by hand", "?": "maybe followable", "✗": "bot pace"}.get(m.get("copy"))]
    else:
        bits.append("Not ranked yet: it needs a few closed, priced positions")

    def star():
        c = conn()
        Q.set_label(c, addr, starred=not lab.get("starred"))
        c.close()
    ui.dossier_head(addr, m, VERDICT_BG.get((m or {}).get("verdict"), ""), " · ".join(x for x in bits if x),
                    [("Elyscan", d["explorer"])], bool(lab.get("starred")), star)
    t_sum, t_pos, t_all, t_note = st.tabs(["Summary", "Positions", "All figures", "Label and notes"])
    pos = pd.DataFrame(d["positions"])
    with t_sum:
        if m:
            recover = "–" if not m.get("recover") and not m.get("recover_open") else \
                (">" if m.get("recover_open") else "") + dur(m["recover"])
            trades = m.get("trades", m.get("pos"))
            days = f"{stt['metric_days']:g}D"
            mom = m.get("momentum")
            since = f" (since {time.strftime('%d %b', time.gmtime(m['hist_from']))})" if m.get("hist_from") else ""
            cells = [("Score", f1(m["score"])), ("Net worth", usd(m.get("worth"))), (f"PnL {days}", usd(m["net"])),
                     (f"ROI {days}", pct(m.get("roi_nw"), 1)), (f"Capital ROI {days}", pct(m.get("roi_win"), 1)),
                     ("ROI/mo", pct(m["roi"], 1)),
                     ("PnL 7D", usd(m.get("net_7d"))), (f"7D/{days}", "–" if mom is None else f"{mom:.2f}"),
                     ("PnL 24h", usd(m.get("net_1d"))), ("Open PnL", usd(m["float"])),
                     (f"Total {days}", usd(m.get("total", m["net"] + m["float"]))),
                     ("Avg / month", usd(m.get("avg_month"))), ("PnL 3M", usd(m.get("pnl_3m"))),
                     ("PnL ALL" + since, usd(m.get("pnl_all"))), ("ROI ALL", pct(m.get("roi_all"), 1)),
                     ("Win", pct(m.get("win_pos"))), ("Trade win", pct(m["win"])),
                     ("Profit factor", pf_fmt(m.get("pf"))), ("Green days", pct(m["daily"])),
                     ("Max DD", pct(m["dd"], 1)), ("Recovery", recover), (f"Fees {days}", usd(m["fees"])),
                     ("Avg size", usd(m["size"])), ("Hold", dur(m["duration"])), ("Range", range_fmt(m["range"])),
                     ("Trades", f"{trades} · {m.get('closed_trades', m['closed'])} closed"),
                     ("Flat trades", pct(m.get("flat"))), ("Open", f"{m['open']}"),
                     ("Deployed", usd(m["open_now"])), ("USDC %", pct(m.get("usdg"))),
                     ("Early launches", m.get("early") or 0),
                     ("Entry mcap", usd(m.get("mcap")))]
            ui.show_reading(*ui.read_wallet(m, stt["metric_days"], dur))
            ui.key_figures(cells, days)
            if m.get("priced_from"):
                st.caption(f"PnL {days} covers only its last {(now - m['priced_from']) / 86400:.1f} days so far: its "
                           "older positions in the window are still in the pricing queue.")
            elif m.get("span_days") is not None and m["span_days"] < stt["metric_days"] - 0.5:
                st.caption(f"Measured over its last {m['span_days']:.1f} days: it has been active that long.")
            if m.get("hist_gap"):
                st.caption(f"PnL ALL leaves out {m['hist_gap']:,} older positions not priced yet.")
        if not pos.empty:
            pos["pnl"] = pos["pnl_usd"] - (pos["cost_usd"].fillna(0) if real else 0)
            closed = pos[pos["close_ts"].notna() & (pos["minted"] == 1) & (pos["valued"] == 1) & (pos["launch"] == 0)
                         & pos["pnl"].notna()].sort_values("close_ts")
            st.markdown(f"#### Realized PnL over time{' · real' if real else ''}")
            if len(closed) >= 2:
                closed = closed.assign(total=closed["pnl"].cumsum(), when=pd.to_datetime(closed["close_ts"], unit="s"))
                base = alt.Chart(closed)
                line = base.mark_line(interpolate="step-after", strokeWidth=2, color="#3987e5").encode(
                    x=alt.X("when:T", title=None), y=alt.Y("total:Q", title="USD"),
                    tooltip=[alt.Tooltip("when:T", title="closed"), alt.Tooltip("pair:N", title="pool"),
                             alt.Tooltip("pnl:Q", title="this close", format="$,.2f"),
                             alt.Tooltip("total:Q", title="total", format="$,.2f")])
                dots = base.mark_circle(size=60, color="#3987e5").encode(x="when:T", y="total:Q",
                                                                        tooltip=line.encoding.tooltip)
                zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color="#2b3a4f", strokeDash=[3, 3]).encode(y="y:Q")
                st.altair_chart((zero + line + dots).properties(height=200).configure_view(strokeWidth=0)
                                .configure_axis(gridColor="#1e2938", labelColor="#8592a6", domainColor="#2b3a4f"),
                                **stretch(st.altair_chart))
            else:
                st.caption("Needs at least two closed, priced positions.")
    with t_pos:
        if pos.empty:
            st.caption("No positions here yet.")
        if not pos.empty:
            if len(pos) >= 300:
                st.caption("The newest 300.")

            def status_of(r):
                if not r["minted"]:
                    return "opened before history"
                if r["valued"] == 2:
                    return "not priceable"
                if r["launch"]:
                    return "token launch · not scored"
                return ("single-sided" if r["single"] else "two-sided") if r["valued"] == 1 else "not priced yet"
            legs = pos.groupby(["pool", "open_block"])["token_id"].transform("size")
            view = pd.DataFrame({
                "Pair": pos["pair"], "Opened": (now - pos["open_ts"]).map(lambda s: dur(s) + " ago"),
                "Trade": legs.map(lambda n: f"ladder ×{n}" if n > 1 else "single"),
                "Hold": pos.apply(lambda r: dur((r["close_ts"] if pd.notna(r["close_ts"]) else now) - r["open_ts"])
                                  + ("" if pd.notna(r["close_ts"]) else " · open"), axis=1),
                "Range": pos["range"].map(range_fmt), "In": pos["dep_usd"],
                "Out": pos.apply(lambda r: (r["wd_usd"] or 0) + (r["now_usd"] or 0) if r["valued"] == 1 else None, axis=1),
                "Fees": pos["fee_usd"], "PnL": pos["pnl"], "Status": pos.apply(status_of, axis=1),
                "NFT": pos["token_id"].map(lambda t: f"{config.EXPLORER}/token/{config.POSITION_MANAGER}/instance/{t}"),
            })
            pnl_css = view["PnL"].map(lambda v: "" if pd.isna(v) else f"color: {'#5aa2ff' if v >= 0 else '#ff7b7b'}")
            sty = view.style.apply(lambda _: pd.DataFrame({"PnL": pnl_css}, index=view.index).reindex(columns=view.columns,
                                                                                                    fill_value=""), axis=None)
            st.dataframe(sty.format({"In": usd, "Out": usd, "Fees": usd, "PnL": lambda v: ("+" if v > 0 else "") + usd(v)},
                                    na_rep="–"),
                         hide_index=True, **stretch(st.dataframe), height=320,
                         column_config={"NFT": st.column_config.LinkColumn("NFT", display_text=r"instance/(\d+)$")})
    with t_all:
        if m:
            ui.all_figures(cells)
        else:
            st.caption("Figures appear once it is ranked.")
    with t_note:
        refs = {"": "Not a reference", "multiday": "Multiday reference", "degen": "Degen reference"}
        with st.form(f"label_{addr}", border=False):
            a, r = st.columns(2)
            label = a.text_input("Label", value=lab.get("label") or "", placeholder="e.g. Cactus")
            notes = st.text_area("Notes", value=lab.get("notes") or "", height=100)
            ref = r.selectbox("Reference", list(refs), format_func=refs.get, index=list(refs).index(lab.get("ref") or ""),
                              help="A reference wallet stands for its class: every wallet of that class shows how close "
                                   "it plays to it (Like ref), and the reference keeps this class.")
            if st.form_submit_button("Save", type="primary"):
                Q.set_label(con, addr, label.strip() or None, notes.strip() or None, ref=ref, starred=lab.get("starred"))
                st.toast("Saved" + (" · its class applies from the next ranking pass" if ref != (lab.get("ref") or "")
                                    else ""))
    con.close()


# ------------------------------------------------------------ twin tab ----
def twins():
    con = conn()
    real = st.session_state.get("real", False)
    rows, _ = Q.wallet_rows(con, "real" if real else "raw")
    if not rows:
        st.info("No ranked wallets yet.")
        con.close()
        return
    st.caption("Matches how a wallet LPs: hold time, range width, ladder size, bid / ask side, HYPE vs USDC, token "
               "size at entry, trade size, pace, overlap, pool fee, win rate. Scores are within each class. Click a row to open the wallet.")
    options = {r["addr"]: f"#{r['rank']} {short(r['addr'])}{' · ' + r['label'] if r.get('label') else ''} · "
                          f"{r.get('style') or ''} · score {r['score']:.1f}" for r in rows}
    c1, c2 = st.columns([2, 3])
    pick = c1.selectbox("Ranked wallet", list(options), format_func=options.get, index=None,
                        placeholder="Pick a ranked wallet…")
    typed = c2.text_input("…or paste any address", key=ui.K("twin_addr", ""), placeholder="0x…")
    addr = (typed.strip() or pick or "").lower()
    if not addr:
        con.close()
        return
    res = Q.similar(con, addr, "real" if real else "raw")
    con.close()
    if res.get("error"):
        st.warning(res["error"])
        return
    t = res["target"]
    st.markdown(f"Matching **{short(t['addr'])}**{' (' + t['label'] + ')' if t.get('label') else ''}: "
                f"{KIND_LABEL.get(t.get('kind'), '')} · {t.get('style') or ''} · hold {dur(t['duration'])} · "
                f"range {range_fmt(t['range'])} · "
                f"size {usd(t['size'])} · ETH {pct(t['eth'])} · score {f1(t['score'])}")
    stt = st.session_state.get("status") or {}
    df = frame(res["rows"], stt.get("now", time.time()), stt.get("data_from"))
    df["match"] = [r["sim"] for r in res["rows"]]
    keys = ["match", "score", "wallet", "kind", "verdict", "net", "net_7d", "total", "roi", "win", "pf", "dd", "style",
            "duration", "range", "size", "usdg", "mcap", "trades", "concur", "star", "scan"]
    css = heat(df)
    css["match"] = ""
    sty = df[keys].style.apply(lambda _: css.loc[df.index, keys], axis=None)
    fm = formatters()
    fm["match"] = lambda v: f"{v:.0f}%"
    cc = column_config(keys, (st.session_state.get("status") or {}).get("metric_days", 30))
    cc["match"] = col("Column", "Match", help="How close its LP style is to the target.", pinned=True)
    ui.wallet_table(sty.format({k: v for k, v in fm.items() if k in keys}, na_rep="–"), df["addr"], "twin_grid", dossier,
                    column_config=cc, height=auto_height(len(df), 560))


# ------------------------------------------------------------ pools tab ---
def pools_tab():
    import pools as PL
    with st.expander("How to read this table"):
        st.markdown("Which pool pays LPs the most fee per \\$ right now. Pools, volume, TVL and market cap from "
                   "GeckoTerminal (every DEX on Elysium); fee tier read on chain, so 0% wash pools drop out. "
                   "**\\$/1k** = fee earned per \\$1,000 of liquidity in that window; **pace** = last hour's volume vs its "
                   "24h hourly average; **blend** = APR 1h and 24h together. TVL counts every LP, in range or not.")
    c = st.columns([1.2, 1.2, 1.2, 1, 1.2, 0.9], vertical_alignment="bottom")
    min_mcap = c[0].number_input("Min mcap $", 0, value=PL.DEFAULTS["min_mcap"], step=100_000, key="pl_mcap")
    min_tvl = c[1].number_input("Min TVL $", 0, value=PL.DEFAULTS["min_tvl"], step=1_000, key="pl_tvl")
    min_v1 = c[2].number_input("Min vol 1h $", 0, value=0, step=1_000, key="pl_v1")
    quote = c[3].selectbox("Pair with", ["any", "HYPE", "WHYPE", "USDC"], key="pl_quote")
    sort = c[4].selectbox("Sort by", list(PL.SORTS), key="pl_sort",
                          format_func={"blend": "blend (1h + 24h)", "1h": "APR 1h", "24h": "APR 24h",
                                       "pace": "pace", "tvl": "TVL", "vol1h": "volume 1h",
                                       "vol24h": "volume 24h"}.get)
    fresh = c[5].button("Scan now", help="A scan takes about a minute (GeckoTerminal's free rate limit); "
                                         "one younger than 5 minutes is reused otherwise.")
    if not fresh and not PL.cached() and not st.session_state.get("pl_scanned"):
        st.info("Click **Scan now** to load the pools (about a minute).")
        return
    bar = st.progress(0.0, text="Scanning pools…") if fresh or not PL.cached() else None
    prog = (lambda i, n: bar.progress((i + 1) / n, text=f"GeckoTerminal {i + 1}/{n}…")) if bar else None
    try:
        res = PL.best(config.load_env(), min_mcap=min_mcap, min_tvl=min_tvl, sort=sort, n=200, min_vol_1h=min_v1,
                      quote=None if quote == "any" else quote, fresh=fresh, progress=prog)
    except PL.PoolsError as e:
        st.error(str(e))
        return
    finally:
        if bar:
            bar.empty()
    st.session_state["pl_scanned"] = True
    st.markdown(f"{res['scanned']} pools scanned {ago(res['at'], time.time())} · **{res['passed_filters']}** pass "
                f"the filters · {res['zero_fee']} of those pay 0% · {len(res['fee_unknown'])} with an unknown fee")
    for e in res["errors"]:
        st.warning(e)
    if not res["rows"]:
        st.info("No pool passes these filters.")
        return
    df = pd.DataFrame(res["rows"])
    df["flags"] = df["flags"].map(", ".join)
    for k in ("mcap", "pace", "chg_1h", "chg_24h"):
        df[k] = pd.to_numeric(df[k], errors="coerce")
    keys = ["pair", "dex", "fee_pct", "tvl", "mcap", "vol_1h", "vol_24h", "per1k_1h", "per1k_24h", "apr_1h",
            "apr_24h", "pace", "blend", "chg_1h", "chg_24h", "traders_24h", "flags", "gt", "dexscreener"]
    money = lambda v: usd(v)
    sty = df[keys].style.format({"fee_pct": lambda v: f"{v:.3g}%", "tvl": money, "mcap": money, "vol_1h": money,
                                 "vol_24h": money, "per1k_1h": lambda v: f"${v:.2f}",
                                 "per1k_24h": lambda v: f"${v:.2f}", "apr_1h": pct, "apr_24h": pct,
                                 "blend": pct, "pace": lambda v: "–" if v is None else f"{v:.1f}×",
                                 "chg_1h": lambda v: "–" if v is None else f"{v:+.1f}%",
                                 "chg_24h": lambda v: "–" if v is None else f"{v:+.0f}%"}, na_rep="–")
    st.dataframe(sty, hide_index=True, height=auto_height(len(df), 640), **stretch(st.dataframe), column_config={
        "pair": col("Column", "Pair", pinned=True),
        "dex": "DEX",
        "fee_pct": col("Column", "Fee", help="Fee tier. Read on chain (V4: the pool's fee now; dynamic-fee pools: "
                                             "median fee of the last hour's swaps); other DEXes: from the name."),
        "tvl": "TVL", "mcap": col("Column", "Mcap", help="Token side's market cap (FDV when there's none)."),
        "vol_1h": "Vol 1h", "vol_24h": "Vol 24h",
        "per1k_1h": col("Column", "$/1k 1h", help="Fee earned per $1,000 of liquidity in the last hour."),
        "per1k_24h": col("Column", "$/1k 24h", help="Fee earned per $1,000 of liquidity in the last 24 hours."),
        "apr_1h": "APR 1h", "apr_24h": "APR 24h",
        "pace": col("Column", "Pace", help="Last hour's volume vs its 24h hourly average (2× = twice as busy)."),
        "blend": col("Column", "Blend", help="Geometric mean of APR 1h and APR 24h: high only if it pays now "
                                             "and paid all day."),
        "chg_1h": "Price 1h", "chg_24h": "Price 24h", "traders_24h": "Traders 24h", "flags": "Flags",
        "gt": col("LinkColumn", "GeckoTerminal", display_text="open ↗"),
        "dexscreener": col("LinkColumn", "DexScreener", display_text="open ↗"),
    })
    if res["fee_unknown"]:
        st.caption("Fee unknown, not ranked: " + ", ".join(res["fee_unknown"][:15]))


# ------------------------------------------------------------ watchlist ---
def watchlist():
    con = conn()
    labs = [dict(r) for r in con.execute("SELECT * FROM labels ORDER BY added DESC")]
    rows, _ = Q.wallet_rows(con, "real" if st.session_state.get("real") else "raw")
    con.close()
    with st.expander("Add wallets", expanded=not labs):
        text = st.text_area("Paste wallets, one per line. Text after an address becomes its label "
                            "(a pasted LP Agent sheet works too).", height=110,
                            placeholder="0x74b26ec2754dcbd27e43a2a527e38005358a772e, Cactus")
        if st.button("Add to watchlist", disabled=not text.strip()):
            c = conn()
            got = Q.import_text(c, text, "paste")
            c.close()
            st.toast(f"Added {got['added']} wallet(s)")
            st.rerun()
    if not labs:
        st.info("Nothing here yet. Star a wallet in its dossier, or paste some above.")
        return
    scored = {r["addr"]: r for r in rows}
    data = []
    for lab in labs:
        r = scored.get(lab["addr"], {})
        slf = r.get("slf")
        data.append({
            "Wallet": lab["addr"], "★": bool(lab["starred"]), "Label": lab["label"] or "", "Notes": lab["notes"] or "",
            "From": lab["source"] or "",
            "Reference": lab.get("ref") or "", "Class": KIND_LABEL.get(r.get("kind"), "–"),
            "Score": r.get("score"), "Tier": r.get("verdict") or "not ranked yet", "Realized": r.get("net"),
            "ROI/mo": r.get("roi"), "Win %": r.get("win"), "Style": r.get("style") or "",
            "Early": r.get("early") or 0,
            "Explorer": f"{config.EXPLORER}/address/{lab['addr']}", "Remove": False,
        })
    df = pd.DataFrame(data)
    for col in ("Score", "Realized", "ROI/mo", "Win %"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    edited = st.data_editor(
        df, hide_index=True, key="watch_editor", **stretch(st.data_editor),
        disabled=["Wallet", "From", "Class", "Score", "Tier", "Realized", "ROI/mo", "Win %", "Style",
                  "Early", "Explorer"],
        column_config={
            "Reference": st.column_config.SelectboxColumn(
                options=["", "multiday", "degen"], help="Reference wallet of that class: wallets of the class show how "
                "close they play to it, and it keeps the class."),
            "Score": st.column_config.NumberColumn(format="%.1f"),
            "Realized": st.column_config.NumberColumn(format="$%.2f"),
            "ROI/mo": st.column_config.NumberColumn(format="%.1f%%"),
            "Win %": st.column_config.NumberColumn(format="%.0f%%"),
            "Explorer": st.column_config.LinkColumn(display_text="open ↗"),
            "Remove": st.column_config.CheckboxColumn(help="Tick, then Save changes"),
        })
    if st.button("Save changes", type="primary"):
        c = conn()
        for (_, old), (_, new) in zip(df.iterrows(), edited.iterrows()):
            if new["Remove"]:
                Q.delete_label(c, new["Wallet"])
            elif (old["Label"], old["Notes"], old["★"], old["Reference"]) != \
                    (new["Label"], new["Notes"], new["★"], new["Reference"]):
                c.execute("UPDATE labels SET label=?, notes=?, starred=?, ref=? WHERE addr=?",
                          (new["Label"] or None, new["Notes"] or None, 1 if new["★"] else 0, new["Reference"] or None,
                           new["Wallet"]))
        c.commit()
        c.close()
        st.toast("Watchlist saved")
        st.rerun()
    pick = st.selectbox("Open a dossier", [""] + [d["Wallet"] for d in data],
                        format_func=lambda a: "Pick a wallet…" if not a else short(a) + "  " + next(
                            (x["Label"] for x in data if x["Wallet"] == a), ""), label_visibility="collapsed")
    if pick and st.session_state.get("shown_watch") != pick:
        st.session_state["shown_watch"] = pick
        ui.open_dossier(pick, [d["Wallet"] for d in data], dossier)
    elif not pick:
        st.session_state.pop("shown_watch", None)


# ------------------------------------------------------ vs RH Discovery ---
def rhd_check():
    import compare
    st.markdown("#### Check our figures against RH Discovery")
    st.caption("On RH Discovery, select rows of its table (the header row too, if you like), copy them (⌘C) and "
               "paste them here. Each wallet is matched to ours by its short address and its figures are set next "
               "to ours: ✓ within tolerance, ✗ further apart. Both sides count PnL, net worth, ROI and win rate "
               "the same way (see the field guide).")
    text = st.text_area("RH Discovery rows", key="rhd_text", height=150,
                        placeholder="46\t79.0\t0x5784…4ffd\t$2866\t+$3858\t+134.6%\t…")
    if not text.strip():
        return
    rows = compare.parse(text)
    if not rows:
        st.warning("No rows with a wallet (0x…) cell found in what you pasted.")
        return
    con = conn()
    res = compare.compare(con, rows)
    con.close()
    s = res["summary"]
    pills = [f"<b>{s['pasted']}</b> pasted", f"<b>{s['ranked']}</b> ranked by us",
             f"<b>{s['not_ranked']}</b> found, not ranked", f"<b>{s['not_in_data']}</b> not in our data"]
    if s["ambiguous"]:
        pills.append(f"<b>{s['ambiguous']}</b> ambiguous")
    pills += [f"{p['label']} <b>{p['same']}/{p['compared']}</b> ✓" for p in s["per_metric"].values() if p["compared"]]
    st.markdown('<div class="pills">' + "".join(f"<span>{x}</span>" for x in pills) + "</div>", unsafe_allow_html=True)
    fmt = {"win_pos": lambda v: pct(v, 1), "roi_nw": lambda v: pct(v, 1), "roi_all": lambda v: pct(v, 1)}
    recs, css = [], []
    for r in res["rows"]:
        rec = {"Wallet": r["wallet"], "Ours": r["status"] + (f": {r['reason']}" if r["reason"] else "")}
        mark = {"Wallet": "", "Ours": "" if r["status"] == "ranked" else "color: #fab219"}
        for c in r["checks"] or [{"key": k, "label": lab, "theirs": r["rhd"].get(k), "ours": None, "same": None}
                                 for k, lab, _ in compare.CHECKS]:
            f = fmt.get(c["key"], usd)
            rec[f"{c['label']} · RHD"] = f(c["theirs"]) if c["theirs"] is not None else "–"
            rec[f"{c['label']} · ours"] = (f(c["ours"]) if c["ours"] is not None else "–") +                 ("" if c["same"] is None else " ✓" if c["same"] else " ✗")
            mark[f"{c['label']} · RHD"] = ""
            mark[f"{c['label']} · ours"] = "" if c["same"] is None else \
                f"background-color: rgba({BLUE},0.22)" if c["same"] else f"background-color: rgba({RED},0.22)"
        rec["Notes"] = " · ".join(r["notes"])
        mark["Notes"] = ""
        recs.append(rec)
        css.append(mark)
    df, cdf = pd.DataFrame(recs), pd.DataFrame(css)
    st.dataframe(df.style.apply(lambda _: cdf[df.columns], axis=None), hide_index=True, **stretch(st.dataframe),
                 height=auto_height(len(df), 620))
    for note in compare.explain(s):
        st.caption(note)


# ------------------------------------------------------------- settings ---
CALL_SPLITS = ["share", "rpc1", "rpc2"]
CALL_SPLIT_NAME = {"share": "both, shared", "rpc1": "RPC 1 (RPC 2 as backup)", "rpc2": "RPC 2 (RPC 1 as backup)"}


def settings():
    stt = st.session_state.get("status") or {}
    cfg = config.load_env()
    src = f" (from {cfg['RPC_SOURCE']})" if cfg["RPC_SOURCE"] not in ("", "settings") else ""
    with st.form("settings"):
        t_conn, t_rank, t_sync, t_web = st.tabs(["Connection", "Ranking", "Sync and quota", "Web showcase"])
        t_conn.caption("Saved to .env in this folder on this computer only (git-ignored). Leave a field empty to keep it.")
        rpc = t_conn.text_input(f"RPC 1 · sync goes here first · now: {config.mask(cfg['RPC_URL']) or 'not set'}"
                            f"{src}", type="password", placeholder="https://rpc.elysium.kinetiq.xyz")
        call = t_conn.text_input(f"RPC 2 · works alongside RPC 1 (Alchemy API key, or any RPC link) · now: "
                             f"{config.mask(cfg['CALL_RPC_URL']) or 'not set: RPC 1 does everything'}",
                             type="password", placeholder="your Alchemy API key, or https://…",
                             help="With two RPCs, price reads are shared between them, and whichever one "
                                  "rate limits or runs out of quota rests while the other carries on (sync too).")
        now_pub = "publish link set" if cfg["VERCEL_PUBLISH_URL"] else \
            "Blob token set (these expire: use the publish link)" if cfg["VERCEL_BLOB_TOKEN"] else "not set"
        blob = t_web.text_input(f"Web showcase · publish link · {now_pub}", type="password",
                             placeholder="https://<your site>.vercel.app/api/publish?key=…",
                             help="Your site's publish link (README: Web showcase). With it, the worker uploads a "
                                  "read-only copy of the boards after each ranking. Labels, notes, the watchlist "
                                  "and keys never go out. A Blob read-write token works here too, until it expires.")
        slot = ui.setting_slots({"Ranking": t_rank, "Sync and quota": t_sync, "Web showcase": t_web})
        since_launch = int((time.time() - config.CHAIN_LAUNCH_TS) / 86400) + 1
        vals = {
            "BACKFILL_DAYS": slot("BACKFILL_DAYS").text_input("History to load (days)", cfg["BACKFILL_DAYS"],
                                          help=f"0 loads from block 1 (chain genesis, 19 Oct 2026; public mainnet 9 Nov 2026, "
                                               f"{since_launch} days ago). More history = more blocks to sync."),
            "METRIC_DAYS": slot("METRIC_DAYS").text_input("Performance window (days)", cfg["METRIC_DAYS"],
                                        help="Every figure covers this many days; a wallet needs Min closed "
                                             "positions inside it to be ranked at all."),
            "ACTIVE_DAYS": slot("ACTIVE_DAYS").text_input("Leave out wallets idle for (days, 0 = never)", cfg["ACTIVE_DAYS"],
                                        help="Wallets with no LP action for this long aren't ranked or shown."),
            "MIN_CLOSED": slot("MIN_CLOSED").text_input("Min closed positions", cfg["MIN_CLOSED"],
                                       help="1 is the default: the chain is young. Raise it once the board is noisy."),
            "EARLY_MINUTES": slot("EARLY_MINUTES").text_input("Early LP window (minutes after a launch)", cfg.get("EARLY_MINUTES") or "30",
                                          help="A wallet that opens a position in an ElysiumPad launch pool within "
                                               "this many minutes of the locked position counts as early."),
            "MULTIDAY_HOURS": slot("MULTIDAY_HOURS").text_input("Multiday from (median hold, hours)", cfg["MULTIDAY_HOURS"],
                                           help="Wallets whose trades' median hold reaches this are Multiday "
                                                "players; below it, Degen players."),
            "SELL_SLIPPAGE_PCT": slot("SELL_SLIPPAGE_PCT").text_input("Real PnL slippage %", cfg["SELL_SLIPPAGE_PCT"]),
            "SCORE_POSITIONS_PER_RUN": slot("SCORE_POSITIONS_PER_RUN").text_input("Positions priced per run", cfg["SCORE_POSITIONS_PER_RUN"]),
            "SYNC_MINUTES": slot("SYNC_MINUTES").text_input("Minutes between syncs", cfg["SYNC_MINUTES"]),
            "RPC_WORKERS": slot("RPC_WORKERS").text_input("Parallel RPC requests", cfg["RPC_WORKERS"]),
            "PUBLISH_MINUTES": slot("PUBLISH_MINUTES").text_input("Web showcase: upload every (minutes)", cfg["PUBLISH_MINUTES"],
                                            help="Each upload is one write to your Vercel Blob store; fewer "
                                                 "uploads keep you well inside the free plan."),
            "RPC_CALLS_PER_DAY": slot("RPC_CALLS_PER_DAY").text_input("RPC calls per day (0 = no limit)", cfg["RPC_CALLS_PER_DAY"],
                                              help="All of the worker's RPC calls, counted per UTC day. Once "
                                                   "reached, pricing waits for the next day; sync and the board "
                                                   "carry on. What matters most is priced first. Alchemy's free "
                                                   "plan is about 30M compute units a month: ~35,000 calls a day."),
            "CALL_SPLIT": slot("CALL_SPLIT").selectbox("With two RPCs, price reads go to", CALL_SPLITS,
                                      index=CALL_SPLITS.index(cfg["CALL_SPLIT"]) if cfg["CALL_SPLIT"] in CALL_SPLITS
                                      else 0, format_func=CALL_SPLIT_NAME.get,
                                      help="Put the price reads on the RPC with the bigger quota; the other one "
                                           "steps in only while it rests or is out of quota."),
        }
        if st.form_submit_button("Save", type="primary"):
            upd = {k: v.strip() for k, v in vals.items() if v.strip() and v.strip() != cfg[k]}
            for k, v in (("RPC_URL", rpc), ("CALL_RPC_URL", call)):
                if v.strip():
                    upd[k] = config.rpc_link(v) if k in ("RPC_URL", "CALL_RPC_URL") else v.strip()
            bad_blob = False
            if blob.strip():  # the site's publish link, or a Blob token
                link = config.publish_link(blob)
                if link and config.split_publish_link(link)[1]:
                    upd["VERCEL_PUBLISH_URL"] = link
                elif config.blob_store_id(config.blob_token(blob)):
                    upd["VERCEL_BLOB_TOKEN"] = config.blob_token(blob)
                else:
                    bad_blob = True
            bad = [k for k in ("RPC_URL", "CALL_RPC_URL") if k in upd and not upd[k].startswith(("https://", "http://"))]

            def not_number(v):
                try:
                    return float(v) < 0
                except ValueError:
                    return True
            nan = [k for k in vals if k in upd and k != "CALL_SPLIT" and not_number(upd[k])]
            if bad:
                st.error("An RPC needs a link starting with https:// (or, for RPC 2, just an Alchemy API key)")
            elif bad_blob:
                st.error("Paste the site's whole publish link, https://<your site>.vercel.app/api/publish?key=… "
                         "(or a Blob read-write token, vercel_blob_rw_…).")
            elif nan:
                st.error("These need a number (0 or more): " + ", ".join(nan))
            elif upd:
                config.save_env(upd)
                w = background_worker()
                if w:
                    w.kick()
                st.success("Saved. Sync restarts with the new settings.")
    w = background_worker()
    st.markdown("#### Sync")
    with st.container(horizontal=True):
        if st.button("Sync now", disabled=w is None, icon=":material/sync:"):
            w.kick()
            st.toast("Sync started")
        test = st.button("Test connection", icon=":material/network_check:")
    if test:
        links = [(name, url) for name, url in [("RPC 1", cfg["RPC_URL"]), ("RPC 2", cfg["CALL_RPC_URL"])] if url]
        if not links:
            st.warning("No RPC saved yet.")
        for name, url in links:
            with st.spinner(f"Testing {name}…"):
                ok, text = check_rpc(url)
            (st.success if ok and "couldn't" not in text else st.warning if ok else st.error)(f"{name}: {text}")
    st.caption(f"Worker: {w.state if w else 'off'}" + (f" · error: {w.error}" if w and w.error else "")
               + f" · syncs every {cfg['SYNC_MINUTES']} min · page refreshes every {LIVE_SECONDS}s")
    if w:
        with st.expander("Sync log", expanded=bool(w.error)):
            st.code("\n".join(list(w.logs)[-80:]) or "(no log yet)", language=None)
    slf = stt.get("smart_lp") or {}
    if slf.get("url") or slf.get("saved") or slf.get("ranked"):
        st.caption(f"RH Smart LP Finder: {slf.get('saved', 0)} saved wallets and {slf.get('ranked', 0)} wallets from "
                   f"its pool rankings imported.")
    pub = stt.get("published") or {}
    if stt.get("has_publish") or pub:
        c1, c2 = st.columns([1, 5])
        if c1.button("Publish now", disabled=not stt.get("has_publish")):
            import publish
            con = conn()
            try:
                publish.publish(con, cfg, log=lambda *a: None)
                st.toast("Published to the web showcase")
            except publish.PublishError as e:
                st.error(str(e))
            con.close()
        note = (f"Web showcase: last upload {ago(pub['at'], stt.get('now', time.time()))} · {pub.get('wallets', 0):,} "
                f"wallets · {pub.get('bytes', 0) / 1024:.0f} KB") if pub.get("at") else "Web showcase: nothing uploaded yet"
        if stt.get("publish_error"):
            note += f" · last try failed: {stt['publish_error']}"
        c2.caption(note)


def field_guide():
    legend = "".join(f'<span class="sw" style="background:rgba({RED},{a})"></span>' for a in reversed(STEPS)) + \
        '<span class="sw"></span>' + "".join(f'<span class="sw" style="background:rgba({BLUE},{a})"></span>' for a in STEPS)
    body = f'<div class="legend">Cell colour against the other ranked wallets (PnL / Open PnL / ROI: above or ' \
           f'below zero): <span>worse</span>{legend}<span>better</span> · uncoloured columns describe style, not quality</div>'
    groups = {}
    days = (st.session_state.get("status") or {}).get("metric_days", 30)
    for k, label, group, _, helptext in COLS:
        groups.setdefault(group, []).append((label.format(d=f"{days:g}"), helptext))
    d = f"{days:g}"
    groups["Filters"] = [(lab.format(d=d), h) for _, lab, _, _, h in SELECTS if h] + \
        [(lab.format(d=d), h) for _, lab, h in CHECKS]
    groups["Player classes"] = [
        ("Multiday", "Its trades' median hold is at least the line in Settings (2 h by default). Ranked only against "
                     "other multiday players, with open positions counted (total PnL)."),
        ("Degen", "Median hold under that line. Ranked only against other degen players, on realized PnL and how "
                  "reliably the trades pay (profit factor). Bots are hidden unless you tick Show bots."),
        ("Trades", "Ranges opened in one transaction (a ladder) are one trade for win rate, size, hold and pace. PnL, "
                   "fees and the PnL curve still add up every position."),
        ("Reference", "Make any wallet a reference of its class in its dossier (◆ on the board). The app starts with "
                      "your two examples.")]
    groups["Modes"] = [
        ("Real PnL", "Charges each position for selling back the token it returns (pool fee + slippage from Settings) "
                     "and re-ranks on those figures."),
        ("Last 24h", "The same board on positions closed in the last 24 hours."),
        ("Token launches", "Positions that seed 2%+ of a token's supply are launches, not trading, and are left out.")]
    body += '<div class="guide">' + "".join(
        f"<h4>{g}</h4>" + "".join(f"<p><b>{lab}</b>{h}</p>" for lab, h in items) for g, items in groups.items()) + \
        "</div>"
    st.markdown(body, unsafe_allow_html=True)


# ----------------------------------------------------------------- early ---
def early_tab():
    """Wallets that joined an ElysiumPad launch pool while it was still new."""
    mins = config.load_env().get("EARLY_MINUTES") or "30"
    st.caption(f"Opened a position in a launch pool within {mins} minutes of the locked position. "
               "The locker's own NFT is not a wallet: its 1% fee pays the creator and ElysiumPad, not other LPs. "
               "Same list as `python3 finder.py early --json`.")
    con = conn()
    rows = [dict(r) for r in con.execute("""
        SELECT owner, pool, open_ts, venue, dep_usd, pnl_usd, close_ts FROM positions
        WHERE early=1 ORDER BY open_ts DESC LIMIT 300""")]
    con.close()
    if not rows:
        st.info("No early LPs yet. They show up after a sync sees a position minted to the ElysiumPad locker.")
        return
    now = time.time()
    ui.wallet_table(pd.DataFrame({
        "Wallet": [short(r["owner"]) for r in rows],
        "Pool": [short(r["pool"]) if r["pool"] else "–" for r in rows],
        "Opened": [dur(now - r["open_ts"]) + " ago" if r["open_ts"] else "" for r in rows],
        "Deposited": [r["dep_usd"] for r in rows],
        "PnL": [None if r["pnl_usd"] is None else round(r["pnl_usd"], 2) + 0.0 for r in rows],
        "Open": ["yes" if r["close_ts"] is None else "" for r in rows],
        "Explorer": [f"{config.EXPLORER}/address/{r['owner']}" for r in rows],
    }), [r["owner"] for r in rows], "early_grid", dossier, column_config={
        "Deposited": st.column_config.NumberColumn(format="$%.0f"),
        "PnL": st.column_config.NumberColumn(format="$%.0f"),
        "Explorer": st.column_config.LinkColumn(display_text="open ↗"),
    })


# ----------------------------------------------------------------- page ---
def strategy_dna_tab():
    import strategy_dna
    with st.container(horizontal=True, vertical_alignment="bottom"):
        days = st.selectbox("Closed in the last", [7, 14, 30, 90], key=ui.K("dna_days", 30), format_func=lambda d: f"{d} days", width=150)
        min_cl = st.number_input("Min closed positions", min_value=2, max_value=50, step=1, key=ui.K("dna_min_cl", 5), width=170)
        excl_trap = st.checkbox("Leave out tail-loss traps", key=ui.K("dna_excl_trap", True),
                                help="Wallets that win often with small gains and then lose far more on a few positions.")
    con = conn()
    pb = strategy_dna.top_wallets_playbook(con, limit=15, days=int(days), min_closed=int(min_cl), exclude_traps=excl_trap)
    coh, wallets = pb["cohort"], pb["wallets"]
    val = lambda v, unit: "–" if v is None else dur(v * 3600) if unit == " h" else f"{v:.0f}{unit}"  # noqa: E731
    st.markdown("#### What the consistent winners have in common")
    if not wallets:
        st.info("No wallet has enough closed, profitable positions in this window yet.")
    else:
        ui.figures([("Wallets studied", coh["wallets_studied"]), ("Traps left out", coh["traps_filtered_out"]),
                    ("Most common style", str(coh["dominant_archetype"]).capitalize()), ("Typical range", val(coh["median_range_pct"], "%")),
                    ("Typical hold", val(coh["median_hold_hours"], " h")), ("Profit from fees", val(coh["median_fee_share_pct"], "%"))])
        ui.wallet_table(pd.DataFrame([{
            "Wallet": short(w["addr"]), "PnL": usd(w["total_pnl_usd"]), "Style": w["range_archetype"].capitalize(),
            "Profit from": w["alpha_source"].capitalize(), "Verdict": w["verdict"].capitalize(), "Closed": w["n_closed"],
            "Win": pct(w["win_rate_pct"]), "Win ÷ loss": "∞" if w["payoff_ratio"] is None else f"{w['payoff_ratio']}×",
            "Per position": usd(w["expectancy_usd"]), "From fees": val(w["fee_share_pct"], "%"), "Range": range_fmt(w["median_range_pct"]),
            "Hold": val(w["median_hold_hours"], " h")} for w in wallets]), [w["addr"] for w in wallets], "dna_grid", dossier,
            column_config={"Win ÷ loss": col("Column", "Win ÷ loss", help="Average win over average loss."),
                           "Per position": col("Column", "Per position", help="Average PnL of one closed position.")})
    st.markdown("#### One wallet in detail")
    c1, c2 = st.columns(2)
    pick = c1.selectbox("From the table above", [w["addr"] for w in wallets], format_func=short, index=None, placeholder="Pick a wallet…",
                        key="dna_pick")
    typed = c2.text_input("…or any address", key=ui.K("dna_addr", ""), placeholder="0x…")
    target = typed.strip() or pick
    if target:
        dna = strategy_dna.wallet_strategy_dna(con, target, days=int(days))
        if not dna.get("n_closed"):
            st.info(f"No closed, priced position of {short(target)} in this window.")
        else:
            st.markdown("\n".join(f"- {b.replace('$', chr(92) + '$')}" for b in ui.dna_points(dna)))
            if dna.get("top_pools"):
                st.markdown("**Its best pools**")
                st.dataframe(dna["top_pools"], hide_index=True, **stretch(st.dataframe))
    con.close()


PAGES = {"Wallets": wallets_page, "Pools": pools_tab, "Strategy DNA": strategy_dna_tab, "Twin finder": twins,
         "Early LPs": early_tab, "Watchlist": watchlist, "Settings": settings}
USES_REAL = ("Wallets", "Twin finder", "Watchlist")


def main():
    ui.css(ACCENT)
    background_worker()
    ui.keep()
    ui.keep("board")
    live_header()
    stt = st.session_state.get("status") or {}
    with st.container(horizontal=True, vertical_alignment="center", key="navrow"):
        page = ui.nav(list(PAGES))
        if page in USES_REAL:
            st.toggle("Real PnL", key=ui.K("real", False), help="Charge every position for selling back the token it returns")
    if st.session_state.get("real") and page in USES_REAL:
        fee = f"{stt['sell_fee'] * 100:.2f}" if stt.get("sell_fee") else "–"
        st.markdown(f'<div class="mode"><b>Real PnL.</b> Every figure pays for selling back the token a position returns (typically '
                    f'{fee}%: pool fee + {stt.get("slippage", 1)}% slippage), and wallets are re-ranked on that.</div>', unsafe_allow_html=True)
    PAGES[page]()


main()
