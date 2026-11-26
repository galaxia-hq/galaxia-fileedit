"""The panel's side of FileEdit -- its backend (the test app Filer's), run in this process against the fake Galaxia,
on a folder's files as the shared files give them (Folder, below; Galaxia's own tests cover theirs): the listing says
which dialog there is, the dialog answers, a page elsewhere gets none; Go to file's list; a file's kind says where it
can be shown, and it is shown there; and the panel's code, served by the backend for any page of the app's origin."""

import json
import mimetypes
import os
import tempfile
import unittest
from unittest import mock

from filer_app import FILER, filer  # (Galaxia's first)
from galaxia_app.testing import FakeGalaxia
from galaxia_interface.errors import Invalid

import galaxia_fileedit
from galaxia_fileedit import chooser, resolve

PNG = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + bytes(range(200))


class Folder:
    """The shared files, as the fake Galaxia is given them (docs.*): a folder's listing, a file's kind, Go to file's
    list -- what is not under the root, or not a folder, refused (Invalid), as Galaxia's are."""

    def listing(self, dir, root, since=None):  # noqa: A002 - the definition's name
        real = resolve(dir, root)
        if not os.path.isdir(real):
            raise Invalid(f"{dir} is not a directory")
        return {"dir": dir, "entries": [{"name": n} for n in sorted(os.listdir(real))]}

    def about(self, path, root):
        real = resolve(path, root)
        kind = mimetypes.guess_type(real)[0] or "application/octet-stream"
        return {"path": path, "real": real, "name": os.path.basename(real), "type": kind, "size": os.path.getsize(real),
                "kind": kind.split("/")[0] if kind.startswith(("image/", "audio/", "video/")) else "file"}

    def files(self, dir, root):  # noqa: A002
        real = resolve(dir, root)
        found = [os.path.relpath(os.path.join(d, f), real) for d, _, names in os.walk(real) for f in names]
        return {"files": sorted(found), "git": False, "more": False}


class RoutesTest(unittest.TestCase):
    """The listing says which dialog there is, the dialog answers; a page elsewhere gets none."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(os.path.realpath(self.tmp.name), "work")
        os.makedirs(os.path.join(self.root, "src"))
        with open(os.path.join(self.root, "src", "a.py"), "w") as fh:
            fh.write("x")
        self.fake = FakeGalaxia(filer(), folder=FILER, docs=Folder())
        self.addCleanup(self.fake.close)
        self.inst = self.fake.open(folder=self.root)

    def ask(self, method, route, body=None, here=True, **q):
        """(status, JSON) of its panel's request, from a page on this machine (`here`) or elsewhere."""
        r = self.fake.request(self.inst, method, route, {**q, "_here": "1" if here else "0"},
                              json.dumps(body).encode() if body is not None else b"")
        return r.status, json.loads(r.body)

    def get(self, path, **q):
        status, got = self.ask("GET", path, **q)
        self.assertEqual(status, 200, got)
        return got

    def test_the_listing_names_the_dialog(self):
        with mock.patch.object(chooser, "name", return_value="Finder"):
            self.assertEqual(self.get("edit/list", dir=self.root, root=self.root)["choose"], "Finder")
        with mock.patch.object(chooser, "name", return_value=None):
            self.assertIsNone(self.get("edit/list", dir=self.root, root=self.root)["choose"])
        with mock.patch.object(chooser, "name", return_value="Finder"):    # a folder not listed: said with its error too
            status, got = self.ask("GET", "edit/list", dir=os.path.join(self.root, "src", "a.py"), root=self.root)
        self.assertEqual(status, 400)
        self.assertEqual(got, {"error": "invalid", "message": f"{os.path.join(self.root, 'src', 'a.py')} is not a directory",
                               "choose": "Finder"})

    def test_the_dialog_s_answer(self):
        with mock.patch.object(chooser, "choose", return_value="/picked/plan.md") as ch:
            self.assertEqual(self.ask("POST", "edit/choose", {"what": "file", "start": self.root}),
                             (200, {"path": "/picked/plan.md"}))
        ch.assert_called_once_with("file", self.root)
        with mock.patch.object(chooser, "choose", return_value=None):
            self.assertEqual(self.ask("POST", "edit/choose", {"what": "folder", "start": self.root}), (200, {"path": None}))
        for raised, code in [(chooser.Busy("A dialog is open already"), 409), (chooser.ChooseError("no file dialog"), 400)]:
            with mock.patch.object(chooser, "choose", side_effect=raised):
                self.assertEqual(self.ask("POST", "edit/choose", {"what": "file", "start": self.root})[0], code)

    def test_a_page_elsewhere_gets_no_dialog(self):
        with mock.patch.object(chooser, "name", return_value="Finder"), mock.patch.object(chooser, "choose") as ch:
            self.assertIsNone(self.ask("GET", "edit/list", here=False, dir=self.root, root=self.root)[1]["choose"])
            self.assertEqual(self.ask("POST", "edit/choose", {"what": "file", "start": self.root}, here=False)[0], 400)
        ch.assert_not_called()

    def test_the_files_for_go_to_file(self):
        got = self.get("edit/files", dir=self.root, root=self.root)
        self.assertEqual(got["files"], ["src/a.py"])
        self.assertEqual(self.ask("GET", "edit/files", dir="/etc", root=self.root)[0], 400)


class PanelTest(unittest.TestCase):
    """edit/about says where the file can be shown, edit/reveal shows it there -- for a page on this machine only."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(os.path.realpath(self.tmp.name), "work")
        os.makedirs(os.path.join(self.root, "figs"))
        self.png = os.path.join(self.root, "figs", "a plot #1.png")
        with open(self.png, "wb") as fh:
            fh.write(PNG)
        self.fake = FakeGalaxia(filer(), folder=FILER, docs=Folder())
        self.addCleanup(self.fake.close)
        self.inst = self.fake.open(folder=self.root)

    def ask(self, method, route, body=None, here=True, **q):
        r = self.fake.request(self.inst, method, route, {**q, "_here": "1" if here else "0"},
                              json.dumps(body).encode() if body is not None else b"")
        return r.status, json.loads(r.body)

    def test_about_says_what_it_is_and_where_it_can_be_shown(self):
        with mock.patch.object(chooser, "shower", return_value="Finder"):
            status, got = self.ask("GET", "edit/about", path=self.png, root=self.root)
            self.assertIsNone(self.ask("GET", "edit/about", here=False, path=self.png, root=self.root)[1]["reveal"])
        self.assertEqual((status, got["kind"], got["type"], got["size"], got["reveal"]),
                         (200, "image", "image/png", len(PNG), "Finder"))
        status, got = self.ask("GET", "edit/about", path="/etc/hosts", root=self.root)
        self.assertEqual((status, got["error"], "is not under" in got["message"]), (400, "invalid", True))

    def test_shown_in_the_file_manager(self):
        with mock.patch.object(chooser, "reveal") as reveal:
            self.assertEqual(self.ask("POST", "edit/reveal", {"path": self.png, "root": self.root}), (200, {}))
            reveal.assert_called_once_with(self.png)
            self.assertEqual(self.ask("POST", "edit/reveal", {"path": "/etc/hosts", "root": self.root})[0], 400)
            self.assertEqual(self.ask("POST", "edit/reveal", {"path": self.png, "root": self.root}, here=False)[0], 400)
            self.assertEqual(reveal.call_count, 1)


class PanelCodeTest(unittest.TestCase):
    """The panel's code (galaxia_fileedit.PANEL), served by the app's backend at fileedit/<path...> -- the panel's
    /api/fileedit/... -- for any page of its origin (no instance named): each file as what it is, served by Galaxia
    from disk under the package's folder (Response.file_at's root, the app asking `docs`); nothing outside it."""

    def setUp(self):
        self.fake = FakeGalaxia(filer(), folder=FILER, docs=Folder())
        self.addCleanup(self.fake.close)

    def served(self, rel):
        r = self.fake.request(None, "GET", f"fileedit/{rel}")
        return r.status, r.file

    def test_each_file_of_the_panel_as_what_it_is(self):
        for rel, kind in (("start.js", "text/javascript"), ("editor.css", "text/css"),
                          ("vendor/editor.js", "text/javascript"), ("pdfjs/web/viewer.html", "text/html"),
                          ("pdfjs/build/pdf.mjs", "text/javascript"), ("pdfjs/web/locale/en-US/viewer.ftl", "text/plain")):
            status, file = self.served(rel)
            self.assertEqual(status, 200, rel)
            self.assertEqual(file["path"], os.path.realpath(os.path.join(galaxia_fileedit.PANEL, rel)), rel)
            self.assertTrue(file["type"].startswith(kind), (rel, file["type"]))
            self.assertEqual(file["root"], os.path.realpath(galaxia_fileedit.PANEL))
        inst = self.fake.open(folder=os.path.realpath(tempfile.gettempdir()))
        self.assertEqual(self.fake.request(inst, "GET", "fileedit/page.js").status, 200)   # an instance's page too

    def test_nothing_outside_it(self):
        for rel in ("../backend.py", "pdfjs/../../__init__.py", "nothing.js", "", "vendor"):
            self.assertEqual(self.served(rel)[0], 404, rel)


if __name__ == "__main__":
    unittest.main()
