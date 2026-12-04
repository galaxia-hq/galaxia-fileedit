"""The live documents (galaxia_fileedit/livedocs.py), as the app's backend holds them: each file open one Yjs document
(pycrdt), which every panel editing it shares, with the file on disk one more of its editors -- what is written to the
file merged in, around what the panels typed and did not save; the conflict zone, conflicts settled, a save, a panel's
hold, an actor's change put in live or proposed, a file no panel has open opened for it; a folder's listing filled in
with what the rooms say; and a panel's stream of a file, as frames. Ported from the tests Galaxia's platform had of its
own (its tests/test_platform_editor.py, before its Python server was deleted)."""
import base64
import difflib
import os
import queue
import random
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from filer_app import FILER  # noqa: F401 - (Galaxia's first)

from pycrdt import Doc, Text

from galaxia_fileedit import livedocs


def page_of(init: dict):
    """A panel's copy of the document, from its stream's `init`."""
    doc = Doc()
    doc.apply_update(init["update"])
    return doc, doc.get("text", type=Text)


def drain(conn) -> list:
    out = []
    while True:
        try:
            out.append(conn.queue.get_nowait())
        except queue.Empty:
            return out


class ChangeTest(unittest.TestCase):
    """`change`: a text made to hold another, by what differs."""

    def check(self, old, new):
        doc = Doc()
        doc["t"] = text = Text(old)
        livedocs.change(text, new)
        self.assertEqual(str(text), new)

    def test_it_makes_the_text_exactly_the_new_one(self):
        for old, new in [("a😀b\nline two\nline three\n", "a😀b\nline 2 😀\n"), ("x\r\ny\r\n", "x\r\nz\r\ny\r\n"),
                         ("", "new\n"), ("gone\n", ""), ("é\nü\n", "é\nüü\nnew\n"), ("same\n", "same\n")]:
            self.check(old, new)

    def test_random_texts_of_wide_characters(self):
        rng = random.Random(7)
        alphabet = "ab\n😀é "
        for _ in range(500):
            self.check("".join(rng.choice(alphabet) for _ in range(rng.randint(0, 30))),
                       "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 30))))

    def test_lines_left_alone_keep_what_was_typed_in_them(self):
        """A change elsewhere does not touch a line: an edit made in it meanwhile, by another, stays."""
        base = Doc()
        base["text"] = Text("one\ntwo\nthree\n")
        page, disk = Doc(), Doc()
        page.apply_update(base.get_update())
        disk.apply_update(base.get_update())
        page.get("text", type=Text).insert(len("one\ntw"), "(o)")
        livedocs.change(disk.get("text", type=Text), "one\ntwo\nTHREE\n")
        page.apply_update(disk.get_update())
        self.assertEqual(str(page.get("text", type=Text)), "one\ntw(o)o\nTHREE\n")


class MergeTest(unittest.TestCase):
    """`merge`: three ways, by line, as version control merges."""

    BASE = "a\nb\nc\nd\ne\n"

    def check(self, mine, theirs, merged, conflicts=()):
        text, found, _ = livedocs.merge(self.BASE, mine, theirs)
        self.assertEqual(text, merged)
        self.assertEqual([(text[s:e], t) for s, e, _, t, _ in found], list(conflicts))

    def test_changes_to_different_lines_both_kept(self):
        self.check("A\nb\nc\nd\ne\n", "a\nb\nc\nD\ne\n", "A\nb\nc\nD\ne\n")
        self.check("a\nB\nc\nd\ne\n", "a\nb\nC\nd\ne\n", "a\nB\nC\nd\ne\n")     # side by side too

    def test_the_same_change_is_no_conflict(self):
        self.check("a\nX\nc\nd\ne\n", "a\nX\nc\nd\ne\n", "a\nX\nc\nd\ne\n")

    def test_a_line_changed_on_both_sides_differently_is_a_conflict_mine_kept(self):
        self.check("a\nb\nMINE\nd\ne\n", "a\nb\nTHEIRS\nd\ne\n", "a\nb\nMINE\nd\ne\n", [("MINE\n", "THEIRS\n")])
        self.check("a\nb\nMINE\nd\ne\n", "a\nb\nd\ne\n", "a\nb\nMINE\nd\ne\n", [("MINE\n", "")])   # deleted there
        self.check(self.BASE + "mine\n", self.BASE + "theirs\n", self.BASE + "mine\n", [("mine\n", "theirs\n")])

    def test_lines_guarded_are_a_conflict_when_theirs_changes_them(self):
        text, found, _ = livedocs.merge(self.BASE, self.BASE, "a\nB\nc\nd\nE\n", guard=[(1, 2)])
        self.assertEqual(text, "a\nb\nc\nd\nE\n")                       # unguarded: merged
        self.assertEqual([(text[s:e], t, zone) for s, e, _, t, zone in found], [("b\n", "B\n", True)])

    def test_lines_put_in_inside_a_guarded_range_are_a_conflict_at_its_edges_not(self):
        inside = livedocs.merge(self.BASE, self.BASE, "a\nb\nNEW\nc\nd\ne\n", guard=[(1, 3)])
        self.assertEqual(inside[0], self.BASE)
        self.assertEqual([(t, zone) for _, _, _, t, zone in inside[1]], [("NEW\n", True)])
        for theirs in ("a\nNEW\nb\nc\nd\ne\n", "a\nb\nc\nNEW\nd\ne\n"):   # just before it, just after it
            self.assertEqual(livedocs.merge(self.BASE, self.BASE, theirs, guard=[(1, 3)])[:2], (theirs, []))

    def test_a_change_beside_a_guarded_line_mine_changed_merges(self):
        mine = "a\nb\nMINE\nd\ne\n"                                        # mine's line 2, guarded
        text, found, _ = livedocs.merge(self.BASE, mine, "a\nb\nc\nNEW\nd\ne\n", guard=[(2, 3)])
        self.assertEqual((text, found), ("a\nb\nMINE\nNEW\nd\ne\n", []))
        text, found, _ = livedocs.merge(self.BASE, mine, "a\nb\nc\nd\nE\n", guard=[(2, 3)])
        self.assertEqual((text, found), ("a\nb\nMINE\nd\nE\n", []))

    def test_a_guarded_line_is_found_after_lines_mine_put_in_before_it(self):
        mine = "a\nNEW1\nNEW2\nb\nc\nd\ne\n"                              # base's c is mine's line 4, guarded
        text, found, _ = livedocs.merge(self.BASE, mine, "a\nb\nC\nd\ne\n", guard=[(1, 3), (4, 5)])
        self.assertEqual([(text[s:e], t, zone) for s, e, _, t, zone in found], [("c\n", "C\n", True)])

    def test_guarded_lines_are_mine_s_not_base_s(self):
        mine = "TOP\n" + self.BASE                                          # a line put in here: base's line 1 is mine's 2
        text, found, _ = livedocs.merge(self.BASE, mine, "a\nB\nc\nd\ne\n", guard=[(2, 3)])
        self.assertEqual([(text[s:e], t) for s, e, _, t, _ in found], [("b\n", "B\n")])

    def test_it_counts_what_only_mine_has(self):
        self.assertEqual(livedocs.merge(self.BASE, "a\nB\nc\nd\ne\n", self.BASE)[2], 1)
        self.assertEqual(livedocs.merge(self.BASE, self.BASE, "a\nB\nc\nd\ne\n")[2], 0)


class EndsTest(unittest.TestCase):
    """The lines alike at both ends of two texts left out of their diff (`_opcodes`, `_blocks`): the same text made
    of the other, as fast as what changed is small."""

    def test_the_opcodes_make_the_one_text_the_other_and_the_blocks_are_theirs(self):
        rng = random.Random(11)
        for _ in range(3000):
            a = [rng.choice("ab\n") + "\n" for _ in range(rng.randint(0, 12))]      # lines that repeat
            b = list(a)
            for _ in range(rng.randint(0, 3)):                                     # a few lines changed, put in, gone
                at = rng.randint(0, len(b))
                b[at:at + rng.randint(0, 2)] = [rng.choice("abc\n") + "\n" for _ in range(rng.randint(0, 2))]
            ops = livedocs._opcodes(a, b)
            out, i, j = [], 0, 0
            for t, i1, i2, j1, j2 in ops:
                self.assertEqual((i1, j1), (i, j))
                if t == "equal":
                    self.assertEqual(a[i1:i2], b[j1:j2])
                out, i, j = out + b[j1:j2], i2, j2
            self.assertEqual((out, i, j), (b, len(a), len(b)))
            self.assertFalse(any(x[0] == y[0] == "equal" for x, y in zip(ops, ops[1:])))
            blocks = livedocs._blocks(a, b)
            self.assertEqual(blocks[:-1], [(i1, j1, i2 - i1) for t, i1, i2, j1, j2 in ops if t == "equal"])
            self.assertEqual(blocks[-1], (len(a), len(b), 0))
            self.assertFalse(any(i1 + n == i2 and j1 + n == j2                     # none beside the next
                                 for (i1, j1, n), (i2, j2, _) in zip(blocks, blocks[1:-1])))
            if livedocs._ends(a, b) == (0, 0):                                      # nothing alike at the ends:
                self.assertEqual(ops, [tuple(o) for o in
                                       difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()])

    def test_lines_repeated_at_a_change_s_edge_are_kept_where_the_start_has_them(self):
        """The file's "A X A A" made "A A", where the panel changed its first A: the file's change is X and an A after
        it (the start's A kept where it is), so the two merge -- not the first A and X gone, a conflict."""
        text, found, _ = livedocs.merge("A\nX\nA\nA\n", "A typed\nX\nA\nA\n", "A\nA\n")
        self.assertEqual((text, found), ("A typed\nA\n", []))

    def test_a_small_change_to_a_large_file_is_merged_at_once(self):
        base = large_text(40_000)                                                  # 1.8 MB, a blank line in four
        theirs = base.replace("line 39900 ", "line 39900 changed ", 1)
        doc = Doc()
        doc["text"] = text = Text(base)
        start = time.perf_counter()
        merged, found, _ = livedocs.merge(base, base, theirs)
        livedocs.change(text, merged)
        took = time.perf_counter() - start
        self.assertEqual((str(text), found), (theirs, []))
        self.assertLess(took, 2.0)                                                 # (every line diffed: 28 s)


class RoomBase(unittest.TestCase):
    """A file open for editing, and panels' edits of it, by hand."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        self.path = os.path.join(self.root, "notes.py")
        self.write("def f():\n    return 1\n\nx = f()\n")
        self.editors = livedocs.LiveDocs(poll=3600)      # looked at by hand here (`check`, `look`)
        self.addCleanup(self.editors.close)

    def write(self, text: str) -> None:
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(text)
        st = os.stat(self.path)                      # a later mtime: the same second may not tell writes apart
        os.utime(self.path, ns=(st.st_atime_ns, st.st_mtime_ns + random.randint(1, 10**6)))

    def disk(self) -> str:
        with open(self.path, encoding="utf-8") as fh:
            return fh.read()

    def open(self, cid: str, client: int = 1):
        room, conn = self.editors.join(self.path, self.root, cid, client)
        events = drain(conn)
        self.assertEqual(events[0][0], "init")
        doc, text = page_of(events[0][1])
        return room, conn, doc, text

    def type(self, room, cid, doc, at: int, what: str) -> None:
        before = doc.get_state()
        doc.get("text", type=Text).insert(at, what)
        room.edit(cid, doc.get_update(before))

    def edit(self, room, cid, doc, old: str, new: str) -> None:
        """A panel's edit: `old`'s first appearance made `new`."""
        text, before = doc.get("text", type=Text), doc.get_state()
        at = len(str(text)[:str(text).index(old)].encode())
        del text[at:at + len(old.encode())]
        text.insert(at, new)
        room.edit(cid, doc.get_update(before))

    def sync(self, conn, doc) -> None:
        """The panel's copy, with what it was sent since (another's edits, an actor's, the disk's)."""
        for name, v in drain(conn):
            if name == "update":
                doc.apply_update(v["update"])

    def region(self, room, conflict: dict) -> str:
        """A conflict's lines, as the panel finds them: its UTF-16 positions in the document."""
        units = str(room.text).encode("utf-16-le")
        return units[2 * conflict["from"]:2 * conflict["to"]].decode("utf-16-le")

    def zone(self, room) -> list:
        """The conflict zone's text, as the panel finds it: its UTF-16 ranges of the document."""
        return [self.region(room, {"from": a, "to": b}) for a, b in room.state()["zone"]]


class RoomTest(RoomBase):
    """A file open for editing: what panels send, what the disk does, and what is saved."""

    def test_a_panel_opens_the_file_as_it_is(self):
        room, conn, doc, text = self.open("p1")
        self.assertEqual(str(text), self.disk())
        self.assertFalse(room.dirty)

    def test_a_panel_s_edit_reaches_the_others_and_not_itself(self):
        room, c1, d1, t1 = self.open("p1", 1)
        _, c2, d2, t2 = self.open("p2", 2)
        drain(c1)
        self.type(room, "p1", d1, 0, "# hi\n")
        updates = [v for name, v in drain(c2) if name == "update"]
        self.assertEqual(len(updates), 1)
        d2.apply_update(updates[0]["update"])
        self.assertEqual(str(t2), "# hi\n" + self.disk())
        self.assertFalse([v for name, v in drain(c1) if name == "update"])
        self.assertTrue(room.dirty)

    def test_the_disk_s_change_merges_around_what_was_not_saved(self):
        room, conn, doc, text = self.open("p1")
        self.type(room, "p1", doc, 0, "# typed, not saved\n")
        drain(conn)
        self.write("def f():\n    return 2\n\nx = f()\n")          # an actor's edit, on another line
        room.check()
        updates = [v for name, v in drain(conn) if name == "update"]
        self.assertTrue(updates and updates[0]["disk"])
        for u in updates:
            doc.apply_update(u["update"])
        merged = "# typed, not saved\ndef f():\n    return 2\n\nx = f()\n"
        self.assertEqual(str(text), merged)
        self.assertEqual(str(room.text), merged)
        self.assertTrue(room.dirty)                  # the file has the actor's change, not the typed line
        self.assertIsNotNone(room.changed)
        room.save()
        self.assertEqual(self.disk(), merged)
        self.assertFalse(room.dirty)

    def test_the_same_lines_changed_on_both_sides_are_a_conflict_not_a_merge(self):
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 10")             # typed here, not saved
        drain(conn)
        self.write("def f():\n    return 2\n\nx = f()\n")                # the actor's, the same line
        room.check()
        self.assertFalse([v for name, v in drain(conn) if name == "update"])   # nothing merged into the panel's line
        self.assertIn("return 10", str(room.text))
        [c] = room.state()["conflicts"]
        self.assertEqual((self.region(room, c), c["theirs"], c["base"]), ("    return 10\n", "    return 2\n", "    return 1\n"))
        self.assertIn("return 2", self.disk())                          # the file is the actor's until a panel says
        room.settle(c["id"], "theirs")
        self.assertEqual(str(room.text), self.disk())
        self.assertEqual(room.state()["conflicts"], [])
        self.assertFalse(room.dirty)

    def test_lines_changed_on_one_side_merge_around_a_conflict(self):
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 10")
        self.write("# top\ndef f():\n    return 2\n\nx = f()\ny = 2\n")  # a line above, the same line, a line below
        room.check()
        self.assertEqual(str(room.text), "# top\ndef f():\n    return 10\n\nx = f()\ny = 2\n")
        self.assertEqual(len(room.conflicts), 1)

    def test_keep_both_and_keep_mine(self):
        room, conn, doc, text = self.open("p1")
        self.type(room, "p1", doc, len(str(text)), "y = 3\n")
        self.write("def f():\n    return 1\n\nx = f()\nz = 9\n")          # both put a line at the end
        room.check()
        [c] = room.state()["conflicts"]
        self.assertEqual((self.region(room, c), c["theirs"]), ("y = 3\n", "z = 9\n"))
        room.settle(c["id"], "both")
        self.assertTrue(str(room.text).endswith("x = f()\ny = 3\nz = 9\n"))
        self.edit(room, "p1", doc, "return 1", "return 3")
        self.write("def f():\n    return 4\n\nx = f()\nz = 9\n")
        room.check()
        [c] = room.state()["conflicts"]
        room.settle(c["id"], "mine")
        self.assertIn("return 3", str(room.text))
        self.assertTrue(room.dirty)                                      # the file has the actor's: a save writes mine
        with self.assertRaisesRegex(livedocs.DocError, "settled already"):
            room.settle(c["id"], "theirs")

    def test_a_conflict_s_lines_move_with_edits_before_them(self):
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "x = f()", "x = f() * 2")
        self.write("def f():\n    return 1\n\nx = g()\n")
        room.check()
        self.type(room, "p1", doc, 0, "# 😀 a wide note above\n")        # wider in UTF-8 than in UTF-16
        self.edit(room, "p1", doc, "* 2", "* 3")                         # and in it
        [c] = room.state()["conflicts"]
        self.assertEqual(self.region(room, c), "x = f() * 3\n")

    def test_a_save_does_not_overwrite_a_conflict_it_just_found(self):
        room, conn, doc, text = self.open("p1")
        self.type(room, "p1", doc, len(str(text)), "y = 3\n")
        self.write("def f():\n    return 1\n\nx = f()\nz = 9\n")    # not looked at before the save
        with self.assertRaisesRegex(livedocs.DocError, "Resolve the conflicts"):
            room.save()
        self.assertTrue(self.disk().endswith("z = 9\n"))               # the actor's line still there
        [c] = room.state()["conflicts"]
        room.settle(c["id"], "both")
        room.save()
        self.assertEqual(self.disk(), "def f():\n    return 1\n\nx = f()\ny = 3\nz = 9\n")

    def test_a_save_keeps_the_lines_of_a_conflict_already_shown(self):
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 10")
        self.write("def f():\n    return 2\n\nx = f()\n")
        room.check()
        room.save()
        self.assertIn("return 10", self.disk())
        self.assertEqual(room.conflicts, {})

    def test_a_write_from_before_a_save_does_not_undo_it_unasked(self):
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 5")
        room.save()
        self.write("def f():\n    return 1\n\nx = f() + 1\n")          # a script's: the file before the save, changed
        room.check()
        self.assertEqual(str(room.text), "def f():\n    return 5\n\nx = f() + 1\n")   # its other change merged
        [c] = room.state()["conflicts"]                                  # the saved line: asked about
        self.assertEqual((self.region(room, c), c["theirs"], c["zone"]), ("    return 5\n", "    return 1\n", True))

    def test_undoing_a_save_on_purpose_is_asked_then_taken(self):
        room, conn, doc, text = self.open("p1")
        original = str(text)
        self.edit(room, "p1", doc, "return 1", "return 5")
        room.save()
        self.write(original)                                             # `git checkout` of the file, say
        room.check()
        [c] = room.state()["conflicts"]
        room.settle(c["id"], "theirs")
        self.assertEqual(str(room.text), original)
        self.assertFalse(room.dirty)

    def test_a_change_after_a_save_to_other_lines_merges(self):
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 5")
        room.save()
        self.write("def f():\n    return 5\n\nx = f() + 1\n")          # read after the save, changed elsewhere
        room.check()
        self.assertEqual(str(room.text), self.disk())
        self.assertEqual(room.conflicts, {})

    def test_an_actor_rewriting_lines_edited_here_is_asked_about(self):
        """Auto-saved as typed, then rewritten by an actor that read them: the lines kept, its rewrite shown."""
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 5")
        room.save()
        self.edit(room, "p1", doc, "x = f()", "x = f() * 2")              # a second save, of another line
        room.save()
        self.write("def f():\n    return 6\n\nx = f() * 3\n")          # read after both, rewrote both
        room.check()
        found = sorted((self.region(room, c), c["theirs"], c["zone"]) for c in room.state()["conflicts"])
        self.assertEqual(found, [("    return 5\n", "    return 6\n", True), ("x = f() * 2\n", "x = f() * 3\n", True)])

    def test_the_zone_is_what_the_panels_changed_moved_with_every_edit(self):
        room, conn, doc, text = self.open("p1")
        self.assertEqual(self.zone(room), [])
        self.edit(room, "p1", doc, "return 1", "return 1  # 😀 one")
        self.assertEqual(self.zone(room), ["return 1  # 😀 one"])
        self.write("# a line the actor put on top\ndef f():\n    return 1  # 😀 one\n\nx = f()\n")
        room.check()                                                     # the disk's: not in it, and it moves
        self.assertEqual(self.zone(room), ["return 1  # 😀 one"])
        self.edit(room, "p1", doc, "x = f()\n", "")                        # a line taken out: where it was
        self.assertEqual(len(room.zone), 2)
        self.assertEqual(room.zone[1][0], room.zone[1][1])

    def test_a_line_in_the_zone_changed_by_the_actor_after_a_save_is_asked_about(self):
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 5")
        room.save()
        room.check()
        self.write("def f():\n    return 6\n\nx = f() + 1\n")          # its line, and another
        room.check()
        self.assertEqual(str(room.text), "def f():\n    return 5\n\nx = f() + 1\n")
        [c] = room.state()["conflicts"]
        self.assertTrue(c["zone"])

    def test_cleared_the_zone_s_lines_are_the_file_s_again(self):
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 5")
        room.save()
        self.assertEqual(room.clear_zone()["zone"], [])
        self.write("def f():\n    return 6\n\nx = f()\n")
        room.check()
        self.assertEqual(room.conflicts, {})
        self.assertIn("return 6", str(room.text))

    def test_the_actor_s_rewrite_taken_is_not_the_zone_s(self):
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 5")
        room.save()
        self.write("def f():\n    return 6\n\nx = f()\n")
        room.check()
        [c] = room.state()["conflicts"]
        room.settle(c["id"], "theirs")
        self.write("def f():\n    return 7\n\nx = f()\n")              # the actor again: merged, not asked
        room.check()
        self.assertEqual((room.conflicts, self.disk()), ({}, str(room.text)))

    def test_a_second_actor_s_change_to_a_conflict_s_lines_is_that_conflict_s(self):
        """Two actors: the first rewrote a line edited here (a conflict); the second, reading the file, added to the
        first's rewrite. Not merged around the line kept here: the conflict shows the file's lines as they are now."""
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 1  # many shapes, I suppose")
        room.save()
        self.write("def f():\n    return 1  # circle\n    # square\n\nx = f()\n")     # the first actor's, in its place
        room.check()
        [first] = room.state()["conflicts"]
        self.write("def f():\n    return 1  # circle\n    # square\n    # kite\n\nx = f()\n")   # the second's, after it
        room.check()
        self.assertEqual(str(room.text), "def f():\n    return 1  # many shapes, I suppose\n\nx = f()\n")
        [c] = room.state()["conflicts"]
        self.assertEqual(c["theirs"], "    return 1  # circle\n    # square\n    # kite\n")
        self.assertEqual((c["since"], c["zone"]), (first["since"], True))
        self.assertGreater(c["at"], first["at"])
        room.settle(c["id"], "theirs")
        self.assertEqual(str(room.text), self.disk())

    def rewritten(self, room, doc):
        """A line edited here, saved, then rewritten by an actor: its conflict."""
        self.edit(room, "p1", doc, "return 1", "return 5")
        room.save()
        self.write("def f():\n    return 6\n\nx = f()\n")
        room.check()
        [c] = room.state()["conflicts"]
        return c

    def test_the_file_s_lines_edited_in_the_box_go_in_place_of_the_panel_s(self):
        room, conn, doc, _ = self.open("p1")
        c = self.rewritten(room, doc)
        drain(conn)
        room.settle(c["id"], "edited", "    return 6 + 1\n", theirs="    return 6\n", mine="    return 5\n")
        self.assertTrue([v for name, v in drain(conn) if name == "update"])   # sent to the panels
        self.assertEqual((room.state()["conflicts"], str(room.text)), ([], "def f():\n    return 6 + 1\n\nx = f()\n"))
        self.assertEqual(self.zone(room), ["    return 6 + 1\n"])          # the panel's lines now: the zone's
        room.save()
        self.assertEqual(self.disk(), "def f():\n    return 6 + 1\n\nx = f()\n")
        self.write("def f():\n    return 7\n\nx = f()\n")              # the actor again: asked
        room.check()
        self.assertEqual(len(room.conflicts), 1)

    def test_lines_edited_from_what_changed_since_are_refused(self):
        room, conn, doc, _ = self.open("p1")
        c = self.rewritten(room, doc)
        self.write("def f():\n    return 7\n\nx = f()\n")              # the actor again, while the box was open
        room.check()
        [c] = room.state()["conflicts"]
        with self.assertRaisesRegex(livedocs.DocError, "the proposed lines changed"):
            room.settle(c["id"], "edited", "    return 6 + 1\n", theirs="    return 6\n", mine="    return 5\n")
        with self.assertRaisesRegex(livedocs.DocError, "your lines changed"):
            room.settle(c["id"], "edited", "    return 7 + 1\n", theirs="    return 7\n", mine="    return 4\n")
        with self.assertRaisesRegex(livedocs.DocError, "the lines, please"):
            room.settle(c["id"], "edited")
        self.assertEqual(len(room.conflicts), 1)                         # still there, to look at again
        room.settle(c["id"], "edited", "", theirs="    return 7\n", mine="    return 5\n")   # all taken out
        self.assertEqual(str(room.text), "def f():\n\nx = f()\n")

    def test_a_conflict_beside_the_one_edited_stays_on_its_lines(self):
        room, conn, doc, _ = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 5")
        self.edit(room, "p1", doc, "x = f()", "x = f() * 5")
        room.save()
        self.write("def f():\n    return 6\n\nx = f() * 6\n")
        room.check()
        first, second = room.state()["conflicts"]
        room.settle(first["id"], "edited", "    return 6\n    # two lines now, 😀\n")
        [second] = room.state()["conflicts"]
        self.assertEqual((self.region(room, second), second["theirs"]), ("x = f() * 5\n", "x = f() * 6\n"))
        self.assertEqual(str(room.text), "def f():\n    return 6\n    # two lines now, 😀\n\nx = f() * 5\n")

    def test_the_zone_goes_once_the_file_s_last_panel_closed_it(self):
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 5")
        room.save()
        room.leave(conn)
        self.editors.look()
        self.assertTrue(room.zone)                                       # its stream may come back: kept a moment
        room.idle_since -= livedocs.ZONE_GRACE + 1
        self.editors.look()
        self.assertEqual(room.zone, [])

    def test_a_save_writes_its_own_file_only_and_keeps_its_mode(self):
        os.chmod(self.path, 0o755)
        room, conn, doc, text = self.open("p1")
        self.type(room, "p1", doc, 0, "#!/bin/sh\n")
        room.save()
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o755)
        self.assertEqual(sorted(os.listdir(self.root)), ["notes.py"])   # nothing left beside it
        room.check()                                 # its own write: no change from the disk
        self.assertFalse([v for name, v in drain(conn) if name == "update" and v.get("disk")])

    def test_a_file_deleted_on_disk_is_written_again_by_a_save(self):
        room, conn, doc, text = self.open("p1")
        os.unlink(self.path)
        room.check()
        self.assertTrue(room.missing)
        room.save()
        self.assertEqual(self.disk(), str(text))
        self.assertFalse(room.missing)

    def test_a_panel_that_goes_takes_its_cursor_with_it(self):
        room, c1, _, _ = self.open("p1", 11)
        room2, c2, _, _ = self.open("p2", 22)
        room.aware("p1", b"\x01\x02")
        self.assertIn(("aware", {"update": b"\x01\x02"}), drain(c2))
        _, c3, _, _ = self.open("p3", 33)                   # a panel that comes later is sent the others' cursors
        room.leave(c1)
        self.assertIn(("left", {"client": 11}), drain(c2))

    def test_a_panel_s_stream_again_ends_the_old_one(self):
        room, c1, _, _ = self.open("p1")
        _, again, _, _ = self.open("p1")
        self.assertIsNone(c1.queue.get_nowait())
        self.assertIs(room.conns["p1"], again)

    def test_a_file_with_unsaved_changes_stays_open_after_its_panels_go(self):
        room, conn, doc, text = self.open("p1")
        self.type(room, "p1", doc, 0, "# kept\n")
        room.leave(conn)
        clean = os.path.join(self.root, "clean.txt")
        with open(clean, "w") as fh:
            fh.write("x\n")
        other, oc = self.editors.join(clean, self.root, "p2", 2)
        other.leave(oc)
        for r in (room, other):
            r.idle_since -= livedocs.LINGER + 1
        self.editors.look()
        self.assertNotIn(os.path.realpath(clean), self.editors.rooms)
        self.assertIn(self.path, self.editors.rooms)
        _, again, d2, t2 = self.open("p3")
        self.assertTrue(str(t2).startswith("# kept\n"))

    def test_what_cannot_be_opened(self):
        with open(os.path.join(self.root, "b.bin"), "wb") as fh:
            fh.write(b"\x00\x01\x02")
        with open(os.path.join(self.root, "latin.txt"), "wb") as fh:
            fh.write("café".encode("latin-1"))
        for path, said in [("/etc/hosts", "not under"), (os.path.join(self.root, "b.bin"), "not a text file"),
                           (os.path.join(self.root, "latin.txt"), "not UTF-8"),
                           (os.path.join(self.root, "none.txt"), "does not exist"), (self.root, "not a file"),
                           ("notes.py", "absolute")]:
            with self.assertRaisesRegex(livedocs.DocError, said):
                self.editors.join(path, self.root, "p", 1)
        with mock.patch.object(livedocs, "MAX_BYTES", 10):
            with self.assertRaisesRegex(livedocs.DocError, "too large"):
                self.editors.join(self.path, self.root, "p", 1)

    def test_a_link_out_of_the_root_is_refused(self):
        os.symlink("/etc/hosts", os.path.join(self.root, "hosts"))
        with self.assertRaisesRegex(livedocs.DocError, "not under"):
            self.editors.join(os.path.join(self.root, "hosts"), self.root, "p", 1)

    def test_a_file_not_open_is_not_edited_nor_saved(self):
        for call in (lambda: self.editors.edit(self.path, self.root, "p1", b"\0\0"),
                     lambda: self.editors.save(self.path, self.root),
                     lambda: self.editors.state(self.path, self.root)):
            with self.assertRaisesRegex(livedocs.DocError, "is not open"):
                call()
        room, conn, _, _ = self.open("p1")
        with self.assertRaisesRegex(livedocs.DocError, "no longer open here"):
            self.editors.hold(self.path, self.root, "p2", "ask")         # another panel's: not one of its seats
        with self.assertRaisesRegex(livedocs.DocError, "no longer open here"):
            self.editors.aware(self.path, self.root, "p2", b"\x01")


class PutTest(RoomBase):
    """An actor's change put into a file open (Room.put), live or as proposals, and a panel that asks about each change
    on disk (Room.hold "ask")."""

    BY = {"gatherer": "g", "channel": "c1", "via": "test"}

    def put(self, room, old: str, new: str, how: str = "live", by=None):
        seen = room.view((by or self.BY)["channel"] if how == "propose" else None)
        self.assertIn(old, seen)
        return room.put(seen, seen.replace(old, new, 1), by or self.BY, how)

    def test_live_it_lands_at_once_in_its_hue_and_on_disk_without_what_was_not_saved(self):
        room, conn, doc, text = self.open("p1")
        self.type(room, "p1", doc, 0, "# typed, not saved\n")
        got = self.put(room, "x = f()", "x = f() + 1")
        self.assertEqual((got["landed"], got["held"], got["proposed"]), (1, [], []))
        self.assertEqual(str(room.text), "# typed, not saved\ndef f():\n    return 1\n\nx = f() + 1\n")
        self.assertEqual(self.disk(), "def f():\n    return 1\n\nx = f() + 1\n")    # its line only
        self.assertTrue(room.dirty)
        marks = room.state()["marks"]
        self.assertEqual([(m["gatherer"], m["channel"]) for m in marks], [("g", "c1")])
        raw = str(room.text)
        self.assertEqual(raw[marks[0]["from"]:marks[0]["to"]], "x = f() + 1\n")
        self.assertIn("c1", [v.get("by") for name, v in drain(conn) if name == "update"])   # sent as the actor's
        room.check()                                 # its own write is not a change on disk to merge
        self.assertFalse(room.conflicts)

    def test_live_a_change_to_lines_the_panel_is_editing_is_held_for_it(self):
        room, conn, doc, text = self.open("p1")
        self.edit(room, "p1", doc, "return 1", "return 10")                 # in the conflict zone now
        got = self.put(room, "    return 10\n", "    return 100\n")
        self.assertEqual((got["landed"], len(got["held"])), (0, 1))
        c = room.conflicts[got["held"][0]]
        self.assertEqual((c.base, c.theirs, c.zone, c.agent["why"], c.agent["put"]),
                         ("    return 10\n", "    return 100\n", True, "zone", True))
        self.assertIn("return 10\n", str(room.text))
        room.save()                                  # a save leaves it held: it is the actor's, not the disk's
        self.assertIn(c.id, room.conflicts)
        room.settle(c.id, "theirs")
        self.assertIn("    return 100\n", str(room.text))
        self.assertEqual(self.disk(), "def f():\n    return 100\n\nx = f()\n")

    def test_proposed_nothing_changes_until_it_is_accepted_and_the_actor_builds_on_its_own(self):
        room, conn, doc, text = self.open("p1")
        was = self.disk()
        got = self.put(room, "return 1", "return 2", "propose")
        self.assertEqual(len(got["proposed"]), 1)
        self.assertEqual((str(room.text), self.disk()), (was, was))
        c = room.conflicts[got["proposed"][0]]
        self.assertEqual((c.base, c.theirs, c.agent["why"]), ("    return 1\n", "    return 2\n", "approve"))
        self.assertIn("return 2", room.view("c1"))                          # its own, in
        self.assertNotIn("return 2", room.view("c2"))                       # another's, not
        again = self.put(room, "return 2", "return 3", "propose")           # on its own: one proposal still
        self.assertEqual(len(again["proposed"]), 1)
        c = room.conflicts[again["proposed"][0]]
        self.assertEqual((c.base, c.theirs), ("    return 1\n", "    return 3\n"))
        self.put(room, "x = f()", "x = f() * 2", "propose")                 # another place: two
        self.assertEqual(len([c for c in room.conflicts.values() if c.agent]), 2)
        room.settle(c.id, "theirs")
        self.assertEqual(self.disk(), "def f():\n    return 3\n\nx = f()\n")   # the one accepted, written
        rest = next(c for c in room.conflicts.values() if c.agent)
        room.settle(rest.id, "mine")
        self.assertEqual(self.disk(), "def f():\n    return 3\n\nx = f()\n")
        self.assertFalse(room.conflicts)

    def test_a_proposal_over_lines_changed_since_is_not_accepted_as_it_was(self):
        room, conn, doc, text = self.open("p1")
        c = room.conflicts[self.put(room, "return 1", "return 2", "propose")["proposed"][0]]
        self.edit(room, "p1", doc, "return 1", "return 7")
        with self.assertRaisesRegex(livedocs.DocError, "changed since it was proposed"):
            room.settle(c.id, "theirs")
        room.settle(c.id, "mine")

    def test_what_changed_meanwhile_is_merged_onto_and_refused_where_it_meets(self):
        room, conn, doc, text = self.open("p1")
        seen = room.view()
        self.edit(room, "p1", doc, "x = f()", "y = f()")
        room.put(seen, seen.replace("return 1", "return 5"), self.BY, "live")
        self.assertEqual(str(room.text), "def f():\n    return 5\n\ny = f()\n")
        self.sync(conn, doc)
        self.assertEqual(str(text), str(room.text))   # the panel has it as it landed
        seen = room.view()
        self.edit(room, "p1", doc, "return 5", "return 6")
        with self.assertRaisesRegex(livedocs.DocError, "read it again"):
            room.put(seen, seen.replace("return 5", "return 9"), self.BY, "live")

    def test_a_panel_that_asks_has_each_change_on_disk_asked_about_and_reject_puts_its_lines_back(self):
        room, conn, doc, text = self.open("p1")
        room.hold("p1", "ask")
        self.assertTrue(room.state()["asking"])
        self.write("def f():\n    return 2\n\nx = f()\n")            # not in the zone: still asked about
        room.check()
        (c,) = room.conflicts.values()
        self.assertEqual((c.asked, c.zone, c.agent, c.theirs), (True, False, None, "    return 2\n"))
        self.assertIn("return 1", str(room.text))
        room.settle(c.id, "mine")
        self.assertEqual(self.disk(), "def f():\n    return 1\n\nx = f()\n")    # put back on the file
        self.write("def f():\n    return 3\n\nx = f()\n")
        room.check()
        (c,) = room.conflicts.values()
        room.settle(c.id, "theirs")
        self.assertEqual(str(room.text), "def f():\n    return 3\n\nx = f()\n")
        room.hold("p1", "zone")                      # merged again, as before
        self.write("def f():\n    return 4\n\nx = f()\n")
        room.check()
        self.assertFalse(room.conflicts)
        self.assertIn("return 4", str(room.text))
        with self.assertRaises(livedocs.DocError):
            room.hold("p1", "sometimes")

    def test_a_panel_that_never_asks_has_the_zone_merged_and_the_file_s_lines_win_over_unsaved_ones(self):
        room, conn, doc, text = self.open("p1")
        room.hold("p1", "never")
        self.assertEqual((room.state()["hold"], room.state()["asking"]), ("never", False))
        self.edit(room, "p1", doc, "return 1", "return 5")
        room.save()                                                      # in the zone, saved
        self.write("def f():\n    return 6\n\nx = f()\n")              # an actor's rewrite of it: merged in
        room.check()
        self.assertFalse(room.conflicts)
        self.assertEqual(str(room.text), "def f():\n    return 6\n\nx = f()\n")
        self.edit(room, "p1", doc, "x = f()", "x = f() + 1")             # typed, not saved
        self.write("def f():\n    return 6\n\nx = f() * 2\n")          # the same line on disk, differently
        room.check()
        self.assertFalse(room.conflicts)
        self.assertEqual(str(room.text), "def f():\n    return 6\n\nx = f() * 2\n")   # the file's lines taken
        self.sync(conn, doc)
        self.assertEqual(str(text), str(room.text))                      # and sent to the panel

    def test_the_strictest_panel_s_hold_counts(self):
        room, conn, doc, text = self.open("p1")
        room.hold("p1", "never")
        room2, conn2, doc2, text2 = self.open("p2", client=2)
        self.assertEqual(room.state()["hold"], "zone")                   # p2 opened it as the default: the zone asked about
        self.edit(room, "p1", doc, "return 1", "return 5")
        room.save()
        self.write("def f():\n    return 6\n\nx = f()\n")
        room.check()
        (c,) = room.conflicts.values()
        self.assertTrue(c.zone)
        room.hold("p2", "ask")
        self.assertEqual(room.state()["hold"], "ask")
        room.leave(conn2)
        self.assertEqual(room.state()["hold"], "never")                  # the other panel gone: its hold with it

    def test_a_file_no_panel_has_open_is_opened_for_an_actor_s_change_and_kept_while_it_waits(self):
        # an editor in Review covers every file of its folder, open or not: the change to one no panel has open is a
        # proposal too, kept in the file opened for it till a panel settles it -- the file on disk as it was
        os.makedirs(os.path.join(self.root, "src"))
        other = os.path.join(self.root, "src", "b.py")
        with open(other, "w") as fh:
            fh.write("y = 1\n")
        was = self.disk()
        seen = self.editors.view(self.path, self.root, "c1")              # no panel: opened for it
        self.assertEqual(seen, was)
        got = self.editors.put(self.path, self.root, seen, seen.replace("return 1", "return 2"), self.BY, "propose")
        self.assertEqual(len(got["proposed"]), 1)
        self.assertEqual(self.disk(), was)
        self.assertIn("return 2", self.editors.view(self.path, self.root, "c1"))   # its own, in
        seen = self.editors.view(other, self.root, "c1")
        self.editors.put(other, self.root, seen, "y = 2\n", self.BY, "propose")
        # counted in the listing, open by a panel or not: a file's own, a folder's of the files in it
        listed = {e["name"]: e["proposed"] for e in listing(self.editors, self.root, self.root)["entries"]}
        self.assertEqual(listed, {"src": 1, "notes.py": 1})
        src = listing(self.editors, os.path.join(self.root, "src"), self.root)["entries"]
        self.assertEqual([e["proposed"] for e in src], [1])
        # kept open past LINGER while it waits, no panel ever having come
        room = self.editors.rooms[self.path]
        room.idle_since = time.time() - 3600
        self.editors.look()
        self.assertIn(self.path, self.editors.rooms)
        (c,) = room.conflicts.values()
        self.editors.settle(self.path, self.root, c.id, "theirs")          # accepted: written to the file
        self.assertEqual(self.disk(), was.replace("return 1", "return 2"))
        self.assertEqual(listing(self.editors, self.root, self.root)["entries"][1]["proposed"], 0)
        room.idle_since = time.time() - 3600
        self.editors.look()
        self.assertNotIn(self.path, self.editors.rooms)                   # nothing waits: closed
        self.assertIn(os.path.realpath(other), self.editors.rooms)        # the other's still waits
        clean = os.path.join(self.root, "src", "c.py")                    # opened to be read alone: closed as one
        with open(clean, "w") as fh:                                      # its last panel left
            fh.write("z = 1\n")
        self.editors.view(clean, self.root)
        self.editors.rooms[os.path.realpath(clean)].idle_since = time.time() - 3600
        self.editors.look()
        self.assertNotIn(os.path.realpath(clean), self.editors.rooms)


def listing(editors, directory, root, since=None, changed=None):
    """A folder's listing as FileEdit's edit/list gives it: Galaxia's (its entries, folders first, then files, by name;
    its room fields nothing, as Galaxia's are once it has no rooms) filled in by the live documents (`listed`) --
    `changed`, who changed what in it (Galaxia's docs.writers), asked only where a conflict is to be credited."""
    real = livedocs.resolve(directory, root)
    names = sorted(os.listdir(real), key=lambda n: (not os.path.isdir(os.path.join(real, n)), n.lower()))
    got = {"dir": directory, "entries": [{"name": n, "dir": os.path.isdir(os.path.join(real, n)), "pages": 0,
                                          "dirty": False, "conflicts": 0, "proposed": 0, "waiting": []} for n in names]}
    asked = []

    def writers(dirs, since):
        asked.append((dirs, since))
        return changed or {}
    out = editors.listed(got, directory, root, writers, since)
    out["asked"] = asked
    return out



class ListingTest(RoomBase):
    """A folder's listing (Galaxia's) filled in with what the rooms say: the panels with a file open, its unsaved
    changes, its conflicts with the disk, the actors' proposals waiting in it, and whose changes wait for the reader --
    a folder's of the files in it, all the way down."""

    BY = {"gatherer": "g", "channel": "c9", "via": "test"}

    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(self.root, "src"))
        self.b = os.path.join(self.root, "src", "b.py")
        with open(self.b, "w") as fh:
            fh.write("x = 1\n")
        with open(os.path.join(self.root, "a.txt"), "w") as fh:
            fh.write("a")

    def waiting(self, directory, changed=None):
        return {e["name"]: [w["channel"] for w in e["waiting"]]
                for e in listing(self.editors, directory, self.root, changed=changed)["entries"]}

    def test_the_panels_and_what_no_one_saved(self):
        room, conn, doc, text = self.open("p1")
        self.type(room, "p1", doc, 0, "#")
        got = listing(self.editors, self.root, self.root)
        self.assertEqual([e["name"] for e in got["entries"]], ["src", "a.txt", "notes.py"])
        notes = got["entries"][2]
        self.assertEqual((notes["pages"], notes["dirty"], notes["conflicts"]), (1, True, 0))
        self.assertEqual((got["entries"][1]["pages"], got["entries"][1]["dirty"]), (0, False))
        self.assertEqual(got["asked"], [])                                # no conflict to credit: no one asked
        self.write("def f():\n    return 2\n\nx = f()\n")
        self.edit(room, "p1", doc, "return 1", "return 3")
        room.check()
        self.assertEqual(listing(self.editors, self.root, self.root)["entries"][2]["conflicts"], 1)
        with self.assertRaisesRegex(livedocs.DocError, "not under"):
            listing(self.editors, "/etc", self.root)

    def test_nothing_waits_from_the_actors_with_no_file_open(self):
        self.assertEqual(self.waiting(os.path.join(self.root, "src")), {"b.py": []})

    def test_an_actor_s_proposal_waits_in_its_file_and_its_folder(self):
        room, conn = self.editors.join(self.b, self.root, "p1", 1)
        seen = room.view("c9")
        room.put(seen, seen.replace("x = 1", "x = 2"), self.BY, "propose")
        self.assertEqual(self.waiting(os.path.join(self.root, "src")), {"b.py": ["c9"]})
        self.assertEqual(self.waiting(self.root)["src"], ["c9"])
        (c,) = room.conflicts.values()
        room.settle(c.id, "theirs")                  # accepted: nothing waits
        self.assertEqual(self.waiting(self.root)["src"], [])

    def test_a_conflict_waits_from_the_actors_that_changed_the_file_since_it_began(self):
        room, conn = self.editors.join(self.b, self.root, "p1", 1)
        room.conflicts["k"] = livedocs.Conflict(0, 1, "x", "y", since=time.time() - 45)
        now = time.time()
        changed = {"src/b.py": [{"gatherer": "g", "channel": "c2", "at": now - 30, "how": "modified"},   # 30 s ago
                                {"gatherer": "g", "channel": "c1", "at": now - 60, "how": "modified"}],  # 60 s ago
                   "src/c.py": [{"gatherer": "g", "channel": "c3", "at": now - 10, "how": "modified"}]}
        self.assertEqual(self.waiting(self.root, changed)["src"], ["c2"])
        got = listing(self.editors, self.root, self.root, since=now - 100, changed=changed)
        self.assertEqual(got["asked"], [([self.root, self.root], now - 100)])   # who changed what, asked of Galaxia
        room.conflicts["k"].since = time.time() - 90
        self.assertEqual(self.waiting(self.root, changed)["src"], ["c1", "c2"])


class StreamTest(RoomBase):
    """A panel's stream of a file (LiveDocs.open): its events as frames -- {name, value} and the Yjs bytes -- until
    another of the same panel's takes its place or it is closed, its panel then out of the room."""

    def test_its_events_as_frames(self):
        opened = self.editors.open(self.path, self.root, "p1", 7)
        frames = iter(opened)
        head, data = next(frames)
        self.assertEqual((head["name"], head["value"]["state"]), ("init", None))
        doc = Doc()
        doc.apply_update(data)                                           # the document, the frame's data
        self.assertEqual(str(doc.get("text", type=Text)), self.disk())
        self.assertIsInstance(base64.b64decode(head["value"]["sv"]), bytes)
        self.assertEqual(head["value"]["aware"], [])
        head, data = next(frames)
        self.assertEqual((head["name"], head["value"]["pages"], data), ("state", 1, None))
        other = self.editors.open(self.path, self.root, "p2", 8)
        self.editors.aware(self.path, self.root, "p2", b"\x05\x06")
        names = []
        while "aware" not in names:
            head, data = next(frames)
            names.append(head["name"])
        self.assertEqual(data, b"\x05\x06")                             # another panel's cursor, the frame's data
        later = iter(self.editors.open(self.path, self.root, "p3", 9))   # a panel that comes later: the others' cursors
        self.assertEqual([base64.b64decode(a) for a in next(later)[0]["value"]["aware"]], [b"\x05\x06"])
        again = self.editors.open(self.path, self.root, "p2", 8)         # p2's stream again: the one before ends
        self.assertTrue(all(isinstance(f, tuple) for f in other))
        self.assertIs(self.editors.rooms[self.path].conns["p2"], again.conn)   # (its end leaves the new one be)
        self.assertEqual(livedocs.frame("failed", {"error": "no"}), ({"name": "failed", "value": {"error": "no"}}, None))

    def test_closed_it_leaves_the_room_and_a_panel_gone_leaves_every_room(self):
        opened = self.editors.open(self.path, self.root, "p1", 7)
        room = self.editors.rooms[self.path]
        _, c2 = self.editors.join(self.path, self.root, "p2", 8)
        opened.close()
        self.assertNotIn("p1", room.conns)
        self.assertIn(("left", {"client": 7}), drain(c2))
        self.assertEqual(list(opened), [])                               # ended
        self.editors.leave_seat("p2")
        self.assertEqual(room.conns, {})
        self.assertIsNone(c2.queue.get_nowait())                         # its stream ended too
        self.assertIsNotNone(room.idle_since)

    def test_the_looks_run_while_a_file_is_open(self):
        editors = livedocs.LiveDocs(poll=0.01)
        self.addCleanup(editors.close)
        self.assertIsNone(editors.thread)                                # nothing open: no looks
        room, conn = editors.join(self.path, self.root, "p1", 1)
        self.assertIsNotNone(editors.thread)
        self.write("def f():\n    return 2\n\nx = f()\n")
        deadline = time.time() + 5
        while "return 2" not in str(room.text) and time.time() < deadline:
            time.sleep(0.01)
        self.assertIn("return 2", str(room.text))                        # looked at: merged in
        room.leave(conn)
        with mock.patch.object(livedocs, "LINGER", 0.0):
            while editors.thread is not None and time.time() < deadline:
                time.sleep(0.01)
        self.assertEqual((editors.rooms, editors.thread), ({}, None))    # closed, and no more looks
        editors.join(self.path, self.root, "p1", 1)
        self.assertIsNotNone(editors.thread)                             # opened again: looked at again


def large_text(lines: int) -> str:
    """A text of `lines` lines, as prose's: most different, every fourth blank and some a fence (lines that repeat:
    what makes a diff slow)."""
    return "".join("\n" if i % 4 == 3 else "```\n" if i % 9 == 5 else f"line {i} {'word ' * (i % 23)}\n"
                   for i in range(lines))


class LargeMergeTest(unittest.TestCase):
    """A large file's change on disk merged on the looks' thread (LiveDocs.look) -- two lines far apart changed, so
    that all between them is diffed (`_opcodes` leaves out only the ends alike) -- the calls made meanwhile not held
    for it: a folder's listing filled in, another open file's state; only the file merged waits (its room's lock).
    Slower meanwhile, as they share the interpreter's lock with the merge (each release of it, a call's system calls,
    the merge's for up to sys.getswitchinterval()), but each a fraction of the merge. Galaxia's platform had this test
    while it kept the live documents (its tests/test_platform_ts.py, LargeMergeTest: its home read while a worker
    merged a file)."""

    LINES = 20_000                                   # 900 KB: seconds of merging here, all of it diffed

    def test_a_large_merge_does_not_hold_the_other_calls(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = os.path.realpath(tmp.name)
        big, small = os.path.join(root, "big.md"), os.path.join(root, "small.md")
        text = large_text(self.LINES)
        for path, what in ((big, text), (small, "a\n")):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(what)
        editors = livedocs.LiveDocs(poll=0.02)
        self.addCleanup(editors.close)
        opened = editors.open(big, root, "p1", 1)
        frames = iter(opened)
        self.assertEqual(next(frames)[0]["name"], "init")
        editors.join(small, root, "p2", 2)

        def call() -> float:
            start = time.perf_counter()
            got = editors.listed({"entries": [{"name": "big.md"}, {"name": "small.md"}]}, root, root,
                                 lambda dirs, since: {})
            pages = [e["pages"] for e in got["entries"]] + [editors.state(small, root)["pages"]]
            if pages != [1, 1, 1]:
                wrong.append(pages)
            return time.perf_counter() - start

        wrong: list = []
        for _ in range(3):
            call()                                                       # (warm)
        took: list = []
        done = threading.Event()

        def calls() -> None:
            while not done.is_set():
                took.append(call())
                time.sleep(0.005)

        changed = text.replace("line 10 ", "line 10 changed ", 1) \
                      .replace(f"line {self.LINES - 10} ", f"line {self.LINES - 10} changed on disk ", 1)
        self.assertEqual(changed.count("changed"), 2)                    # (both lines there: none a blank, a fence)
        with open(big, "w", encoding="utf-8") as fh:
            fh.write(changed)
        start = time.perf_counter()
        t = threading.Thread(target=calls)
        t.start()
        late = threading.Timer(120, opened.close)                        # no merge by then: the stream ended
        late.start()
        try:
            for head, _ in frames:
                if head["name"] == "update" and head["value"].get("disk"):
                    break
        finally:
            late.cancel()
            done.set()
            t.join()
        merged_in = time.perf_counter() - start
        print(f"\n  a {len(text.encode()) // 1000} KB file's change merged in {merged_in:.2f} s; meanwhile {len(took)} "
              f"calls, the slowest {max(took) * 1000:.0f} ms", file=sys.stderr)
        self.assertIn("changed on disk", editors.view(big, root))
        self.assertEqual(wrong, [])
        self.assertGreater(len(took), 3)                                 # made while it merged
        self.assertLess(max(took), merged_in / 3)                        # (held for it: as long as it)


if __name__ == "__main__":
    unittest.main()
