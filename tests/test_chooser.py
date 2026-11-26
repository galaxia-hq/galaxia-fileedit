"""The system's dialogs on the dashboard's machine (chooser.py): its Open dialog, asked at a folder, one at a time, and
what its answer becomes; its file manager showing a file where it is -- each command faked."""

import os
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

import filer_app  # noqa: F401 - Galaxia's (and its galaxia_app) first

from galaxia_fileedit import chooser


def done(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class ChooserTest(unittest.TestCase):
    """The dialog, its command faked: what it is asked, and what its answer becomes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.start = os.path.realpath(self.tmp.name)

    def run_with(self, which, answer, what="file", start=None):
        with mock.patch.object(chooser, "tool", return_value=which), \
                mock.patch.object(chooser.subprocess, "run", return_value=answer) as run:
            got = chooser.choose(what, self.start if start is None else start)
        return got, run.call_args

    def test_macos_s_dialog_is_asked_through_applescript_at_the_folder(self):
        got, call = self.run_with("osascript", done("/Users/x/notes/plan.md\n"))
        self.assertEqual(got, "/Users/x/notes/plan.md")
        self.assertEqual(call.args[0], ["osascript", "-", "file", self.start])
        self.assertEqual(call.kwargs["input"], chooser.APPLESCRIPT)
        got, call = self.run_with("osascript", done("/Users/x/notes/\n"), what="folder")
        self.assertEqual(got, "/Users/x/notes")                       # a folder's path, its "/" left off
        self.assertEqual(call.args[0][2], "folder")

    def test_cancelled_is_none(self):
        self.assertIsNone(self.run_with("osascript", done(""))[0])
        self.assertIsNone(self.run_with("zenity", done("", 1))[0])
        self.assertIsNone(self.run_with("kdialog", done("", 1))[0])
        self.assertIsNone(self.run_with("osascript", done("", -15))[0])          # its dialog ended by a signal

    def test_linux_s_dialogs(self):
        got, call = self.run_with("zenity", done("/home/x/a.py\n"))
        self.assertEqual(got, "/home/x/a.py")
        self.assertEqual(call.args[0][:2], ["zenity", "--file-selection"])
        self.assertIn(f"--filename={self.start}/", call.args[0])
        self.assertNotIn("--directory", call.args[0])
        self.assertIn("--directory", self.run_with("zenity", done("/home/x\n"), what="folder")[1].args[0])
        _, call = self.run_with("kdialog", done("/home/x\n"), what="folder")
        self.assertEqual(call.args[0][-2:], ["--getexistingdirectory", self.start])

    def test_a_folder_not_there_opens_it_at_home(self):
        _, call = self.run_with("osascript", done(""), start=os.path.join(self.start, "gone"))
        self.assertEqual(call.args[0][3], os.path.expanduser("~"))
        _, call = self.run_with("osascript", done(""), start="relative/path")
        self.assertEqual(call.args[0][3], os.path.expanduser("~"))

    def test_what_it_refuses(self):
        with self.assertRaisesRegex(chooser.ChooseError, "file.*folder"):
            chooser.choose("anything", self.start)
        with mock.patch.object(chooser, "tool", return_value=None):
            with self.assertRaisesRegex(chooser.ChooseError, "no file dialog"):
                chooser.choose("file", self.start)
        with self.assertRaisesRegex(chooser.ChooseError, "did not open: no window"):
            self.run_with("osascript", done("", 1, "no window (-1713)\n"))

    def test_one_dialog_at_a_time(self):
        started, release = threading.Event(), threading.Event()

        def slow(*a, **k):
            started.set()
            release.wait(5)
            return done("/a\n")
        with mock.patch.object(chooser, "tool", return_value="osascript"), mock.patch.object(chooser.subprocess, "run", side_effect=slow):
            got = []
            t = threading.Thread(target=lambda: got.append(chooser.choose("file", self.start)))
            t.start()
            self.assertTrue(started.wait(5))
            with self.assertRaises(chooser.Busy):
                chooser.choose("file", self.start)
            release.set()
            t.join(5)
            self.assertEqual(got, ["/a"])
            with mock.patch.object(chooser.subprocess, "run", return_value=done("/b\n")):
                self.assertEqual(chooser.choose("file", self.start), "/b")   # free again once answered

    def test_which_dialog_this_machine_has(self):
        chooser.tool.cache_clear()
        self.addCleanup(chooser.tool.cache_clear)
        with mock.patch.object(chooser.sys, "platform", "linux"), mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(chooser.tool())                         # no display: nowhere to show it
        chooser.tool.cache_clear()
        with mock.patch.object(chooser.sys, "platform", "linux"), mock.patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True), \
                mock.patch.object(chooser.shutil, "which", side_effect=lambda t: "/usr/bin/kdialog" if t == "kdialog" else None):
            self.assertEqual(chooser.tool(), "kdialog")
            self.assertEqual(chooser.name(), "the file dialog")
        chooser.tool.cache_clear()
        with mock.patch.object(chooser.sys, "platform", "darwin"), mock.patch.object(chooser.shutil, "which", return_value="/usr/bin/osascript"):
            self.assertEqual(chooser.name(), "Finder")


class RevealTest(unittest.TestCase):
    """The file manager, its command faked: Finder's window with the file picked out; a Linux one at its folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(os.path.realpath(self.tmp.name), "a.zip")
        with open(self.path, "wb") as fh:
            fh.write(b"PK")

    def test_macos_selects_it_in_finder(self):
        with mock.patch.object(chooser.sys, "platform", "darwin"), mock.patch.object(chooser.shutil, "which", return_value="/usr/bin/open"), \
                mock.patch.object(chooser.subprocess, "Popen") as popen:
            self.assertEqual(chooser.shower(), "Finder")
            chooser.reveal(self.path)
        self.assertEqual(popen.call_args.args[0], ["open", "-R", self.path])     # shown, never opened in an app

    def test_linux_opens_its_folder_with_a_display(self):
        with mock.patch.object(chooser.sys, "platform", "linux"), mock.patch.object(chooser.shutil, "which", return_value="/usr/bin/xdg-open"), \
                mock.patch.dict(os.environ, {"DISPLAY": ":0"}), mock.patch.object(chooser.subprocess, "Popen") as popen:
            self.assertEqual(chooser.shower(), "the file manager")
            chooser.reveal(self.path)
        self.assertEqual(popen.call_args.args[0], ["xdg-open", os.path.dirname(self.path)])

    def test_none_without_a_display_or_a_file(self):
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        with mock.patch.object(chooser.sys, "platform", "linux"), mock.patch.dict(os.environ, env, clear=True):
            self.assertIsNone(chooser.shower())
            with self.assertRaises(chooser.ChooseError):
                chooser.reveal(self.path)
        with mock.patch.object(chooser, "shower", return_value="Finder"), self.assertRaisesRegex(chooser.ChooseError, "does not exist"):
            chooser.reveal(self.path + ".gone")


if __name__ == "__main__":
    unittest.main()
