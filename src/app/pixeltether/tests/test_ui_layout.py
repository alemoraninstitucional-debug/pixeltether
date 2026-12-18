import importlib.util
import os
import tempfile
import unittest

from test_ui_common import APP, UITestCase

from ui import font, view
from ui.layout import Layout, wrap
from ui.render import RecordCanvas
from ui.runner import layout_for
from ui.screens import MainMenu, TransportScreen

_spec = importlib.util.spec_from_file_location("render_previews", os.path.join(APP, "tools", "render_previews.py"))
previews = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(previews)

RESOLUTIONS = previews.RESOLUTIONS
assert RESOLUTIONS == [(320, 240), (480, 320), (640, 480), (720, 480), (720, 720), (1280, 720), (1920, 1080)]


def overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def check_canvas(tc, c, L, label):
    boxes = c.text_boxes()
    tc.assertTrue(boxes, label)
    for x0, y0, x1, y1, s in boxes:
        tc.assertGreaterEqual(x0, 0, "%s: %r" % (label, s))
        tc.assertLessEqual(x1, c.w, "%s: %r overflows width" % (label, s))
        tc.assertGreaterEqual(y0, 0, label)
        tc.assertLessEqual(y1, c.h, "%s: %r overflows height" % (label, s))
        for ch in s:
            tc.assertTrue(font.supported(ch), "%s: unsupported %r" % (label, ch))
        # body text stays inside the panel (left of the scrollbar zone)
        if L.header_h <= y0 and y1 <= L.footer_y:
            tc.assertGreaterEqual(x0, L.content_x, "%s: %r" % (label, s))
            tc.assertLessEqual(x1, L.content_x + L.content_w - L.pad, "%s: %r" % (label, s))
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            tc.assertFalse(overlap(boxes[i], boxes[j]),
                           "%s: text overlap %r / %r" % (label, boxes[i][4], boxes[j][4]))
    # header and footer text stay inside their bands
    for x0, y0, x1, y1, s in boxes:
        if y0 < L.header_h:
            tc.assertLessEqual(y1, L.header_h, "%s: header text %r" % (label, s))
        if y1 > L.footer_y:
            tc.assertGreaterEqual(y0, L.footer_y, "%s: footer text %r" % (label, s))


class WrapTests(unittest.TestCase):
    def test_wrap_respects_columns(self):
        for cols in (1, 5, 17, 38):
            for text in ("", "a", "hello world foo bar baz", "x" * 100, "a " * 40, "uno\ndos tres"):
                for ln in wrap(text, cols):
                    self.assertLessEqual(len(ln), cols, (cols, text))

    def test_wrap_keeps_words(self):
        self.assertEqual(wrap("hello world", 11), ["hello world"])
        self.assertEqual(wrap("hello world", 10), ["hello", "world"])
        self.assertEqual(wrap("abcdefghij", 4), ["abcd", "efgh", "ij"])


class LayoutTests(UITestCase):
    def test_scale_per_resolution(self):
        i18n = self.make_app().i18n
        got = {(w, h): layout_for(i18n, w, h).s for w, h in RESOLUTIONS}
        self.assertEqual(got, {(320, 240): 1, (480, 320): 1, (640, 480): 2, (720, 480): 2,
                               (720, 720): 2, (1280, 720): 3, (1920, 1080): 5})

    def test_priority_target_720x480_uses_scale_2(self):
        L = layout_for(self.make_app().i18n, 720, 480)
        self.assertEqual((L.s, L.ch), (2, 32))
        self.assertGreaterEqual(L.body_lines, 9)

    def test_geometry_is_inside_screen(self):
        i18n = self.make_app().i18n
        for w, h in RESOLUTIONS + [(800, 600), (854, 480), (1024, 600), (2560, 1440), (240, 320), (640, 360)]:
            L = layout_for(i18n, w, h)
            self.assertGreaterEqual(L.body_h, L.lh, (w, h))
            self.assertLessEqual(L.body_y + L.body_h, L.footer_y)
            self.assertGreaterEqual(L.content_x, 0)
            self.assertLessEqual(L.content_x + L.content_w, w)

    def test_grid_every_label_drawn_whole_with_icons_every_size_and_language(self):
        """6 tiles at every resolution: each label whole (no clipped word), icons fit, no overlaps."""
        for lang in ("en", "es"):
            app = self.make_app(lang=lang)
            labels = [r.text for r in app.screen.rows(app)]
            self.assertEqual(len(labels), 6)
            for w, h in RESOLUTIONS:
                L = layout_for(app.i18n, w, h)
                for sel in [r.id for r in app.screen.rows(app)]:
                    for connected in (False, True):
                        app.screen.sel_id = sel
                        app.status = {"state": "connected", "peer_name": "Console-Blue-With-Long-Name"} if connected else {"state": "idle"}
                        c = RecordCanvas(w, h)
                        view.draw(app, c, L)
                        check_canvas(self, c, L, "grid %s %dx%d %s" % (lang, w, h, sel))
                        drawn = [t[3] for t in c.texts()]
                        tw, th, gap, inner, nlines, nr = view.grid_geometry(L, app.screen.rows(app), 3, connected)
                        self.assertGreaterEqual(th, nlines * L.lh + 2 * L.pad, (lang, w, h))
                        shown = [view.tile_label(r, inner) for r in app.screen.rows(app)]
                        for lab in shown:
                            for part in wrap(lab, inner):
                                self.assertIn(part, drawn, "%s %dx%d: %r clipped" % (lang, w, h, lab))
                        for lab in shown:
                            for word in lab.split():
                                self.assertLessEqual(len(word), inner, "%s %dx%d: word %r hard-broken" % (lang, w, h, word))
                        self.assertEqual(any(d.startswith(app.tr("grid.connected", name="")[:9]) for d in drawn), connected)

    def test_grid_icons_drawn_big_enough(self):
        """Every resolution leaves room for a real icon (>= 2 px per icon pixel) above the labels."""
        app = self.make_app()
        for w, h in RESOLUTIONS:
            L = layout_for(app.i18n, w, h)
            tw, th, gap, inner, nlines, nr = view.grid_geometry(L, app.screen.rows(app), 3, True)
            ah = th - nlines * L.lh - 2 * L.pad
            self.assertGreaterEqual(min(ah // 8, (tw - 2 * L.pad) // 8), 2, (w, h))

    def test_selected_tile_animates_and_others_stand_still(self):
        app = self.make_app()
        L = layout_for(app.i18n, 640, 480)

        def shot(t):
            self.clock.t = t
            c = RecordCanvas(640, 480)
            view.draw(app, c, L)
            return c.ops
        app.screen.sel_id = "wifi"
        ops = [shot(1000.0 + k * 0.2) for k in range(4)]
        self.assertTrue(any(ops[0] != o for o in ops[1:]))             # the selected tile moves
        # a tile that is not selected is drawn identically in every frame
        icon_rects = lambda o: [r for r in o if r[0] == "rect" and r[1] > 400 and r[2] > 200]  # noqa: E731
        self.assertEqual(icon_rects(ops[0]), icon_rects(ops[1]))

    def test_header_and_footer_texts(self):
        app = self.make_app()
        for w, h in RESOLUTIONS:
            L = layout_for(app.i18n, w, h)
            c = RecordCanvas(w, h)
            view.draw(app, c, L)
            drawn = [t[3] for t in c.texts()]
            self.assertIn("Plug & Play & Transfer", drawn, "%dx%d" % (w, h))
            footer = [t for t in c.texts() if t[2] >= L.footer_y]
            self.assertEqual(len(footer), 1)
            self.assertTrue(footer[0][3].startswith("A Select"))

    def test_hint_text_degrades_without_overflow(self):
        app = self.make_app(lang="es")
        hints = [("A", "hint.select"), ("B", "hint.back"), ("D-pad", "hint.move")]
        for cols in range(1, 60):
            self.assertLessEqual(len(view.hint_text(app, hints, cols)), cols)

    def test_all_scenes_all_resolutions_both_languages(self):
        count = 0
        with tempfile.TemporaryDirectory() as tmp:
            for lang in ("en", "es"):
                for name, setup, scenario, status in previews.scenes():
                    app = previews.build_app(lang, setup, scenario, status, tmp)
                    for w, h in RESOLUTIONS:
                        app.screen.scroll = 0
                        L = layout_for(app.i18n, w, h)
                        c = RecordCanvas(w, h)
                        view.draw(app, c, L)
                        if name.startswith("splash"):
                            # the start-up splash is full-screen art (its first frame has no text yet): it only has
                            # to stay on screen
                            for op in c.ops:
                                if op[0] == "text":
                                    self.assertTrue(0 <= op[1] < w and 0 <= op[2] < h, "%s/%s %dx%d" % (lang, name, w, h))
                        else:
                            check_canvas(self, c, L, "%s/%s %dx%d" % (lang, name, w, h))
                        count += 1
        self.assertEqual(count, 2 * len(previews.scenes()) * 7)

    def test_long_dynamic_strings_are_wrapped_not_clipped(self):
        long_name = "Console-" + "Z" * 70
        self.set_status(state="connected", transport="lan", role="guest", peer_name=long_name,
                        local_ip="192.168.77.2", peer_ip="192.168.77.1", since=self.wall - 5,
                        message="msg.some_unknown_backend_key")
        for lang in ("en", "es"):
            app = self.make_app(lang=lang)
            app.push(previews_screen("status"))
            scenes = []
            peers = TransportScreen("wifi-direct")
            app.push(peers)
            self.pump(app)
            peers.mode = "peers"
            peers.peers = [{"addr": "aa:bb:cc:dd:ee:ff", "name": long_name}] * 12
            scenes.append(peers)
            app.stack.pop()
            scenes.append(app.stack[-1])           # status screen with long peer name
            for scr in scenes:
                app.stack.append(scr)
                for w, h in RESOLUTIONS:
                    scr.scroll = 0
                    L = layout_for(app.i18n, w, h)
                    c = RecordCanvas(w, h)
                    view.draw(app, c, L)
                    check_canvas(self, c, L, "long %s %dx%d" % (lang, w, h))
                app.stack.pop()
            app.info(("Mensaje muy largo " if lang == "es" else "Very long message ") * 30)
            for w, h in RESOLUTIONS:
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                view.draw(app, c, L)
                check_canvas(self, c, L, "long dialog %s %dx%d" % (lang, w, h))

    def test_selection_stays_visible_when_list_scrolls(self):
        app = self.make_app()
        scr = TransportScreen("wifi-direct")
        app.push(scr)
        self.pump(app)
        scr.mode = "peers"
        scr.peers = [{"addr": "aa:bb:cc:00:00:%02x" % i, "name": "core_%02d" % i} for i in range(40)]
        L = layout_for(app.i18n, 320, 240)
        for _ in range(40):
            self.press(app, "down")
            c = RecordCanvas(320, 240)
            view.draw(app, c, L)
            if scr.sel_id.startswith("peer:"):
                idx = int(scr.sel_id.split(":")[1])
                self.assertIn("core_%02d" % idx, [t[3] for t in c.texts()])   # short name only, no address
        check_canvas(self, c, L, "scrolled")

    def test_every_scene_every_selection_stop_fits_every_size(self):
        """Walk the D-pad through each preview scene (all new screens) in both languages."""
        with tempfile.TemporaryDirectory() as tmp:
            for lang in ("en", "es"):
                for name, setup, scenario, status in previews.scenes():
                    if name.startswith("splash"):            # no rows to walk on the splash
                        continue
                    app = previews.build_app(lang, setup, scenario, status, tmp)
                    app.dialog = None
                    n = len([r for r in app.screen.rows(app) if r.selectable])
                    for w, h in RESOLUTIONS:
                        L = layout_for(app.i18n, w, h)
                        scr = app.screen
                        scr.sel_id, scr.scroll, scr.follow = None, 0, True
                        for _ in range(max(1, min(n, 20)) + 1):
                            c = RecordCanvas(w, h)
                            view.draw(app, c, L)
                            check_canvas(self, c, L, "%s/%s %dx%d" % (lang, name, w, h))
                            app.handle("down")

    def test_dialogs_fit_every_size_and_language(self):
        from ui.screens import CoresActionScreen
        for lang in ("en", "es"):
            app = self.make_app(lang=lang)
            app.push(CoresActionScreen("install"))
            for text, yes_no in ((app.tr("cores.authorize", path="/mnt/sdcard/MUOS/core/pixeltether_libretro_cores"), True),
                                 (app.tr("profile.turbo_confirm"), False)):
                app.ask(text, lambda: None, yes_no=yes_no)
                for w, h in RESOLUTIONS:
                    L = layout_for(app.i18n, w, h)
                    c = RecordCanvas(w, h)
                    view.draw(app, c, L)
                    check_canvas(self, c, L, "dialog %s %dx%d" % (lang, w, h))
                    footer = [t[3] for t in c.texts() if t[2] >= L.footer_y]
                    word = {"en": ("Yes", "Confirm"), "es": ("Sí", "Confirmar")}[lang][0 if yes_no else 1]
                    self.assertTrue(footer[0].startswith("A " + word), footer[0])


def previews_screen(kind):
    from ui import screens
    return {"status": screens.StatusScreen, "perms": screens.PermsScreen}[kind]()


class UsbWarning(UITestCase):
    def test_usb_cable_warning_fits_everywhere_and_never_repeats_itself(self):
        for lang in ("en", "es"):
            for unsupported in (False, True):
                self.scenario({})
                if unsupported:
                    self.scenario({"caps": {"reply": {"root": True, "sudo": False, "usb_gadget": False,
                                                      "usb_host_net": False, "notes": []}}})
                app = self.make_app(lang=lang)
                app.push(TransportScreen("usb"))
                self.assertTrue(app.worker.wait_idle(10.0))
                app.tick()
                texts = [r.text for r in app.screen.rows(app) if r.kind == "text"]
                warn = app.tr("tr.usb_cable_short" if unsupported else "tr.usb_cable")
                self.assertIn(warn, texts)
                self.assertEqual(sum("Wi-Fi Direct" in t for t in texts), 1)
                for w, h in RESOLUTIONS:
                    L = layout_for(app.i18n, w, h)
                    c = RecordCanvas(w, h)
                    app.screen.scroll, app.screen.follow = 0, False   # scrolled to the top (the D-pad scrolls)
                    view.draw(app, c, L)
                    check_canvas(self, c, L, "usb %s %s %dx%d" % (lang, unsupported, w, h))


if __name__ == "__main__":
    unittest.main()
