"""FileEdit through a dashboard of Galaxia's (its test harness's, a process of its own) with the test app Filer
installed, on Filer's own origin: a file's bytes (edit/raw/<path>), served by the dashboard from disk -- sandboxed, in
ranges -- and only to the app's own panel; a file shared by two panels, each with its own stream of it from the backend
(edit/open, over the panel's connection: requests.stream), and changed on disk; the panel's last keys saved in one
request; the listing, a new file; an agent's change as the mode says; and the panel's code, served by the backend."""

import base64
import os
import re
import unittest
import urllib.error
import urllib.parse
import urllib.request

from filer_app import FILER  # (Galaxia's first)
from galaxia.testing import HomeBase, Panel, Platform

import galaxia_fileedit

from pycrdt import Doc, Text

PNG = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + bytes(range(200))


class ServedTest(HomeBase):
    """Through a dashboard with the test app Filer installed, on its own origin: the file's bytes (/api/edit/raw/<path>),
    served by the dashboard from disk -- sandboxed, in ranges -- and only to the app's own panel."""

    def setUp(self):
        super().setUp()
        self.root = os.path.join(os.path.realpath(self.tmp.name), "work")
        os.makedirs(os.path.join(self.root, "figs"))
        self.png = os.path.join(self.root, "figs", "a plot #1.png")          # a space and a '#': quoted in its URL
        with open(self.png, "wb") as fh:
            fh.write(PNG)
        self.svg = os.path.join(self.root, "d.svg")
        with open(self.svg, "w") as fh:
            fh.write('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
        self.d = Platform(apps=[FILER]).within(self)
        self.inst = self.d.open("filer", "g", self.root)
        self.url = self.d.origin("filer")                              # the app's own origin: its port (app_ports.py)
        self.app = self.url[len("http://"):]

    def raw(self, path: str, query: str = "", headers=None):
        url = (f"{self.url}/api/w/g/{self.inst.id}/edit/raw{urllib.parse.quote(path)}?root="
               f"{urllib.parse.quote(self.root)}{query}")
        return urllib.request.urlopen(urllib.request.Request(url, headers={"Host": self.app, **(headers or {})}), timeout=10)

    def test_its_bytes_as_shown_saved_and_in_ranges(self):
        with self.raw(self.png) as resp:
            self.assertEqual(resp.read(), PNG)
            self.assertEqual(resp.headers["content-type"], "image/png")
            self.assertEqual(resp.headers["x-content-type-options"], "nosniff")
            self.assertEqual(resp.headers["content-security-policy"].split(";")[0], "sandbox")   # and the host's framing
            self.assertTrue(resp.headers["content-disposition"].startswith("inline"))
        with self.raw(self.png, "&download=1") as resp:
            self.assertTrue(resp.headers["content-disposition"].startswith("attachment"))
        with self.raw(self.png, headers={"Range": "bytes=0-7"}) as resp:          # a video's, as it plays
            self.assertEqual((resp.status, resp.read()), (206, PNG[:8]))

    def test_an_svg_or_a_page_runs_nothing_from_here(self):
        with self.raw(self.svg) as resp:
            self.assertEqual(resp.headers["content-type"], "image/svg+xml")
            self.assertEqual(resp.headers["content-security-policy"].split(";")[0], "sandbox")
        page = os.path.join(self.root, "p.html")
        with open(page, "w") as fh:
            fh.write("<script>fetch('/api/home')</script>")
        with self.raw(page) as resp:                                             # text, not a page
            self.assertEqual(resp.headers["content-type"], "text/plain; charset=utf-8")

    def test_what_is_refused(self):
        with self.assertRaises(urllib.error.HTTPError) as no:
            self.raw("/etc/hosts")
        self.assertEqual(no.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as no:
            self.raw(self.root)
        self.assertEqual(no.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as no:                    # a name rebound to this host: not
            self.raw(self.png, headers={"Host": "evil.example"})                # the app's origin, nor a dashboard route
        self.assertIn(no.exception.code, (403, 404))
        status, _, _ = self.d.app_ask("filer", self.inst, "POST", "edit/reveal",     # not its panel's own: another origin
                                      {"path": self.png, "root": self.root}, origin="http://elsewhere.example")
        self.assertEqual(status, 403)


class ServerTest(HomeBase):
    """The pages' side, through a dashboard with the test app Filer (tests/filer/) installed: a file opened by a
    panel, its stream from the backend over the panel's own connection (edit/open through requests.stream over
    /_galaxia/ws: each panel an editor of its own), edited and saved by its requests; and its backend's routes, on the
    app's own origin -- the panel's last keys and the save in one request (edit/update), the listing, a new file, its
    agents' tools as its mode says -- refused to any other origin; and the panel's code, served by its backend on the
    app's origin."""

    def setUp(self):
        super().setUp()
        self.root = os.path.join(os.path.realpath(self.tmp.name), "work")
        os.makedirs(self.root)
        self.path = os.path.join(self.root, "a.md")
        with open(self.path, "w") as fh:
            fh.write("# Title\n\nBody.\n")
        self.d = Platform(apps=[FILER]).within(self)
        self.inst = self.d.open("filer", "g", self.root)
        self.origin = self.d.origin("filer")                           # its own port (app_ports.py)
        self.port = int(self.origin.rsplit(":", 1)[1])

    def seat(self) -> Panel:
        s = Panel(self.d, "filer", self.inst)
        self.addCleanup(s.close)
        return s

    def ask(self, method: str, route: str, body=None, own: bool = True):
        """(status, JSON) of its backend's route, as its panel asks it (`own`: from its origin, as only its panel's
        are taken)."""
        status, got, _ = self.d.app_ask("filer", self.inst, method, route, body,
                                        origin=None if own else "http://elsewhere.example")
        return status, got

    def stream(self, s: Panel, client: int, path: str = ""):
        """The file opened by panel `s`: its stream from the backend (edit/open), over the panel's connection."""
        return s.call("requests.stream", {"path": "edit/open", "query": {"path": path or self.path, "root": self.root,
                                                                         "client": client}})["stream"]

    @staticmethod
    def event(s: Panel, sid: int, name: str) -> dict:
        """The stream's next event of `name` (its frames {head: {name, value}, data}): its value, its Yjs update the
        frame's data -- the events before it passed over."""
        while True:
            item = s.item(sid)
            head = item.get("head") or {}
            if head.get("name") == name:
                value = dict(head.get("value") or {})
                if item.get("data") is not None:
                    value["update"] = item["data"]
                return value

    def open(self, s: Panel, client: int):
        sid = self.stream(s, client)
        init = self.event(s, sid, "init")
        doc = Doc()
        doc.apply_update(init["update"])
        return sid, doc, doc.get("text", type=Text)

    def edit(self, s: Panel, doc, before) -> dict:
        """The panel's edit of its copy since `before`, sent to the backend as the panel sends it (edit/update)."""
        status, got, _ = self.d.app_ask("filer", self.inst, "POST", "edit/update", {
            "path": self.path, "root": self.root, "update": base64.b64encode(doc.get_update(before)).decode()},
            headers=s.headers)
        self.assertEqual(status, 200, got)
        return got

    def test_two_pages_share_the_file_and_the_disk_s_changes(self):
        s1, s2 = self.seat(), self.seat()
        e1, d1, t1 = self.open(s1, 1)
        e2, d2, t2 = self.open(s2, 2)
        before = d1.get_state()
        t1.insert(len("# Title\n\n"), "Typed. ")
        state = self.edit(s1, d1, before)
        self.assertEqual((state["dirty"], state["pages"]), (True, 2))
        d2.apply_update(self.event(s2, e2, "update")["update"])
        self.assertEqual(str(t2), "# Title\n\nTyped. Body.\n")
        with open(self.path, "a") as fh:                    # an actor's change on disk, merged in as it lands
            fh.write("\nMore.\n")
        for d, s, e in ((d1, s1, e1), (d2, s2, e2)):
            got = self.event(s, e, "update")
            self.assertTrue(got["disk"])
            d.apply_update(got["update"])
        self.assertEqual(str(t1), str(t2))
        self.assertEqual(str(t1), "# Title\n\nTyped. Body.\n\nMore.\n")
        saved = self.ask("POST", "edit/save", {"path": self.path, "root": self.root})[1]
        self.assertFalse(saved["dirty"])
        with open(self.path) as fh:
            self.assertEqual(fh.read(), "# Title\n\nTyped. Body.\n\nMore.\n")
        self.assertTrue(saved["zone"])                                   # what s1 typed: kept after the save
        self.assertEqual(self.ask("POST", "edit/zone/clear", {"path": self.path, "root": self.root})[1]["zone"], [])

    def test_the_last_keys_saved_with_them_in_one_request(self):
        """A panel going (taken away with its task, the page closed) sends its last keys with `save`: one request to
        its backend, which outlives it, applies them and saves the file."""
        s1 = self.seat()
        _, d1, t1 = self.open(s1, 1)
        before = d1.get_state()
        t1.insert(len("# Title\n\n"), "Last. ")
        status, state = self.ask("POST", "edit/update", {"path": self.path, "root": self.root, "save": True,
                                                         "update": base64.b64encode(d1.get_update(before)).decode()})
        self.assertEqual(status, 200, state)
        self.assertFalse(state["dirty"])
        with open(self.path) as fh:
            self.assertEqual(fh.read(), "# Title\n\nLast. Body.\n")

    def test_the_listing_and_what_is_refused(self):
        status, got = self.ask("GET", f"edit/list?{urllib.parse.urlencode({'dir': self.root, 'root': self.root})}")
        self.assertEqual([e["name"] for e in got["entries"]], ["a.md"])
        status, _ = self.ask("GET", f"edit/list?{urllib.parse.urlencode({'dir': '/etc', 'root': self.root})}")
        self.assertEqual(status, 400)
        status, _ = self.ask("POST", "edit/save", {"path": self.path, "root": self.root}, own=False)
        self.assertEqual(status, 403)                                    # not its panel's own: from another origin
        s = self.seat()
        refused = self.event(s, self.stream(s, 1, "/etc/hosts"), "failed")
        self.assertIn("not under", refused["error"])                     # a file outside its folder: not opened

    def test_a_new_file_and_folder_made_by_the_page(self):
        status, made = self.ask("POST", "edit/create", {"path": os.path.join(self.root, "src", "b.py"), "root": self.root})
        self.assertEqual(made, {"path": os.path.join(self.root, "src", "b.py"), "dir": False})
        self.ask("POST", "edit/create", {"path": os.path.join(self.root, "docs"), "root": self.root, "dir": True})
        got = self.ask("GET", f"edit/list?{urllib.parse.urlencode({'dir': self.root, 'root': self.root})}")[1]
        self.assertEqual([e["name"] for e in got["entries"]], ["docs", "src", "a.md"])
        self.assertEqual(self.ask("POST", "edit/create", {"path": self.path, "root": self.root})[0], 400)   # there already
        status, _ = self.ask("POST", "edit/create", {"path": os.path.join(self.root, "c.py"), "root": self.root},
                             own=False)                                  # not its panel's own: from another origin
        self.assertEqual(status, 403)
        self.assertFalse(os.path.exists(os.path.join(self.root, "c.py")))

    def test_an_agent_s_change_lands_live_in_the_file_a_panel_has_open_as_its_mode_says(self):
        """A file a panel has open (and has told its backend so, edit/opened): an agent's filer_edit goes through the
        shared file, as the mode says -- Live, at once, written to the file; Review, a proposal, the file on disk as it
        was -- and the guard sends its own edit tools to filer_edit; closed, the next is still a proposal in Review (the
        mode covers every file of its folder), and written on disk in Live."""
        s1 = self.seat()
        e1, d1, t1 = self.open(s1, 1)
        opened = lambda body: self.d.app_ask("filer", self.inst, "POST", "edit/opened", body,   # noqa: E731
                                             headers=s1.headers)[0]       # as its panel tells it: the panel named
        self.assertEqual(opened({"path": self.path, "root": self.root}), 200)
        self.assertTrue(self.d.in_task(self.inst, "c1"))      # an agent's call, as the gateway makes it: one of its
        call = lambda tool, args: self.d.tool("filer", self.inst, tool, args, caller="c1")   # noqa: E731  task's
        got = call("edit", {"path": self.path, "old_string": "Body.", "new_string": "Body, live."})
        self.assertFalse(got["isError"], got)
        self.assertIn("open in the user's Filer", got["content"][0]["text"])
        d1.apply_update(self.event(s1, e1, "update")["update"])
        self.assertEqual(str(t1), "# Title\n\nBody, live.\n")
        with open(self.path) as fh:
            self.assertEqual(fh.read(), "# Title\n\nBody, live.\n")
        self.ask("POST", "mode", {"mode": "review"})
        got = call("edit", {"path": self.path, "old_string": "live", "new_string": "proposed"})
        self.assertIn("Proposed", got["content"][0]["text"])
        with open(self.path) as fh:
            self.assertEqual(fh.read(), "# Title\n\nBody, live.\n")      # until the user accepts
        self.assertIn("proposed", call("read", {"path": self.path})["content"][0]["text"])
        self.assertEqual(opened({"path": self.path, "root": self.root, "open": False}), 200)
        got = call("write", {"path": self.path, "content": "on disk\n"})
        self.assertIn("Proposed", got["content"][0]["text"])
        self.assertIn("in the folder of the user's Filer", got["content"][0]["text"])
        self.ask("POST", "mode", {"mode": "live"})
        got = call("write", {"path": self.path, "content": "on disk\n"})
        self.assertIn("written on disk", got["content"][0]["text"])

    def test_review_covers_every_file_of_its_folder_open_or_not(self):
        """Review: an agent's change to a file no page has open is a proposal too -- the file opened for it by the
        shared files, kept while it waits, the file on disk as it was until it is accepted -- read back with it in,
        counted in the listing (`proposed`, a folder's of the files in it) and found by edit/proposals; its own edit
        tools sent to filer_edit; a new file made at once. Hands off refuses every file of the folder; Live writes a
        file open nowhere on disk, and lets its own tools."""
        os.makedirs(os.path.join(self.root, "sub"))
        inner = os.path.join(self.root, "sub", "b.md")
        with open(inner, "w") as fh:
            fh.write("Bee.\n")
        self.assertTrue(self.d.in_task(self.inst, "c1"))      # an agent's call, as the gateway makes it
        text = lambda tool, args: "".join(c.get("text", "") for c in self.d.tool(   # noqa: E731
            "filer", self.inst, tool, args, caller="c1")["content"])
        self.assertEqual(self.ask("POST", "mode", {"mode": "review"})[0], 200)     # no file open anywhere
        said = text("edit", {"path": inner, "old_string": "Bee.", "new_string": "Bee, proposed."})
        self.assertIn("Proposed", said)
        self.assertIn("in the folder of the user's Filer", said)
        with open(inner) as fh:
            self.assertEqual(fh.read(), "Bee.\n")                        # until the user accepts
        read = text("read", {"path": inner})
        self.assertIn("In the folder of the user's Filer (Review)", read)
        self.assertIn("Bee, proposed.", read)                            # its own, in
        self.assertIn("filer_edit", self.d.guard("g", "c1", inner))      # its own Edit: pointed at filer_edit
        self.assertIsNone(self.d.guard("g", "c2", inner))                # an agent not attached: its own tools
        listing = self.ask("GET", f"edit/list?{urllib.parse.urlencode({'dir': self.root, 'root': self.root})}")[1]
        self.assertEqual({e["name"]: e["proposed"] for e in listing["entries"]}, {"sub": 1, "a.md": 0})
        found = lambda: self.ask("GET", f"edit/proposals?{urllib.parse.urlencode({'root': self.root})}")[1]["files"]   # noqa: E731
        self.assertEqual(found(), [{"path": inner, "n": 1}])
        status, state = self.ask("POST", "edit/settle_all", {"path": inner, "root": self.root, "take": "theirs",
                                                             "channel": "c1"})
        self.assertEqual(status, 200, state)
        with open(inner) as fh:
            self.assertEqual(fh.read(), "Bee, proposed.\n")              # accepted: on disk
        told = [e["payload"]["text"] for e in self.d.events("filer", self.inst, ["context_stream"], channel="c1")]
        self.assertIn("The user accepted the change you proposed", told[-1])
        self.assertEqual(found(), [])
        made = os.path.join(self.root, "notes.md")                       # a new file: nothing to propose a change to
        self.assertIn("made at once", text("write", {"path": made, "content": "hi\n"}))
        with open(made) as fh:
            self.assertEqual(fh.read(), "hi\n")
        self.ask("POST", "mode", {"mode": "handsoff"})
        self.assertIn("Ask them first", text("edit", {"path": inner, "old_string": "Bee", "new_string": "Wasp"}))
        self.assertIn("Hands off", self.d.guard("g", "c1", inner))
        self.ask("POST", "mode", {"mode": "live"})                       # live: a file open nowhere, on disk
        self.assertIsNone(self.d.guard("g", "c1", inner))
        self.assertIn("written on disk", text("edit", {"path": inner, "old_string": "Bee", "new_string": "Wasp"}))

    def test_the_panel_s_code_is_served_by_its_backend_on_the_app_s_origin_not_the_dashboard_s(self):
        def got(path):
            with urllib.request.urlopen(urllib.request.Request(f"{self.origin}{path}",
                                                               headers={"Host": self.origin[len("http://"):]}),
                                        timeout=10) as resp:
                return resp.headers.get("content-type", ""), resp.read()
        kind, raw = got("/api/fileedit/vendor/editor.js")                # FileEdit's route: no instance named
        self.assertTrue(kind.startswith("text/javascript"))
        self.assertIn(b"agEditor", raw)
        self.assertIn(b"export async function edStart", got("/api/fileedit/start.js")[1])
        for path, kind in (("web/viewer.html", "text/html"), ("build/pdf.mjs", "text/javascript")):
            self.assertTrue(got(f"/api/fileedit/pdfjs/{path}")[0].startswith(kind), path)   # the PDF viewer, with it
        for outside in ("..%2Fkit.js", "pdfjs/..%2F..%2F..%2Fbackend.py", "nothing.js"):
            with self.assertRaises(urllib.error.HTTPError, msg=outside) as no:
                got(f"/api/fileedit/{outside}")
            self.assertEqual(no.exception.code, 404, outside)
        for gone in (f"{self.d.url}/api/fileedit/start.js", f"{self.origin}/_galaxia/fileedit/start.js"):
            with self.assertRaises(urllib.error.HTTPError, msg=gone) as no:    # not the dashboard's, nor Galaxia's
                urllib.request.urlopen(urllib.request.Request(gone, headers={"Host": gone.split("/")[2]}), timeout=10)
            self.assertIn(no.exception.code, (403, 404), gone)

    def test_each_colour_the_panel_reads_is_one_galaxia_s_kit_gives_it(self):
        """Each of the dashboard's colours (its page's stylesheets declare them) the panel's stylesheets read, with no
        fallback, and do not set themselves, is one the panel kit's kit.css gives it (/_galaxia/kit.css, as this
        Galaxia serves it): one left out would fall back to the panel's light value, and stay light in the dark
        theme; and none it gives is read with a fallback of the panel's own."""
        def text(url):
            with urllib.request.urlopen(urllib.request.Request(url, headers={"Host": url.split("/")[2]}),
                                        timeout=10) as resp:
                return resp.read().decode()
        declared = lambda css: set(re.findall(r"(--[\w-]+)\s*:", css))      # noqa: E731
        page = text(f"{self.d.url}/")
        dashboard = set().union(*(declared(text(f"{self.d.url}{href}"))
                                  for href in re.findall(r'<link[^>]+href="(/[^"]+\.css)"', page)))
        self.assertTrue(dashboard)
        kit = declared(text(f"{self.origin}/_galaxia/kit.css"))
        css = "\n".join(open(os.path.join(galaxia_fileedit.PANEL, f)).read()
                        for f in sorted(os.listdir(galaxia_fileedit.PANEL)) if f.endswith(".css"))
        read = set(re.findall(r"var\((--[\w-]+)\)", css))
        self.assertEqual(sorted((read & dashboard) - declared(css) - kit), [])
        fallen_back = set(re.findall(r"var\((--[\w-]+)\s*,", css)) & kit     # a fallback of its own for one given:
        self.assertEqual(sorted(fallen_back), [])                              # drawn before the host's colours come


if __name__ == "__main__":
    unittest.main()
