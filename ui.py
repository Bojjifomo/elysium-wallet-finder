"""Look and flow shared by the wallet finders (RH, Elysium, Ink, Solana).

The same file sits in every finder: copy a change to the other three. What
differs per chain (accent colour, columns, filters) comes in through setup().
"""
import html
import inspect
import json
import os
import tempfile
import threading
import time
import zlib
from pathlib import Path

import streamlit as st

BLUE, RED = "57,135,229", "230,103,103"  # better / worse
POS, NEG, WARN = "#6fb1ff", "#ff8a8a", "#fab219"
ANY = "any"
CFG = {}


def setup(**kw):
    """selects, checks, builtin (presets), load_presets(), save_presets(items), overview (column keys)"""
    CFG.update(kw)


# ---------------------------------------------------------------- look ----
def css(accent):
    st.markdown("""<style>
@import url('https://fonts.googleapis.com/css2?family=Chakra+Petch:wght@600;700&family=JetBrains+Mono:wght@400;500;600&display=swap');
:root { --accent:""" + accent + """; --ink:#e8edf5; --ink2:#b9c4d2; --muted:#8f9cb0; --panel:#0f151f; --panel2:#141c29;
        --line:#1e2938; --line2:#2b3a4f; --pos:#6fb1ff; --neg:#ff8a8a; --warn:#fab219; --ok:#2fbf71;
        --mono:"JetBrains Mono", ui-monospace, monospace; }
[data-testid="stHeader"] { background: transparent; }
.block-container { max-width: 1960px; padding: 1.1rem clamp(14px, 3vw, 48px) 3rem; }
h1, h2, h3, h4 { letter-spacing: 0; }
h4 { font-size: 1.02rem !important; padding: .4rem 0 .2rem !important; }

/* top bar */
.top { display:flex; align-items:center; gap:10px 20px; flex-wrap:wrap; padding-bottom:12px; margin-bottom:6px; border-bottom:1px solid var(--line); }
.brand { display:flex; align-items:center; gap:10px; margin-right:auto; }
.brand img { width:34px; height:34px; }
.word { font: 700 18px/1.1 "Chakra Petch", sans-serif; letter-spacing:.06em; color: var(--ink); white-space:nowrap; }
.word b { color: var(--accent); }
.sib { display:flex; gap:2px; }
.sib a, .sib span { padding:5px 10px; font-size:13px; border-radius:4px; color: var(--ink2) !important; text-decoration:none !important; }
.sib a:hover { background: var(--panel2); } .sib span { color: var(--ink) !important; background: var(--panel2); }
.stat { position:relative; font-size:13px; color: var(--ink2); }
.stat summary { list-style:none; cursor:pointer; display:flex; align-items:center; gap:8px; padding:6px 12px; border:1px solid var(--line2);
       border-radius:4px; background: var(--panel); white-space:nowrap; }
.stat summary::-webkit-details-marker { display:none; }
.stat summary::after { content:""; width:6px; height:6px; border:solid var(--muted); border-width:0 1.5px 1.5px 0; transform:rotate(45deg) translateY(-2px); }
.stat summary:hover { border-color: var(--accent); } .stat summary:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
.stat .pop { position:absolute; right:0; top:calc(100% + 6px); z-index:50; width:min(330px, 88vw); padding:6px 14px; background: var(--panel2);
       border:1px solid var(--line2); border-radius:6px; box-shadow:0 14px 34px rgba(0,0,0,.5); }
.stat .pop div { display:flex; justify-content:space-between; gap:14px; padding:6px 0; border-bottom:1px solid var(--line); }
.stat .pop div:last-child { border:0; } .stat .pop b { font: 500 12.5px var(--mono); color: var(--ink); text-align:right; }
.led { width:8px; height:8px; flex:none; border-radius:50%; background:#4a566b; }
.led.ok { background: var(--ok); } .led.warn { background: var(--warn); } .led.bad { background: var(--neg); }
.led.busy { background: var(--pos); animation: blink 1.2s infinite; }
@keyframes blink { 50% { opacity:.3; } }
@media (prefers-reduced-motion: reduce) { .led.busy { animation:none; } }

/* notes */
.notice { padding:10px 14px; border:1px solid rgba(250,178,25,.35); border-radius:6px; background: rgba(250,178,25,.08); color: var(--ink); font-size:14px; }
.mode { padding:8px 14px; border:1px solid var(--line2); border-radius:6px; background: var(--panel); font-size:13.5px; color: var(--ink2); }
.mode b { color: var(--accent); }
.count { font-size:13.5px; color: var(--muted); } .count b { color: var(--ink); font-weight:600; }

/* one scrolling line instead of a pile of rows on a narrow screen */
.st-key-nav [data-testid="stButtonGroup"], [class*="st-key-presets_"] [data-testid="stButtonGroup"] { max-width:100%; }
@media (max-width: 760px) {
  .st-key-nav [data-testid="stButtonGroup"] > div, [class*="st-key-presets_"] [data-testid="stButtonGroup"] > div,
  .st-key-nav [role="radiogroup"], [class*="st-key-presets_"] [role="radiogroup"] { flex-wrap:nowrap !important; overflow-x:auto; scrollbar-width:none; }
  .st-key-nav button, [class*="st-key-presets_"] button { flex:none; }
}
[class*="st-key-chips_"] button { min-height:28px; padding:2px 10px; font-size:12.5px; border-color: var(--line2); color: var(--ink2); }
[class*="st-key-chips_"] button p { font-size:12.5px; }
[class*="st-key-chips_"] button:hover { border-color: var(--accent); }

[data-testid="stBaseButton-primary"], [data-testid="stBaseButton-primaryFormSubmit"] { color:#0a0e14 !important; font-weight:600; }

/* wallet dossier */
.who { display:flex; align-items:center; gap:14px; flex-wrap:wrap; margin-bottom:10px; }
.who .sc { font: 700 40px/1 "Chakra Petch", sans-serif; color: var(--ink); }
.who .t { padding:3px 10px; border-radius:4px; font-size:13px; font-weight:600; color: var(--ink); }
.who .sub { font-size:14px; color: var(--ink2); }
.who a { font-size:13.5px; }
.dk { display:grid; grid-template-columns: repeat(auto-fit, minmax(128px, 1fr)); background: var(--panel); border:1px solid var(--line);
      border-radius:6px; overflow:hidden; margin: 4px 0 8px; }
.dk div { box-shadow: 1px 0 0 var(--line), 0 1px 0 var(--line); padding: 9px 12px; min-width:0; }
.dk small { display:block; font-size:12px; color: var(--muted); }
.dk span { font: 500 16px var(--mono); color: var(--ink); overflow-wrap:anywhere; }
.dk .pos { color: var(--pos); } .dk .neg { color: var(--neg); }
.read { display:grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap:4px 26px; margin: 2px 0 6px; }
.read h5 { margin:0 0 4px; padding:0; font-size:13px; font-weight:600; color: var(--muted); }
.read p { margin:0 0 5px; padding-left:18px; position:relative; font-size:14px; line-height:1.45; color: var(--ink); }
.read p::before { content:""; position:absolute; left:2px; top:.52em; width:7px; height:7px; border-radius:50%; background: var(--pos); }
.read .c p::before { background: var(--warn); }

/* first run */
.steps { max-width:760px; margin: 10px 0 4px; }
.steps div { display:grid; grid-template-columns: 26px 1fr; gap:2px 12px; padding:12px 0; border-bottom:1px solid var(--line); }
.steps i { grid-row: span 2; width:22px; height:22px; border-radius:50%; border:1.5px solid var(--line2); font: 600 12px/20px var(--mono); text-align:center; color: var(--muted); }
.steps .now i { border-color: var(--accent); color: var(--accent); } .steps .done i { background: var(--ok); border-color: var(--ok); color:#04130a; }
.steps b { font-size:15px; color: var(--ink); } .steps span { font-size:13.5px; color: var(--ink2); }
.steps u { display:block; height:5px; margin-top:7px; border-radius:3px; background: var(--line); text-decoration:none; overflow:hidden; }
.steps u::before { content:""; display:block; height:100%; width:var(--w); background: var(--accent); }

/* field guide */
.legend { display:flex; align-items:center; gap:8px; flex-wrap:wrap; font-size:13px; color: var(--ink2); margin: 4px 0 12px; }
.legend .sw { width:24px; height:13px; display:inline-block; box-shadow: inset 0 0 0 1px var(--line2); }
.guide h4 { color: var(--accent); margin: 10px 0 2px; }
.guide p { margin: 0 0 5px; font-size: 13.5px; color: var(--ink2); max-width: 110ch; } .guide p b { color: var(--ink); margin-right: 8px; }
.pills { display:flex; gap:6px; flex-wrap:wrap; margin: 2px 0 10px; }
.pills span { border:1px solid var(--line2); border-radius:4px; background: var(--panel); padding: 3px 10px; font-size:13px; color: var(--muted); }
.pills b { color: var(--ink); font-weight: 600; }
</style>""", unsafe_allow_html=True)


def esc(v):
    return html.escape(str(v), quote=True)


# --------------------------------------------- state that outlives a page ---
def K(key, default=None, group="page"):
    """A widget key whose value survives while the widget isn't on screen (Streamlit
    forgets a widget the moment another page is shown). -> key"""
    st.session_state.setdefault("_keep", {}).setdefault(group, set()).add(key)
    if default is not None or key not in st.session_state:
        st.session_state.setdefault(key, default)
    return key


def keep(group="page"):
    """Call before the group's widgets are drawn."""
    for k in st.session_state.get("_keep", {}).get(group, ()):
        if k in st.session_state:
            st.session_state[k] = st.session_state[k]


def choice(label, options, key, default, fmt=str, group="page", on_change=None):
    """A segmented control that always has one option on (clicking the active one keeps it)."""
    K(key, default, group)
    if st.session_state[key] not in options:
        st.session_state[key] = default
    last = f"_last_{key}"

    def changed():
        if st.session_state.get(key) is None:
            st.session_state[key] = st.session_state.get(last, default)
        elif on_change:
            on_change()
    st.segmented_control(label, options, key=key, format_func=fmt, label_visibility="collapsed", on_change=changed)
    st.session_state[last] = st.session_state[key]
    return st.session_state[key]


# ---------------------------------------------------------------- pages ----
def go(page, **state):
    """Button callback: show another page, with some of its fields filled in."""
    st.session_state["_go"] = (page, state)


def going():
    """True inside a dialog or fragment once go() was called: the whole page has to redraw."""
    return "_go" in st.session_state


def nav(pages):
    """The page switcher. The open page is in the address bar, so a refresh stays on it."""
    slug = {p.lower().replace(" ", "-"): p for p in pages}
    if "_go" in st.session_state:
        page, state = st.session_state.pop("_go")
        st.session_state["nav"] = page
        for k, v in state.items():
            st.session_state[K(k)] = v
    elif "nav" not in st.session_state:
        st.session_state["nav"] = slug.get(st.query_params.get("page"), pages[0])
    page = choice("Page", pages, "nav", pages[0])
    here = page.lower().replace(" ", "-")
    if st.query_params.get("page", pages[0].lower()) != here:
        st.query_params["page"] = here
    return page


# ------------------------------------------- the other finders on this Mac ---
FINDERS = ("RH", "Elysium", "Ink", "Solana")


def _note(name):
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return Path(tempfile.gettempdir()) / f"wallet-finder-{uid}-{name}.json"


def heartbeat(me):
    """While this app runs it notes its port in a temp file, so the other finders can link to it."""
    port = st.get_option("server.port")

    def loop():
        while True:
            try:
                _note(me).write_text(json.dumps({"port": port, "at": time.time()}))
            except OSError:
                pass
            time.sleep(60)
    threading.Thread(target=loop, daemon=True).start()


def siblings(me):
    """Links to the finders that are open right now."""
    live = {}
    for name in FINDERS:
        try:
            got = json.loads(_note(name).read_text())
            if name == me or time.time() - float(got["at"]) < 150:
                live[name] = int(got["port"])
        except (OSError, ValueError, TypeError, KeyError):
            pass
    if not set(live) - {me}:
        return ""
    try:
        host = (st.context.headers.get("Host") or "localhost").rsplit(":", 1)[0]
    except Exception:  # noqa: BLE001 - no browser behind this run (tests)
        host = "localhost"
    return '<nav class="sib" aria-label="Wallet finders">' + "".join(
        f"<span>{k}</span>" if k == me else f'<a href="http://{esc(host)}:{live[k]}" target="_self">{k}</a>'
        for k in FINDERS if k == me or k in live) + "</nav>"


def topbar(logo_b64, name, me, led, line, rows):
    """Brand, links to the other finders, and one status line that opens into the details."""
    st.markdown(f"""<div class="top">
<div class="brand"><img alt="" src="data:image/svg+xml;base64,{logo_b64}"><div class="word"><b>{esc(name)}</b> WALLET FINDER</div></div>
{siblings(me)}
<details class="stat"><summary><i class="led {led}"></i>{esc(line)}</summary>
<div class="pop">{"".join(f"<div>{esc(k)}<b>{esc(v)}</b></div>" for k, v in rows)}</div></details></div>""", unsafe_allow_html=True)


def notice(text):
    st.markdown(f'<div class="notice">{text}</div>', unsafe_allow_html=True)


def steps(items):
    """First-run checklist: [(state, title, text, progress 0-1 or None)], state = done | now | wait."""
    out = []
    for n, (state, title, text, prog) in enumerate(items, 1):
        bar = "" if prog is None else f'<u style="--w:{max(2, min(100, prog * 100)):.0f}%"></u>'
        out.append(f'<div class="{state}"><i>{"✓" if state == "done" else n}</i><b>{esc(title)}</b><span>{esc(text)}{bar}</span></div>')
    st.markdown(f'<div class="steps">{"".join(out)}</div>', unsafe_allow_html=True)


# -------------------------------------------------------------- filters ----
def fk(board, name):
    return f"{board}_{name}"


def defaults():
    return {**{s[0]: ANY for s in CFG["selects"]}, **{c[0]: False for c in CFG["checks"]}}


def _presets():
    return {**CFG["builtin"], **{p["name"]: p["filters"] for p in CFG["load_presets"]()}}


# The filters live in plain session keys. The boxes inside the closed Filters popover are not on
# screen, so the browser never hears about a value set from here and would send its old one back
# with the next click: every set from here gives the boxes new keys (rev), which drops that.
def _rev(board, bump=False):
    k = fk(board, "rev")
    st.session_state[k] = st.session_state.get(k, 0) + bump
    return st.session_state[k]


def _picked(board, name, widget):
    st.session_state[fk(board, name)] = st.session_state[widget]
    _touched(board)


def _apply_preset(board):
    _rev(board, bump=True)
    values = _presets().get(st.session_state.get(fk(board, "preset"))) or {}
    options = {s[0]: s[2] for s in CFG["selects"]}
    for k, v in defaults().items():
        got = values.get(k, v)
        st.session_state[fk(board, k)] = got if k not in options or got in options[k] else v
    if st.session_state.get(fk(board, "preset")) is None:
        st.session_state[fk(board, "preset")] = next(iter(CFG["builtin"]))


def _touched(board):  # the filters no longer are what the preset says
    now = {k: st.session_state.get(fk(board, k), v) for k, v in defaults().items()}
    st.session_state[fk(board, "preset")] = next(
        (name for name, vals in _presets().items() if now == {**defaults(), **vals}), None)


def _reset(board, name=None):
    _rev(board, bump=True)
    for k, v in defaults().items():
        if name in (None, k):
            st.session_state[fk(board, k)] = v
    if name is None:
        st.session_state[fk(board, "quick")] = ""
    _touched(board)


def active(board, days):
    """[(key, 'Min win 60%')] of the filters that are on."""
    out = []
    for key, label, _, fmt, _ in CFG["selects"]:
        v = st.session_state.get(fk(board, key), ANY)
        if v != ANY:
            out.append((key, f"{label.format(d=days)}: {fmt(v)}"))
    return out + [(key, label.format(d=days)) for key, label, _ in CFG["checks"] if st.session_state.get(fk(board, key))]


# which filters sit together in the Filters box
FILTER_GROUPS = [("Results", ("f_roi", "f_sol", "f_win", "f_dd", "f_float", "f_mom", "f_tier")),
                 ("Size and activity", ("f_closed", "f_active", "f_size_min", "f_size_max", "f_worth")),
                 ("How they LP", ("f_follow", "f_style", "f_venue", "f_usdg"))]


def filter_bar(board, days):
    """Search + presets + the Filters box. Call inside the board's fragment."""
    d, k = f"{days:g}", lambda name: fk(board, name)
    for name, v in defaults().items():
        st.session_state.setdefault(k(name), v)
    box = lambda name: f"{k(name)}_{_rev(board)}"  # noqa: E731
    names = list(CFG["builtin"]) + [p["name"] for p in CFG["load_presets"]()]
    K(k("quick"), "", "board")
    K(k("preset"), names[0], "board")
    on = active(board, d)
    st.text_input("Search", key=k("quick"), placeholder="Find an address or label", label_visibility="collapsed", width=240)
    with st.popover(f"Filters · {len(on)}" if on else "Filters", icon=":material/tune:"):
        by = {s[0]: s for s in CFG["selects"]}
        for title, keys in FILTER_GROUPS:
            st.markdown(f"**{title}**")
            cols = st.columns(3)
            for n, key in enumerate(x for x in keys if x in by):
                _, label, options, fmt, helptext = by[key]
                cols[n % 3].selectbox(label.format(d=d), options, index=options.index(st.session_state[k(key)]), key=box(key),
                                      help=helptext or None, on_change=_picked, args=(board, key, box(key)), format_func=lambda v, fmt=fmt: v if v == ANY else fmt(v))
        st.markdown("**Only show**")
        cols = st.columns(3)
        for n, (key, label, helptext) in enumerate(CFG["checks"]):
            cols[n % 3].checkbox(label.format(d=d), value=st.session_state[k(key)], key=box(key), help=helptext,
                                 on_change=_picked, args=(board, key, box(key)))
        st.divider()
        saved = CFG["load_presets"]()
        a, b = st.columns([3, 1], vertical_alignment="bottom")
        name = a.text_input("Save these filters as", placeholder="name of your preset", key=k("preset_name"))

        def save():
            n = (st.session_state.get(k("preset_name")) or "").strip()
            if n and n not in CFG["builtin"]:
                items = [p for p in saved if p["name"] != n]
                CFG["save_presets"](items + [{"name": n, "filters": {f: st.session_state[k(f)] for f in defaults()}}])
                st.session_state[k("preset")] = n
                st.session_state[k("preset_name")] = ""
        b.button("Save", key=k("save_preset"), on_click=save, disabled=not name, width="stretch")
        mine = st.session_state.get(k("preset"))
        if mine in [p["name"] for p in saved]:
            def drop():
                CFG["save_presets"]([p for p in saved if p["name"] != mine])
                _reset(board)
            st.button(f"Delete preset “{mine}”", key=k("del_preset"), on_click=drop)


def preset_row(board):
    names = list(CFG["builtin"]) + [p["name"] for p in CFG["load_presets"]()]
    if st.session_state.get(fk(board, "preset")) not in [None, *names]:
        st.session_state[fk(board, "preset")] = None
    with st.container(key=f"presets_{board}"):
        st.pills("Presets", names, key=fk(board, "preset"), on_change=_apply_preset, args=(board,), label_visibility="collapsed")


def chips(board, days, shown, total, what):
    """'23 of 91 multiday wallets' and one button per active filter (click = take it off)."""
    on = active(board, f"{days:g}")
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key=f"chips_{board}"):
        n = f"<b>{shown:,}</b> of {total:,}" if shown != total else f"<b>{total:,}</b>"
        st.markdown(f'<div class="count">{n} {what}</div>', unsafe_allow_html=True, width="content")
        for key, text in on:
            st.button(f"{text}  ✕", key=f"off_{board}_{key}", on_click=_reset, args=(board, key), help="Take this filter off")
        if len(on) > 1 or (on and st.session_state.get(fk(board, "quick"))):
            st.button("Clear all", key=f"off_{board}_all", on_click=_reset, args=(board,), type="tertiary")


# ---------------------------------------------------------------- table ----
VIEWS = {"Overview": None, "Performance": ("Performance", "Risk"), "History": ("History",), "Style": ("Style",),
         "Copying": ("Copy-trade", "Holdings"), "Every column": ()}


def view_keys(view, cols, keys):
    """Column keys of one table view, in board order. cols = the app's COLS."""
    if view == "Overview":
        return [k for k in CFG["overview"] if k in keys or k == "curve"]
    groups = VIEWS[view]
    if not groups:
        return keys
    base = ("rank", "wallet", "score", "verdict")
    group = {c[0]: c[2] for c in cols}
    return [k for k in base if k in keys] + [k for k in keys if k not in base and (group[k] in groups or k in ("star", "scan"))]


def calm(css_full, df, cols):
    """The overview's colours: tier and score as cells, money only as blue / red figures."""
    out = css_full.copy()
    for k, _, _, mode, _ in cols:
        if k not in out.columns or k in ("score", "verdict", "copy", "exposure"):
            continue
        out[k] = df[k].map(lambda v: "" if v != v or v is None or abs(v) < 0.005 else f"color: {POS if v > 0 else NEG}") \
            if mode == "signed" else ""
    return out


def curves(rows, addrs, t0, t1, n=24):
    """[(addr, ts, pnl)] -> {addr: running total at n even steps}: the table's little PnL line."""
    out = {a: [0.0] * n for a in addrs}
    for a, ts, pnl in rows:
        if a in out and pnl is not None:
            out[a][max(0, min(n - 1, int((ts - t0) / max(1, t1 - t0) * n)))] += pnl
    for line in out.values():
        for i in range(1, n):
            line[i] += line[i - 1]
    return out


_HAS_PLACEHOLDER = "placeholder" in inspect.signature(st.dataframe).parameters
LINKS = ("scan", "lp", "url", "Explorer", "Solscan", "LP Agent", "NFT")


def wallet_table(data, addrs, key, dossier, **kw):
    """st.dataframe where clicking any cell of a row opens that wallet's dossier. addrs = the rows' wallets."""
    addrs = list(addrs)
    # other rows = another table: a kept selection would point at the wrong wallet, and the first click gets lost
    grid = f"{key}_{zlib.crc32(' '.join(addrs).encode()):x}"
    if st.session_state.pop("_closed", False) and grid in st.session_state:
        # let go of the clicked cell, so a click on the same one opens the wallet again
        st.session_state[grid] = {"selection": {"rows": [], "columns": [], "cells": []}}
    ev = st.dataframe(data, hide_index=True, on_select="rerun", selection_mode="single-cell", key=grid, width="stretch",
                      **({"placeholder": "–"} if _HAS_PLACEHOLDER else {}), **kw)
    cells = getattr(getattr(ev, "selection", None), "cells", None) or []
    picked = (grid, *cells[0]) if cells else None
    seen = f"_seen_{key}"
    if not picked:
        st.session_state.pop(seen, None)
    elif st.session_state.get(seen) != picked:
        st.session_state[seen] = picked
        if picked[1] < len(addrs) and picked[2] not in LINKS:  # a click on a link just follows it
            open_dossier(addrs[picked[1]], addrs, dossier)


def closed():
    """The dossier was closed (st.dialog's on_dismiss)."""
    st.session_state["_closed"] = True


def open_dossier(addr, order, dossier):
    st.session_state["_dossier"] = {"addr": addr, "order": list(order)[:1500]}
    dossier(addr)


# ------------------------------------------------------------- dossier ----
def dossier_addr(addr):
    """The wallet the open dossier shows: the one clicked, or where Previous / Next went."""
    if going():
        st.rerun()
    return (st.session_state.get("_dossier") or {}).get("addr") or addr


def _step(by):
    s = st.session_state["_dossier"]
    i = s["order"].index(s["addr"]) + by
    if 0 <= i < len(s["order"]):
        s["addr"] = s["order"][i]


def dossier_head(addr, m, tier_bg, sub, links, starred, on_star):
    """Who it is: score, tier, address to copy, links; then what you can do next."""
    s = st.session_state.get("_dossier") or {"order": [addr], "addr": addr}
    i, n = (s["order"].index(addr), len(s["order"])) if addr in s["order"] else (0, 1)
    if m:
        st.markdown(f'<div class="who"><span class="sc">{m["score"]:.0f}</span><span class="t" style="background:{tier_bg}">'
                    f'{esc(m["verdict"])}</span><span class="sub">{esc(sub)}</span></div>', unsafe_allow_html=True)
    else:
        st.markdown(f'<div class="who"><span class="sub">{esc(sub)}</span></div>', unsafe_allow_html=True)
    st.code(addr, language=None)
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        st.button("Watching" if starred else "Watch", key=f"star_{addr}", on_click=on_star, type="primary" if starred else "secondary",
                  icon=":material/star:" if starred else ":material/star_border:", help="On your watchlist" if starred else "Add to your watchlist")
        st.button("Find similar", key=f"sim_{addr}", icon=":material/search:",
                  on_click=go, args=("Twin finder",), kwargs={"twin_addr": addr}, help="Wallets that LP the same way")
        st.button("Strategy DNA", key=f"dna_{addr}", icon=":material/query_stats:", on_click=go, args=("Strategy DNA",),
                  kwargs={"dna_addr": addr}, help="Where its profit comes from, and how it sizes and holds")
        for label, url in links:
            st.link_button(label, url, icon=":material/open_in_new:")
        if n > 1:
            st.button("Previous", key="dos_prev", on_click=_step, args=(-1,), disabled=i == 0, icon=":material/chevron_left:")
            st.button("Next", key="dos_next", on_click=_step, args=(1,), disabled=i == n - 1, icon=":material/chevron_right:",
                      help=f"Wallet {i + 1} of {n} in the table")


def figures(cells):
    """[(label, text)] as a grid; money is blue above zero, red below."""
    def tone(k, v):
        return ("neg" if str(v).startswith("-") else "pos" if str(v)[:1] in "$+" and str(v) != "$0" else "") \
            if k.startswith(("PnL", "Open PnL", "Total", "Avg / month")) else ""
    st.markdown('<div class="dk">' + "".join(f'<div><small>{esc(k)}</small><span class="{tone(k, v)}">{esc(v)}</span></div>'
                                             for k, v in cells) + "</div>", unsafe_allow_html=True)


KEY_FIGURES = ("PnL {d}", "PnL 7D", "Open PnL", "Win", "Profit factor", "Max DD", "Hold", "Avg size")
FIGURE_GROUPS = [("Profit", ("PnL", "ROI", "Capital ROI", "7D/", "Open PnL", "Total", "Avg / month", "Fees", "Gauge")),
                 ("Consistency and risk", ("Win", "Trade win", "Profit factor", "Green days", "Max DD", "Recovery", "Flat")),
                 ("How it trades", ("Avg size", "Hold", "Range", "Trades", "Closed ALL", "DEX", "Stable", "USD", "Entry", "Early")),
                 ("Now", ("Net worth", "Open", "Deployed"))]


def key_figures(cells, days):
    by = dict(cells)
    figures([(k.format(d=days), by[k.format(d=days)]) for k in KEY_FIGURES if k.format(d=days) in by])


def all_figures(cells):
    left = [c for c in cells if c[0] != "Score"]
    for title, starts in FIGURE_GROUPS:
        got = [c for c in left if c[0].startswith(starts)]
        left = [c for c in left if c not in got]
        if got:
            st.markdown(f"#### {title}")
            figures(got)
    if left:
        st.markdown("#### More")
        figures(left)


def _money(v):
    a = abs(v)
    return ("-" if v < 0 else "") + (f"${a / 1e6:.1f}M" if a >= 1e6 else f"${a / 1e3:.1f}K" if a >= 1e4 else f"${a:,.0f}")


def read_wallet(m, days, dur):
    """The figures in words: (what speaks for it, what to watch out for), at most four each."""
    good, bad = [], []
    net, op = m.get("net") or 0, m.get("float") or 0
    n = m.get("closed_trades", m.get("closed")) or 0
    win, pf, dd = m.get("win_pos"), m.get("pf"), m.get("dd")
    seen = (time.time() - m["priced_from"]) / 86400 if m.get("priced_from") else days  # days of it read so far
    partial = seen < days / 2
    span = f"the last {seen:.1f} days" if seen < days - 0.5 else f"{days:g} days"
    if m.get("window_loss") is not None:
        bad.append(f"Over the whole {days:g} days its pools add up to a loss.")
    if partial:
        bad.append(f"Only its last {seen:.1f} of {days:g} days are read so far; older losses may be missing here.")
    if net > 0:
        good.append(f"Made {_money(net)} on closed positions in {span}"
                    + (f", winning {win:.0f}% of them." if win is not None else "."))
    else:
        bad.append(f"Lost {_money(-net)} on closed positions in {span}." if net < 0 else "No realized profit in this window.")
    if pf is not None and n >= 5 and pf >= 2 and not partial:
        good.append("Lost next to nothing on its closed trades." if pf >= 99 else f"Winning trades made {pf:.1f}× what losing ones lost.")
    elif pf is not None and 0 < pf < 1.2 and net > 0:
        bad.append(f"Thin edge: wins are only {pf:.2f}× the losses.")
    if dd is not None and dd > -5 and n >= 10 and not partial:
        good.append(f"Steady: its deepest drop was {abs(dd):.1f}% of the capital used.")
    elif dd is not None and dd <= -25:
        bad.append(f"Swings hard: its deepest drop was {abs(dd):.0f}% of the capital used.")
    if m.get("daily") is not None and m["daily"] >= 80 and n >= 10 and not partial:
        good.append(f"{m['daily']:.0f}% of its days with closes ended in profit.")
    if m.get("copy") == "✓":
        good.append(f"Slow enough to follow by hand (typical hold {dur(m.get('duration'))}).")
    elif m.get("copy") == "✗":
        bad.append("Too fast to follow by hand: it trades like a bot.")
    if n < 10:
        bad.append(f"Only {n} closed trade{'s' * (n != 1)}, so the score can still move a lot.")
    if op < 0 and -op > max(50, 0.3 * max(net, 0)):
        bad.append(f"Open positions are down {_money(-op)}, not counted as a loss yet.")
    if m.get("momentum") is not None and net > 0 and seen > 7:
        if m["momentum"] >= 0.9 and (m.get("span_days") or 0) > 9:
            bad.append("Nearly all of its profit came in the last 7 days.")
        elif m["momentum"] < 0.05:
            bad.append("Has made almost nothing in the last 7 days.")
    if (m.get("exposure") or 0) >= 0.5:
        bad.append(f"Crowded: {m.get('copiers') or 0} other wallet(s) copy its ranges.")
    return good[:4], bad[:4]


def show_reading(good, bad):
    part = lambda cls, title, xs: f'<div class="{cls}"><h5>{title}</h5>' + "".join(f"<p>{esc(x)}</p>" for x in xs) + "</div>" if xs else ""  # noqa: E731
    st.markdown(f'<div class="read">{part("g", "Speaks for it", good)}{part("c", "Watch out for", bad)}</div>', unsafe_allow_html=True)


def dna_points(d):
    """Strategy DNA of one wallet in plain sentences."""
    val = lambda v, unit="": "–" if v is None else f"{v:,.0f}{unit}" if abs(v) >= 10 else f"{v:.1f}{unit}"  # noqa: E731
    out = [f"**Style:** {d['range_archetype'].lower()}, typical range {val(d.get('median_range_pct'), '%')}.",
           f"**Where the profit comes from:** {d['alpha_source'].lower()}. PnL {_money(d['total_pnl_usd'])}, of which fees "
           f"{_money(d['total_fee_usd'])} and price moves {_money(d['price_il_pnl_usd'])}.",
           f"**Pace and size:** holds {val(d.get('median_hold_hours'), ' h')} (middle half {val(d.get('p25_hold_hours'))} to "
           f"{val(d.get('p75_hold_hours'), ' h')}), about {_money(d.get('median_size_usd') or 0)} per position."]
    payoff = "no losses yet" if d.get("payoff_ratio") is None else f"average win {d['payoff_ratio']}× the average loss"
    if d.get("investor_a_trap"):
        out.append(f"**Don't copy it as is:** it wins often ({d['win_rate_pct']}%), but {payoff}; the worst one lost "
                   f"{val(d.get('worst_loss_pct'), '%')}.")
    else:
        out.append(f"**Edge:** {d['verdict'].lower()}, {_money(d['expectancy_usd'])} per position on average (wins "
                   f"{d['win_rate_pct']}%, {payoff}).")
    return out


# ------------------------------------------------------------- settings ---
SETTING_TABS = {"Ranking": ("METRIC_DAYS", "MIN_CLOSED", "ACTIVE_DAYS", "MULTIDAY_HOURS", "SELL_SLIPPAGE_PCT", "EARLY_MINUTES"),
                "Sync and quota": ("BACKFILL_DAYS", "SYNC_MINUTES", "RPC_CALLS_PER_DAY", "SCORE_POSITIONS_PER_RUN", "RPC_WORKERS",
                                   "CALL_SPLIT", "DISCOVER_POOLS", "POOLS_PER_CYCLE", "DEEP_POOLS")}


def setting_slots(tabs):
    """key -> the column its field goes in; tabs = {'Ranking': tab, 'Sync and quota': tab, 'Web showcase': tab}"""
    cols, used = {name: t.columns(3) for name, t in tabs.items()}, {}

    def slot(key):
        name = next((t for t, keys in SETTING_TABS.items() if key in keys), "Web showcase")
        used[name] = used.get(name, -1) + 1
        return cols[name][used[name] % 3]
    return slot
