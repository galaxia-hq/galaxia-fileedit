"""The library's backend, FileEdit (the test app Filer's, tests/filer/), alone against the fake Galaxia: which
files its panels have open (`edit/opened`), what its agents' tools and the guard on their own edit tools do with a file
open or not -- through its own live documents -- its mode and how it takes changes on disk, each told to its panels,
and its mode to its agents; and a file opened live by its panels, over their streams (edit/open), each panel an editor
of its own."""
import base64
import json
import os
import queue
import tempfile
import threading
import unittest
from unittest import mock

from filer_app import FILER, filer  # (Galaxia's first)
from galaxia_app.testing import FakeGalaxia
from galaxia_interface.errors import GalaxiaError
from pycrdt import Doc, Text

from galaxia_fileedit import chooser


def made(test, **kw):
    """FakeGalaxia with Filer, and Filer's FileEdit -- closed after the test."""
    apps = []
    fake = FakeGalaxia(lambda galaxia: apps.append(filer()(galaxia)), folder=FILER, **kw)
    test.addCleanup(fake.close)
    test.addCleanup(apps[0].close)
    return fake, apps[0]


class FileEditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        self.path = os.path.join(self.root, "a.md")
        with open(self.path, "w") as fh:
            fh.write("one\n")
        self.fake, self.app = made(self)
        self.inst = self.fake.open(folder=self.root)
        self.fake.attach(self.inst, "c1")

    def disk(self, path=None) -> str:
        with open(path or self.path) as fh:
            return fh.read()

    def held(self) -> list:
        """The actors' changes held in the file's live document: (its lines, the actor's, why, who, through what)."""
        room = self.app.live.rooms.get(self.path)
        return [(c.base, c.theirs, c.agent["why"], c.agent["channel"], c.agent["via"])
                for c in (room.conflicts.values() if room else ()) if c.agent]

    def post(self, route, body):
        r = self.fake.request(self.inst, "POST", route, body=json.dumps(body).encode())
        return r.status, json.loads(r.body)

    def opened(self, open_=True, panel="p1"):
        """The file open live in panel `panel`, or (`open_` false) no longer: as that panel's request says it."""
        r = self.fake.request(self.inst, "POST", "edit/opened", body={"path": self.path, "root": self.root,
                                                                      "open": open_}, panel=panel)
        return r.status, json.loads(r.body)

    def test_a_file_its_panel_has_open_is_changed_through_its_live_document_and_its_agents_own_tools_sent_there(self):
        self.assertIsNone(self.fake.guard(self.inst, self.path, "c1"))       # none has it open: on disk, theirs
        got = self.fake.text(self.inst, "edit", {"path": self.path, "old_string": "one", "new_string": "1"}, "c1")
        self.assertIn("written on disk", got)
        self.assertEqual(self.app.live.rooms, {})                           # no live document for it
        self.fake.panels[self.inst.id] = 1
        self.assertEqual(self.opened(), (200, {"on_disk": "zone"}))
        self.assertIn("filer_edit", self.fake.guard(self.inst, self.path, "c1"))
        got = self.fake.text(self.inst, "edit", {"path": self.path, "old_string": "1", "new_string": "two"}, "c1")
        self.assertIn("open in the user's Filer", got)
        self.assertIn("written to the file", got)
        state = self.app.live.state(self.path, self.root)                   # landed in its live document, in its hue
        self.assertEqual([m["channel"] for m in state["marks"]], ["c1"])
        self.assertEqual((self.app.live.view(self.path, self.root), self.disk()), ("two\n", "two\n"))
        self.fake.panels[self.inst.id] = 0                                  # its panels gone without saying so
        self.assertIsNone(self.fake.guard(self.inst, self.path, "c1"))
        self.fake.panels[self.inst.id] = 1
        self.assertEqual(self.opened(False), (200, {"on_disk": "zone"}))   # closed there
        self.assertIsNone(self.fake.guard(self.inst, self.path, "c1"))
        self.opened()
        self.fake.panels[self.inst.id] = 2
        self.fake.panel_close(self.inst, "p1")                              # the page gone (its connection's close)
        self.assertIsNone(self.fake.guard(self.inst, self.path, "c1"))     # (another panel open still: not why)

    def test_the_panel_a_file_is_open_in_is_the_one_its_request_names_and_its_going_forgets_it(self):
        panel = self.fake.panel_open(self.inst)                             # its connection: panels.on_open
        r = self.fake.request(self.inst, "POST", "edit/opened", body={"path": self.path, "root": self.root},
                              panel=panel)
        self.assertEqual(r.status, 200)
        self.assertIn("filer_edit", self.fake.guard(self.inst, self.path, "c1"))
        other = self.fake.panel_open(self.inst)
        self.fake.panel_close(self.inst, other)                             # another panel gone: still open here
        self.assertIn("filer_edit", self.fake.guard(self.inst, self.path, "c1"))
        self.fake.panel_close(self.inst, panel)                             # its own: panels.on_close forgets it
        self.fake.panels[self.inst.id] = 1                                  # (another panel open: not why)
        self.assertIsNone(self.fake.guard(self.inst, self.path, "c1"))
        self.assertEqual(self.fake.request(self.inst, "POST", "edit/opened", body={"path": self.path}).status, 400)

    def test_its_mode_set_is_kept_told_to_its_panels_and_to_its_agents_that_used_its_tools(self):
        self.fake.panels[self.inst.id] = 1
        self.opened()
        self.fake.text(self.inst, "read", {"path": self.path}, "c1")         # c1 has used its tools
        self.assertEqual(self.post("mode", {"mode": "review"})[1]["mode"], "review")
        self.assertEqual(self.fake.events("filer.mode"), [{"mode": "review", "by": ""}])
        self.assertIn((self.inst.id, {"mode": "review"}), self.fake.told)
        told = [r for r in self.fake.rows if r["type"] == "context_stream"]
        self.assertEqual([r["properties"]["channel"] for r in told], ["c1"])
        self.assertIn("Review", told[0]["payload"]["text"])
        got = self.fake.text(self.inst, "write", {"path": self.path, "content": "new\n"}, "c1")
        self.assertIn("Proposed", got)
        self.assertEqual(self.held(), [("one\n", "new\n", "approve", "c1", "filer")])
        self.assertEqual(self.disk(), "one\n")                               # until the user accepts
        self.post("mode", {"mode": "handsoff"})
        self.assertIn("Hands off", self.fake.guard(self.inst, self.path, "c1"))
        self.assertTrue(self.fake.tool(self.inst, "write", {"path": self.path, "content": "x"}, "c1")["isError"])
        self.assertEqual(self.post("mode", {"mode": "fast"})[0], 400)

    def test_its_mode_covers_every_file_of_its_folder_open_there_or_not(self):
        outside = os.path.join(os.path.realpath(self.tmp.name), "..", os.path.basename(self.tmp.name) + "-out.md")
        outside = os.path.realpath(outside)                           # a file of no instance's folder
        with open(outside, "w") as fh:
            fh.write("out\n")
        self.addCleanup(os.unlink, outside)
        self.post("mode", {"mode": "review"})                           # no panel: the file open nowhere
        got = self.fake.text(self.inst, "edit", {"path": self.path, "old_string": "one", "new_string": "two"}, "c1")
        self.assertIn("Proposed", got)
        self.assertIn("in the folder of the user's Filer", got)
        self.assertEqual(self.held(), [("one\n", "two\n", "approve", "c1", "filer")])   # opened for it, held there
        self.assertEqual(self.disk(), "one\n")                         # until the user accepts
        read = self.fake.text(self.inst, "read", {"path": self.path}, "c1")
        self.assertIn("In the folder of the user's Filer (Review)", read)
        self.assertIn("two", read)                                      # its own proposal, in
        self.assertIn("filer_edit", self.fake.guard(self.inst, self.path, "c1"))
        made = os.path.join(self.root, "b.md")                          # a new file: made at once
        self.assertIn("made at once", self.fake.text(self.inst, "write", {"path": made, "content": "b\n"}, "c1"))
        self.assertTrue(os.path.isfile(made))
        self.assertIn("written on disk", self.fake.text(self.inst, "edit", {"path": outside, "old_string": "out",
                                                                             "new_string": "o"}, "c1"))
        self.assertIsNone(self.fake.guard(self.inst, outside, "c1"))    # outside its folders: its own tools
        self.post("mode", {"mode": "handsoff"})
        self.assertIn("Hands off", self.fake.guard(self.inst, self.path, "c1"))
        self.assertTrue(self.fake.tool(self.inst, "edit", {"path": self.path, "old_string": "one", "new_string": "1"},
                                       "c1")["isError"])
        self.post("mode", {"mode": "live"})                             # live: a file open nowhere, on disk
        self.assertIsNone(self.fake.guard(self.inst, self.path, "c1"))
        self.assertIn("written on disk", self.fake.text(self.inst, "edit", {"path": self.path, "old_string": "one",
                                                                             "new_string": "1"}, "c1"))
        self.assertEqual(self.disk(), "1\n")
        self.assertEqual(len(self.held()), 1)                           # its proposal still waits, nothing more put

    def test_a_mode_set_while_the_stored_one_is_read_is_kept(self):
        fake, app = made(self)
        here = fake.galaxia.at(fake.open(folder=self.root))
        read, done = here.events.read, []

        def slow(types, *a, **kw):                      # the panel's ask, as the user picks Review meanwhile
            got = read(types, *a, **kw)
            if types == ["filer.mode"] and not done:
                done.append(1)
                app.set_mode(here, "review")
            return got
        with mock.patch.object(here.events, "read", side_effect=slow):
            self.assertEqual(app.mode(here), "review")              # not the "live" read before it was set
        self.assertEqual(app.mode(here), "review")

    def test_how_it_takes_changes_on_disk_is_kept_and_told_to_its_panels(self):
        self.assertEqual(self.fake.request(self.inst, "GET", "on_disk").status, 200)
        self.assertEqual(self.post("on_disk", {"on_disk": "ask"})[1], {"on_disk": "ask", "choices": ["never", "zone", "ask"]})
        self.assertEqual(self.fake.events("filer.on_disk"), [{"on_disk": "ask", "by": ""}])
        self.assertIn((self.inst.id, {"on_disk": "ask"}), self.fake.told)   # each panel holds its files so
        self.fake.panels[self.inst.id] = 1
        self.assertEqual(self.opened(), (200, {"on_disk": "ask"}))           # a file opened after: told it too
        self.assertEqual(self.post("on_disk", {"on_disk": "sometimes"})[0], 400)

    def test_a_relative_path_is_the_agents_folder_s_else_the_instance_s_never_the_app_s_own(self):
        here = os.getcwd()
        os.chdir(FILER)                                               # the process's folder, as the dashboard runs it
        self.addCleanup(os.chdir, here)
        self.fake.text(self.inst, "write", {"path": "b.md", "content": "b\n"}, {"gatherer": "g", "folder": self.root})
        self.fake.text(self.inst, "write", {"path": "c.md", "content": "c\n"}, "c1")        # no folder of its own
        self.assertEqual(sorted(f for f in os.listdir(self.root) if f.endswith(".md")), ["a.md", "b.md", "c.md"])
        self.assertFalse([f for f in os.listdir(FILER) if f.endswith(".md")])  # nothing in the app's own folder

    def test_the_home_folder_and_a_request_naming_no_instance(self):
        r = self.fake.request(self.inst, "GET", "edit/home")
        self.assertEqual(json.loads(r.body), {"home": os.path.expanduser("~"), "choose": chooser.name()})   # its dialog
        r = self.fake.request(self.inst, "GET", "edit/home", {"_here": "0"})            # a page elsewhere: none
        self.assertIsNone(json.loads(r.body)["choose"])
        r = self.fake.request(None, "GET", "mode")
        self.assertEqual(r.status, 404)


class Frames:
    """A panel's stream of a file (edit/open), read as it comes: each event (name, value) -- its value with its Yjs
    update (the frame's data) in it, as the panel reads it."""

    def __init__(self, r):
        self.status, self.got = r.status, queue.Queue()

        def read():
            try:
                for head, data in r.stream:
                    value = dict(head.get("value") or {})
                    if data is not None:
                        value["update"] = data
                    self.got.put((head.get("name"), value))
            except GalaxiaError:                    # (the fake closed as the test ends)
                pass
            finally:
                self.got.put(None)
        threading.Thread(target=read, daemon=True).start()

    def next(self, name=None, timeout=5.0):
        """The next event of `name` (any: None) -> its value; None: the stream ended."""
        while True:
            item = self.got.get(timeout=timeout)
            if item is None:
                return None
            if name is None or item[0] == name:
                return item[1]


class Folder:
    """Galaxia's listing of a folder, as it is once it has no live documents: its room fields nothing."""

    def listing(self, dir, root, since=None):  # noqa: A002 - the definition's name
        return {"dir": dir, "entries": [{"name": n, "dir": os.path.isdir(os.path.join(dir, n)), "pages": 0,
                                         "dirty": False, "conflicts": 0, "proposed": 0, "waiting": []}
                                        for n in sorted(os.listdir(dir))]}

    def writers(self, dirs, since):
        return {}


class LiveTest(unittest.TestCase):
    """A file opened live by the app's panels, over their own streams from its backend (edit/open): each panel a seat of
    its own, its edits, cursor and hold sent by its requests (edit/update, edit/aware, edit/hold) -- two panels edit it
    together -- and a panel gone, out of it; the listing says which files are open, and unsaved."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        self.path = os.path.join(self.root, "a.md")
        with open(self.path, "w") as fh:
            fh.write("# Title\n\nBody.\n")
        self.fake, self.app = made(self, docs=Folder())
        self.inst = self.fake.open(folder=self.root)

    def open(self, panel, client, path=None, hold="zone"):
        r = self.fake.request(self.inst, "GET", "edit/open", {"path": path or self.path, "root": self.root,
                                                              "client": str(client), "hold": hold}, panel=panel)
        return Frames(r)

    def post(self, route, body, panel=None):
        r = self.fake.request(self.inst, "POST", route, body={"path": self.path, "root": self.root, **body},
                              panel=panel)
        return r.status, json.loads(r.body)

    def page(self, frames):
        """The panel's copy of the document, from its stream's init."""
        init = frames.next("init")
        doc = Doc()
        doc.apply_update(init["update"])
        return doc, doc.get("text", type=Text), init

    def test_two_panels_edit_the_file_together_and_a_panel_gone_leaves_it(self):
        p1, p2 = self.fake.panel_open(self.inst), self.fake.panel_open(self.inst)
        s1, s2 = self.open(p1, 1), self.open(p2, 2)
        d1, t1, init = self.page(s1)
        self.assertEqual((init["state"], init["aware"], type(init["sv"])), (None, [], str))
        d2, t2, _ = self.page(s2)
        before = d1.get_state()
        t1.insert(len("# Title\n\n"), "Typed. ")
        status, state = self.post("edit/update", {"update": base64.b64encode(d1.get_update(before)).decode()}, p1)
        self.assertEqual((status, state["dirty"], state["pages"]), (200, True, 2))
        d2.apply_update(s2.next("update")["update"])                          # the other panel's: sent on
        self.assertEqual(str(t2), "# Title\n\nTyped. Body.\n")
        self.assertEqual(self.post("edit/aware", {"update": base64.b64encode(b"\x01\x02").decode()}, p1), (200, {}))
        self.assertEqual(s2.next("aware")["update"], b"\x01\x02")
        status, state = self.post("edit/hold", {"how": "ask"}, p2)
        self.assertEqual((status, state["hold"], state["asking"]), (200, "ask", True))
        listed = self.fake.request(self.inst, "GET", "edit/list", {"dir": self.root, "root": self.root}).json()
        self.assertEqual([(e["name"], e["pages"], e["dirty"]) for e in listed["entries"]], [("a.md", 2, True)])
        status, state = self.post("edit/save", {})
        self.assertEqual((status, state["dirty"]), (200, False))
        with open(self.path) as fh:
            self.assertEqual(fh.read(), "# Title\n\nTyped. Body.\n")
        self.fake.panel_close(self.inst, p1)                                  # p1 gone: out of the file
        self.assertEqual(s2.next("left"), {"client": 1})
        self.assertEqual(s2.next("state")["hold"], "ask")
        self.assertIsNone(s1.next("never"))                                   # its stream ended
        self.assertEqual(self.app.live.state(self.path, self.root)["pages"], 1)

    def test_the_same_panel_s_stream_again_takes_the_place_of_the_one_before(self):
        p1 = self.fake.panel_open(self.inst)
        first = self.open(p1, 1)
        self.page(first)
        again = self.open(p1, 1)
        _, _, init = self.page(again)
        self.assertIsNone(first.next("never"))
        self.assertEqual(self.app.live.state(self.path, self.root)["pages"], 1)

    def test_its_state_and_its_text_as_the_panels_have_it(self):
        ask = lambda route, **q: self.fake.request(self.inst, "GET", route, {"path": self.path, "root": self.root,   # noqa: E731
                                                                             **q})
        self.assertEqual(ask("edit/state").status, 400)                       # open nowhere: no state
        p1 = self.fake.panel_open(self.inst)
        s1 = self.open(p1, 1)
        d1, t1, _ = self.page(s1)
        before = d1.get_state()
        t1.insert(0, "Typed. ")
        self.post("edit/update", {"update": base64.b64encode(d1.get_update(before)).decode()}, p1)
        state = ask("edit/state").json()
        self.assertEqual((state["pages"], state["dirty"], state["hold"]), (1, True, "zone"))
        self.assertEqual(ask("edit/view").json(), {"text": "Typed. # Title\n\nBody.\n"})
        seen = self.app.live.view(self.path, self.root, "c1")                 # an actor's proposal: in its view alone
        self.app.live.put(self.path, self.root, seen, seen.replace("Body.", "Body, proposed."),
                          {"gatherer": "g", "channel": "c1", "via": "filer"}, "propose")
        self.assertIn("Body.", ask("edit/view").json()["text"])
        self.assertIn("Body, proposed.", ask("edit/view", channel="c1").json()["text"])

    def test_what_is_not_opened(self):
        r = self.fake.request(self.inst, "GET", "edit/open", {"path": self.path, "root": self.root, "client": "1"})
        self.assertEqual((r.status, json.loads(r.body)["error"]), (410, "gone"))   # no panel named: opened again later
        with open(os.path.join(self.root, "b.bin"), "wb") as fh:
            fh.write(b"\x00\x01")
        p1 = self.fake.panel_open(self.inst)
        for path, said in ((os.path.join(self.root, "b.bin"), "not a text file"), ("/etc/hosts", "not under")):
            got = self.open(p1, 1, path)
            self.assertIn(said, got.next("failed")["error"])                 # said on its stream, which ends
            self.assertIsNone(got.next())
        self.assertEqual(self.post("edit/hold", {"how": "ask"})[0], 400)       # no panel named, no file open
        self.assertEqual(self.post("edit/update", {"update": ""}, p1)[0], 400)  # not open: "Open it again"


if __name__ == "__main__":
    unittest.main()
