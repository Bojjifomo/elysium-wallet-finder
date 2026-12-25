"""The app's pages and the shared look (ui.py). Offline, on a throwaway database.

The same file sits in every wallet finder: copy a change to the other three."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import config  # noqa: E402
import db  # noqa: E402

try:
    from streamlit.testing.v1 import AppTest
    import ui
    if not hasattr(AppTest, "segmented_control"):  # an older Streamlit runs the app, but can't test it
        AppTest = None
except ImportError:
    AppTest = None


@unittest.skipIf(AppTest is None, "streamlit not installed")
class PagesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "w.db"
        env = {f"{p}_{k}": v for p in ("RHWF", "ELYWF", "INKWF", "SOLWF") for k, v in (("DB", str(path)), ("NO_WORKER", "1"))}
        for p in (mock.patch.dict(os.environ, env, SMART_LP_FINDER_DIR=tmp.name), mock.patch.object(config, "DB_PATH", path)):
            p.start()
            self.addCleanup(p.stop)
        db.connect().close()

    def open(self, page=None):
        at = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=60)
        if page:
            at.query_params["page"] = page.lower().replace(" ", "-")
        at.run()
        self.assertFalse(at.exception, (page, at.exception))
        return at

    def test_every_page_opens_on_an_empty_database(self):
        at = self.open()
        pages = at.button_group(key="nav").options
        self.assertEqual((pages[0], pages[-1]), ("Wallets", "Settings"))
        self.assertTrue(any("Setting up" in m.value for m in at.markdown))  # the first-run checklist
        for page in pages[1:]:
            with self.subTest(page):
                self.assertEqual(self.open(page).session_state["nav"], page)


@unittest.skipIf(AppTest is None, "streamlit not installed")
class UiTest(unittest.TestCase):
    def test_reading_tells_good_from_risky(self):
        good, bad = ui.read_wallet({"net": 1200, "float": 0, "closed_trades": 40, "win_pos": 80, "pf": 3, "dd": -2, "daily": 90,
                                    "copy": "✓", "duration": 7200, "momentum": .3}, 30, lambda s: "2h")
        self.assertIn("$1,200", good[0])
        self.assertEqual(bad, [])
        good, bad = ui.read_wallet({"net": 100, "float": -900, "closed_trades": 4, "win_pos": 100, "pf": 99, "dd": -40, "copy": "✗"},
                                   30, lambda s: "")
        self.assertEqual(len(bad), 4)
        self.assertTrue(any("-$900" in x or "$900" in x for x in bad))
        # read for half a day only: no praise for steadiness, and it says so
        good, bad = ui.read_wallet({"net": 173, "closed_trades": 40, "win_pos": 89, "pf": 99, "dd": 0, "daily": 100,
                                    "priced_from": ui.time.time() - 43200}, 30, lambda s: "")
        self.assertEqual(good, ["Made $173 on closed positions in the last 0.5 days, winning 89% of them."])
        self.assertIn("0.5 of 30 days", bad[0])
        self.assertEqual(ui.read_wallet({"net": None}, 30, str)[0], [])

    def test_curves_add_up(self):
        out = ui.curves([("a", 5, 10), ("a", 95, -4), ("a", 50, None), ("z", 1, 1)], ["a", "b"], 0, 100, 10)
        self.assertEqual((out["a"][0], out["a"][8], out["a"][9], out["b"][9]), (10, 10, 6, 0))

    def test_filters_keep_what_the_preset_set(self):
        def app():
            import streamlit as st
            import ui
            ui.setup(selects=[("f_win", "Min win", ["any", 60, 80], str, "")], checks=[("f_p30", "{d}D profit only", "")],
                     builtin={"All wallets": {}, "Good": {"f_win": 60, "f_p30": True}}, load_presets=lambda: [],
                     save_presets=lambda items: None, overview=())
            ui.filter_bar("b", 30)
            ui.preset_row("b")
            ui.chips("b", 30, 1, 2, "wallets")
            st.text(str(st.session_state["b_f_win"]))
        at = AppTest.from_function(app).run()
        at.button_group(key="b_preset").set_value("Good").run()
        self.assertFalse(at.exception, at.exception)
        self.assertEqual((at.text[0].value, at.selectbox[0].value, at.checkbox[0].value), ("60", 60, True))
        at.selectbox[0].set_value(80).run()  # a changed filter is no longer that preset
        self.assertEqual((at.text[0].value, at.button_group(key="b_preset").value), ("80", None))
        at.button(key="off_b_f_win").click().run()
        self.assertEqual((at.text[0].value, at.selectbox[0].value, at.checkbox[0].value), ("any", "any", True))
        at.button(key="off_b_f_p30").click().run()
        self.assertEqual(at.button_group(key="b_preset").value, "All wallets")

    def test_preset_and_search_survive_another_page(self):
        def app():
            import streamlit as st
            import ui
            ui.setup(selects=[("f_win", "Min win", ["any", 60], str, "")], checks=[], builtin={"All wallets": {}, "Good": {"f_win": 60}},
                     load_presets=lambda: [], save_presets=lambda items: None, overview=())
            ui.keep("board")
            if st.toggle("elsewhere", key="away"):
                return
            ui.filter_bar("b", 30)
            ui.preset_row("b")
        at = AppTest.from_function(app).run()
        at.button_group(key="b_preset").set_value("Good").run()
        at.text_input(key="b_quick").set_value("0xab").run()
        at.toggle(key="away").set_value(True).run()
        at.toggle(key="away").set_value(False).run()
        self.assertEqual((at.button_group(key="b_preset").value, at.text_input(key="b_quick").value, at.session_state["b_f_win"]),
                         ("Good", "0xab", 60))

    def test_only_running_finders_are_linked(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ui.tempfile, "gettempdir", return_value=d):
            self.assertEqual(ui.siblings("Ink"), "")
            ui._note("RH").write_text(json.dumps({"port": 8501, "at": ui.time.time()}))
            ui._note("Solana").write_text(json.dumps({"port": 8504, "at": ui.time.time() - 900}))
            ui._note("Elysium").write_text("not json")
            html = ui.siblings("Ink")
        self.assertIn(":8501", html)
        self.assertNotIn("Solana", html)
        self.assertNotIn("Elysium", html)


if __name__ == "__main__":
    unittest.main()
