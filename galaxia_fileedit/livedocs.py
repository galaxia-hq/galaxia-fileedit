"""The live documents: each text file open in the editor's panels is one document of a CRDT -- Yjs's, kept here by
pycrdt (the Python binding of its Rust port) -- of which every panel editing it holds a copy; and what an actor (or
anything else) writes to the file is merged in as it lands, three ways, as version control merges: the lines only the
file changed take its change, and the lines it changed in the conflict zone -- those the panels edited since the file
was opened -- or that the panels changed too, differently, are a conflict: the panels' kept, the file's shown beside
them, for a panel to take or not. Held in the app's backend process (FileEdit's `live`), one room per real file path,
shared by all of the app's instances and panels -- what Galaxia's platform held for every app before (its
livedocs.py, then its TypeScript port), rule by rule.

    a panel opens a file       `LiveDocs.join` (`open`: its stream, as frames): the file's document (made from the
                               file the first time it is opened), every other panel's cursor, and then -- through its
                               stream (`Conn.queue`) -- the others' edits and cursors, and the disk's changes, as they
                               come. Each panel is a seat of its own (its id, Request.panel): its stream again takes the
                               place of the one before; a panel gone (`leave_seat`) leaves every room it was in
    a panel edits              `Room.edit`: its update applied here, and sent on to the other panels; what it changed,
                               put in the conflict zone (`zone`: ranges of the document, moved with each edit, until
                               a panel clears it, or the last panel goes -- ZONE_GRACE seconds after, a panel's stream
                               may come back)
    a panel's cursor moves     `Room.aware`: kept (a panel that opens the file later is sent it), and sent on
                               (y-protocols' awareness updates, passed through unread)
    the file changes on disk   `Room.check`, every POLL seconds while the file is open: `merge` of the file as last
                               read or written here (`disk`), the document, and the file now; the merged text made the
                               document's (an edit here, sent to every panel), and each conflict kept (`Conflict`:
                               where the panels' lines are, moved with each edit, and the file's)
    a panel settles a conflict `Room.settle`: the panels' lines kept, the file's taken in their place, or both -- or
                               lines the panel made of the file's in its box (Edit), in place of the panels' (`edited`)
    a panel saves              `Room.save`: the document written to the file, in place of it (whoever reads it
                               meanwhile reads all of the old or all of the new) -- the file's own change taken in
                               first, and not saved over where it is a conflict found then; a conflict shown before is
                               settled as the panels' lines. Saved, the zone's lines are still its: a change on disk to
                               them -- an actor rewriting what was typed, a script's write from the file before the
                               save -- is a conflict (`Conflict.zone`), the panels say which
    a panel holds it           `Room.hold`: how a panel takes the file's changes on disk (HOLDS), the strictest of the
                               panels' counting -- "zone" (the default: merged, but for the conflict zone), "ask" (every
                               change asked about, not merged in -- `Conflict.asked`: the document keeps its lines; the
                               file's beside them, taken or put back, Reject writing the document's lines over the
                               file's), or "never" (every change merged in, the zone too; lines the panels changed
                               differently, and did not save, take the file's)
    an actor changes it        `Room.put`: the whole text as the actor wants it (from what it read: `view`) -- "live",
    through the app            its changes in the document at once, marked in its hue (`marks`), and written to the
                               file (its lines only: what the panels typed and did not save stays unsaved); those to
                               the conflict zone's lines held for the panels (a `Conflict` with `agent`, why "zone").
                               Or "propose": none of it in, each change held for the panels to accept or reject (why
                               "approve": its proposals) -- the actor reading the text with its own proposals in
                               (`view`), its next change building on them; accepted, written to the file

A file whose document has changes no one saved, or an actor's changes put in through the app waiting for the panels
(its proposals, or lines the panels were editing: Room.put), stays open after its last panel goes (a panel opened
again finds them); one with none is closed LINGER seconds after. The app may put an actor's change into a file no panel
has open (`view`, `put`: its editor's mode covering every file of its folder): the file is opened for it, and closed as
one its last panel left. Only a regular file of UTF-8 text, at most MAX_BYTES, opens, and only under the root the
panel names.

What a panel's stream sends (`Opened`: frames, each (head, data) -- head {name, value}, data the Yjs bytes of
`update`, else none; `sv` and `aware` in base64):

    init     {epoch, sv, aware, state: null} + the document (a Yjs update): first, and again once its stream is opened
             again -- `epoch` this document's, another once the backend started again
    update   {disk, by} + a Yjs update: another panel's edit, the file's change on disk merged in (`disk`), or an
             actor's change put in (`by`: its channel)
    aware    {} + another panel's cursor (a y-protocols awareness update)
    left     {client}: a panel gone
    state    the file's state, after each edit, any panel's and the disk's: {dirty, missing, error, changed, saved,
             pages, now, hold, asking, conflicts: [{id, from, to (UTF-16), base, theirs, at, since, zone, asked,
             agent}], zone: [[from, to]...], marks: [{from, to, gatherer, channel}]}
    failed   {error}: it could not be opened

A folder's listing is Galaxia's (docs.listing); what the rooms say of its entries -- how many panels have each open,
its unsaved changes, its conflicts, the actors' proposals and whose changes wait -- is filled in here (`listed`)."""

import base64
import bisect
import difflib
import os
import queue
import stat
import tempfile
import threading
import time
import uuid
from typing import Callable, Dict, List, Optional, Tuple

from pycrdt import Doc, Text

POLL = 0.4                  # seconds between looks at each open file
STOP_WAIT = 10.0            # seconds `close` waits for a look under way to end
LINGER = 30.0               # seconds a file with nothing unsaved stays open after its last panel goes
FINE = 4000                 # changed lines up to this many characters (old and new) are changed by character
RECENT = 1800.0             # seconds an actor's change to a file counts in a listing's `writers`, none asked
CREDIT = 3.0                # seconds an actor's recorded change may come before the change on disk it made
ZONE_GRACE = 5.0            # seconds the conflict zone stays after the last panel with the file open goes
GONE_CHECK = 5.0            # the most a stream waits before it looks whether it was closed
TAKES = ("mine", "theirs", "both", "edited")   # how a conflict is settled (Room.settle)
HOLDS = ("never", "zone", "ask")   # how a panel takes the file's changes on disk (Room.hold), the least strict first:
                                   # never asked about, asked about in the conflict zone, each asked about
PUTS = ("live", "propose")  # how an actor's change is put in (Room.put): at once, or held for the panels to accept
ROOT = "text"               # the document's one shared type: the file's text
MAX_BYTES = 2_000_000       # the largest file opened
TEMP = ".ag-edit"           # what a file being saved is written as first, beside it (Galaxia's listings leave it out)


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


# -------------------------------------------------------------------------------------------- a file of text


class DocError(ValueError):
    """What the panel is told: why a file cannot be opened, edited or saved."""


class _Changing(Exception):
    """The file changed while it was read: read it again later."""


def _signature(st: os.stat_result) -> tuple:
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def read(path: str) -> Tuple[str, tuple]:
    """The file's text and its signature, read between two looks at it that agree."""
    try:
        before = os.stat(path)
    except FileNotFoundError:
        raise DocError(f"{path} does not exist") from None
    if not stat.S_ISREG(before.st_mode):
        raise DocError(f"{path} is not a file")
    if before.st_size > MAX_BYTES:
        raise DocError(f"{path} is too large to edit here ({before.st_size:,} bytes, limit {MAX_BYTES:,})")
    with open(path, "rb") as fh:
        raw = fh.read(MAX_BYTES + 1)
    after = os.stat(path)
    if _signature(before) != _signature(after):
        raise _Changing()
    if len(raw) > MAX_BYTES:
        raise DocError(f"{path} is too large to edit here")
    if b"\0" in raw[:8192]:
        raise DocError(f"{path} is not a text file")
    try:
        return raw.decode("utf-8"), _signature(after)
    except UnicodeDecodeError:
        raise DocError(f"{path} is not UTF-8 text") from None


def resolve(path: str, root: str) -> str:
    """`path`, with its links followed, if it is under `root` (likewise): what a panel may open or save."""
    if not path or not root or not os.path.isabs(path) or not os.path.isabs(root):
        raise DocError("an absolute path and the directory it is under, please")
    real, top = os.path.realpath(path), os.path.realpath(root)
    if os.path.commonpath([real, top]) != top:
        raise DocError(f"{path} is not under {root}")
    return real


# -------------------------------------------------------------------------------------------- merging lines


def _ends(a: List[str], b: List[str]) -> Tuple[int, int]:
    """How many lines `a` and `b` have alike at their start, and then at their end -- never a line twice: what a change
    of the one into the other did not touch."""
    n = min(len(a), len(b))
    p = 0
    while p < n and a[p] == b[p]:
        p += 1
    s = 0
    while s < n - p and a[-1 - s] == b[-1 - s]:
        s += 1
    return p, s


def _opcodes(a: List[str], b: List[str]) -> List[Tuple[str, int, int, int, int]]:
    """difflib's opcodes making the lines `a` the lines `b` (SequenceMatcher, autojunk off), looked for only between
    the lines alike at both ends (`_ends`), as git's diff does: SequenceMatcher takes time as the square of how often
    a line repeats (a blank one, a fence), so a small change to a large file took as long as the file's every line
    compared (a 1.8 MB file's, 9 s), and now as long as the change's. Lines repeated at a change's edge may be found
    changed one place later than SequenceMatcher would have them: the lines alike at the start kept where they are."""
    p, s = _ends(a, b)
    ops = [("equal", 0, p, 0, p)] if p else []
    ops += [(t, i1 + p, i2 + p, j1 + p, j2 + p) for t, i1, i2, j1, j2 in
            difflib.SequenceMatcher(None, a[p:len(a) - s], b[p:len(b) - s], autojunk=False).get_opcodes()]
    if s:
        ops.append(("equal", len(a) - s, len(a), len(b) - s, len(b)))
    return ops


def _blocks(a: List[str], b: List[str]) -> List[Tuple[int, int, int]]:
    """difflib's matching blocks of the lines `a` and `b`, found as `_opcodes` finds its opcodes: (i, j, n) each, in
    order, none beside the next, the last (len(a), len(b), 0)."""
    p, s = _ends(a, b)
    out = [(0, 0, p)] if p else []
    out += [(i + p, j + p, n) for i, j, n in
            difflib.SequenceMatcher(None, a[p:len(a) - s], b[p:len(b) - s], autojunk=False).get_matching_blocks() if n]
    if s:
        out.append((len(a) - s, len(b) - s, s))
    return out + [(len(a), len(b), 0)]


def _hunks(base: List[str], new: List[str]) -> List[tuple]:
    """What `new` changed of `base`'s lines: (start, end, its lines there) of each change."""
    return [(i1, i2, new[j1:j2]) for t, i1, i2, j1, j2 in _opcodes(base, new) if t != "equal"]


def _both(base: List[str], mine: List[str], theirs: List[str]) -> Optional[List[str]]:
    """`base`'s lines with `mine`'s changes and `theirs`', if they change different lines of it (side by side is
    different); None if one changes a line the other does, or both put lines in at the same place."""
    ours, others = _hunks(base, mine), _hunks(base, theirs)
    for a1, a2, _ in ours:
        for b1, b2, _ in others:
            if a1 < b2 and b1 < a2 or a1 == a2 == b1 == b2 or (a1 == a2 and b1 < a1 < b2) or (b1 == b2 and a1 < b1 < a2):
                return None
    out, at = [], 0
    for i1, i2, new in sorted(ours + others, key=lambda h: (h[0], h[1])):
        out += base[at:i1] + new
        at = i2
    return out + base[at:]


def _guarded(a1: int, a2: int, guard) -> bool:
    """Whether `mine`'s lines a1..a2 are in `guard`'s ranges (start, end) -- an empty range, a place between lines:
    whether it is inside one, not at its edge."""
    return any(a1 < g2 and g1 < a2 if a1 < a2 else g1 < a1 < g2 for g1, g2 in guard)


def _theirs_guarded(was: List[str], ours: List[str], others: List[str], at: int, guard) -> bool:
    """Whether a change of `others`' to `was`'s lines is in `guard` -- `mine`'s lines, `ours` from line `at` of it: each
    of `was`'s lines where `ours` has it, after what `ours` changed before it."""
    mine = _hunks(was, ours)
    for i1, i2, _ in _hunks(was, others):
        shift = sum(len(new) - (h2 - h1) for h1, h2, new in mine if h2 <= i1)
        if _guarded(at + i1 + shift, at + i2 + shift, guard):
            return True
    return False


def syncs(o: List[str], a: List[str], b: List[str]) -> List[Tuple[int, int, int, int]]:
    """Where `a` and `b`, each a change of `o`'s lines, both have `o`'s lines as they were: (start, end) of `o`'s,
    and where they start in `a` and in `b` -- in order, the last (the end of all three) empty. What lies between two
    is a place one or both changed."""
    ma, mb = _blocks(o, a), _blocks(o, b)
    out, i, j = [], 0, 0
    while i < len(ma) and j < len(mb):
        (oa, aa, na), (ob, bb, nb) = ma[i], mb[j]
        lo, hi = max(oa, ob), min(oa + na, ob + nb)
        if lo < hi:
            out.append((lo, hi, aa + lo - oa, bb + lo - ob))
        if oa + na < ob + nb:
            i += 1
        else:
            j += 1
    return out + [(len(o), len(o), len(a), len(b))]


def change(text, new: str) -> None:
    """Make `text` (a pycrdt Text) hold `new`: what differs, line by line -- and within changed lines by character,
    where they are short -- deleted and inserted, the rest left as it is, so what others typed around it stays
    where it was. pycrdt counts positions in UTF-8 bytes."""
    old = str(text)
    if old == new:
        return
    a, b = old.splitlines(keepends=True), new.splitlines(keepends=True)
    starts = [0]                                    # each line's start in old, in bytes
    for line in a:
        starts.append(starts[-1] + len(line.encode("utf-8")))
    ops: List[Tuple[int, int, str]] = []            # (start, end, what replaces it), in bytes of old
    for tag, i1, i2, j1, j2 in _opcodes(a, b):
        if tag == "equal":
            continue
        was, now = "".join(a[i1:i2]), "".join(b[j1:j2])
        if tag == "replace" and len(was) + len(now) <= FINE:
            for t, k1, k2, l1, l2 in difflib.SequenceMatcher(None, was, now, autojunk=False).get_opcodes():
                if t != "equal":
                    at = starts[i1] + len(was[:k1].encode("utf-8"))
                    ops.append((at, at + len(was[k1:k2].encode("utf-8")), now[l1:l2]))
        else:
            ops.append((starts[i1], starts[i2], now))
    for start, end, put in reversed(ops):           # from the end: each leaves the positions before it as they were
        if end > start:
            del text[start:end]
        if put:
            text.insert(start, put)


def _meets(a1: int, a2: int, held) -> bool:
    """Whether `mine`'s lines a1..a2 meet any of `held`'s ranges (start, end) -- an empty range: at its edges too."""
    return any(h1 <= a2 and a1 <= h2 if a1 == a2 or h1 == h2 else a1 < h2 and h1 < a2 for h1, h2 in held)


def merge(base: str, mine: str, theirs: str, guard: List[Tuple[int, int]] = (),
          held: List[Tuple[int, int]] = (), theirs_wins: bool = False) -> Tuple[str, List[tuple], int]:
    """Three ways, by line, as version control merges: `base`, and what `mine` and `theirs` each made of it. The
    merged text; each conflict -- lines both changed, differently, or that `theirs` changed among `guard`'s (ranges
    of `mine`'s lines it may not change unasked: the conflict zone), or changed again where `held`'s are (`mine`'s
    lines of the conflicts still open: what `theirs` does there is that conflict's, not merged around it) -- as
    (start, end) of `mine`'s lines kept in the merged text (characters), with `base`'s and `theirs`' lines there, and
    whether it is one for `guard`; and how many of `mine`'s changes `theirs` lacks (kept from `mine` alone).
    `theirs_wins`: lines both changed, differently, take `theirs`' -- no conflict -- but where `held`'s are."""
    o, a, b = base.splitlines(True), mine.splitlines(True), theirs.splitlines(True)
    out, conflicts, kept, size = [], [], 0, 0
    zo = za = zb = 0
    for lo, hi, sa, sb in syncs(o, a, b):
        was, ours, others = o[zo:lo], a[za:sa], b[zb:sb]
        put, conflict = ours, None
        if others == was or ours == others:         # only mine changed it, or both alike (or neither)
            kept += others == was and ours != was
        elif ours == was:                           # only theirs: taken, but where it may not change mine unasked
            if _theirs_guarded(was, ours, others, za, guard):
                conflict = True
            else:
                put = others
        else:
            meets = _meets(za, sa, held)
            both = None if meets else _both(was, ours, others)
            if both is None and theirs_wins and not meets:   # both, differently, and never asked: theirs taken
                put = others
            elif both is None:                      # both, differently (or a conflict still open): mine kept, a conflict
                conflict = _guarded(za, sa, guard)
            elif _theirs_guarded(was, ours, others, za, guard):
                conflict = True
            else:
                put, kept = both, kept + 1
        if conflict is not None:
            n = sum(map(len, ours))
            conflicts.append((size, size + n, "".join(was), "".join(others), conflict))
        out += put + o[lo:hi]
        size += sum(map(len, put)) + sum(map(len, o[lo:hi]))
        zo, za, zb = hi, sa + hi - lo, sb + hi - lo
    return "".join(out), conflicts, kept


def _utf16(raw: bytes, at: int) -> int:
    """A position in UTF-8 bytes (pycrdt's) as one in UTF-16 units (the panel's, JavaScript's)."""
    return len(raw[:at].decode("utf-8", errors="ignore").encode("utf-16-le")) // 2


# -------------------------------------------------------------------------------------------- a file open


class Conn:
    """One panel's stream of a file: what it is sent (`queue`: (event, value), or None to end), its seat (`id`: the
    panel's), its Yjs client id, its last awareness update (its user and cursor), and how it takes the file's changes on
    disk (`hold`: HOLDS)."""

    def __init__(self, cid: str, client: int, hold: str = "zone"):
        self.id, self.client, self.queue, self.aware, self.hold = cid, client, queue.Queue(), None, hold


class Conflict:
    """Lines the panels and the file on disk both changed, differently, or that the file changed in the conflict zone
    (`zone`), or anywhere while a panel asks first (`asked`): the panels' kept in the document -- from `start` to `end`,
    in UTF-8 bytes, moved with each edit (`Room._move`) -- and the file's (`theirs`, over `base`), until a panel settles
    it. Or an actor's change put in through the app, not taken in until a panel says -- its lines (`theirs`) in place
    of these (`agent`: who the app said, with `put` and `why`: "approve", a proposal; "zone", lines the panels are
    editing)."""

    def __init__(self, start: int, end: int, base: str, theirs: str, zone: bool = False, since: Optional[float] = None,
                 agent: Optional[dict] = None, cid: Optional[str] = None, asked: bool = False):
        self.id, self.at, self.zone, self.agent = cid or uuid.uuid4().hex[:12], time.time(), zone, agent
        self.since = self.at if since is None else since      # when the file first changed these lines, unsettled
        self.start, self.end, self.base, self.theirs, self.asked = start, end, base, theirs, asked


def _put_by(c: Conflict, channel: Optional[str] = None, why: Optional[str] = None) -> bool:
    """Whether `c` is an actor's change put in through the app (Room.put) -- that actor's (`channel`), held why
    (`why`)."""
    a = c.agent
    return bool(a and a.get("put") and (channel is None or a.get("channel") == channel)
                and (why is None or a.get("why") == why))


class Room:
    """A file open for editing: its document, the panels editing it, and the file as last read or written here."""

    def __init__(self, path: str):
        text, sig = read(path)
        self.path, self.lock = path, threading.RLock()
        self.epoch = uuid.uuid4().hex               # this document: a panel that had another (the backend started
        self.doc = Doc(allow_multithreading=True)   # again) starts again from this one
        self.doc[ROOT] = self.text = Text(text)
        self.disk, self.sig = text, sig
        self.missing, self.error, self.dirty = False, "", False
        self.changed: Optional[float] = None        # when the file last changed on disk while open
        self.saved: Optional[float] = None          # when it was last saved from here
        self.zone: List[List[int]] = []            # the conflict zone: [start, end] of the document, in UTF-8 bytes
        self._from_page = False                     # an edit being applied is a panel's: put in the zone
        self.conflicts: Dict[str, Conflict] = {}
        self.marks: List[list] = []                 # the lines actors put in live (`put`): [start, end, gatherer, channel]
        self.conns: Dict[str, Conn] = {}
        self.idle_since: Optional[float] = time.time()   # when its last panel went (none came yet: when it opened)
        self._moves = self.text.observe(self._move)

    def _move(self, event) -> None:
        """Each conflict's lines, the conflict zone and the actors' marks, moved with an edit to the document, any
        panel's or this one's (pycrdt's delta, which counts UTF-8 bytes): what is put in a conflict's lines, or at their
        edges, theirs; what is put inside the zone's ranges, or a mark's, not at their edges, theirs. A panel's edit is
        put in the zone: what it put in, and where it took something out (an empty range)."""
        if not self.conflicts and not self.zone and not self.marks and not self._from_page:
            return
        at = 0
        for op in event.delta:
            if "retain" in op:
                at += op["retain"]
            elif "insert" in op:
                n = len(op["insert"].encode("utf-8")) if isinstance(op["insert"], str) else 1
                for c in self.conflicts.values():
                    if at < c.start:
                        c.start, c.end = c.start + n, c.end + n
                    elif at <= c.end:
                        c.end += n
                for z in (*self.zone, *self.marks):
                    if at <= z[0]:
                        z[0], z[1] = z[0] + n, z[1] + n
                    elif at < z[1]:
                        z[1] += n
                if self._from_page:
                    self.zone.append([at, at + n])
                at += n
            elif "delete" in op:
                n = op["delete"]
                for c in self.conflicts.values():
                    c.start = c.start if c.start <= at else max(at, c.start - n)
                    c.end = c.end if c.end <= at else max(at, c.end - n)
                for z in (*self.zone, *self.marks):
                    z[0] = z[0] if z[0] <= at else max(at, z[0] - n)
                    z[1] = z[1] if z[1] <= at else max(at, z[1] - n)
                if self._from_page:
                    self.zone.append([at, at])
        if self._from_page:
            self._join_zone()

    def _join_zone(self) -> None:
        """The conflict zone's ranges that meet, one."""
        kept: List[List[int]] = []
        for z in sorted(self.zone):
            if kept and z[0] <= kept[-1][1]:
                kept[-1][1] = max(kept[-1][1], z[1])
            else:
                kept.append(z)
        self.zone = kept

    def _unzone(self, a: int, b: int) -> None:
        """The conflict zone without what it has from `a` to `b` (UTF-8 bytes of the document), an empty range there
        too: lines about to be put in place of others, not left marking the line after them."""
        kept: List[List[int]] = []
        for z0, z1 in self.zone:
            if z1 < a or z0 > b or (z1 == a and z0 < a) or (z0 == b and z1 > b):
                kept.append([z0, z1])
                continue
            if z0 < a:
                kept.append([z0, a])
            if z1 > b:
                kept.append([b, z1])
        self.zone = kept

    @staticmethod
    def _lines(text: str, ranges) -> List[Tuple[int, int]]:
        """Ranges of `text` (UTF-8 bytes) as ranges (start, end) of its lines: each line a range is on, or an empty
        range is at."""
        starts, at = [], 0
        for line in text.splitlines(True):
            starts.append(at)
            at += len(line.encode("utf-8"))
        if not starts:
            return []
        return [(bisect.bisect_right(starts, a) - 1, bisect.bisect_right(starts, max(a, b - 1))) for a, b in ranges]

    def clear_zone(self) -> dict:
        """The conflict zone cleared: its lines the file's to change, as any other."""
        with self.lock:
            self.zone = []
            self._restate()
            return self.state()

    def state(self) -> dict:
        raw = str(self.text).encode("utf-8")
        return {"dirty": self.dirty, "missing": self.missing, "error": self.error, "changed": self.changed,
                "saved": self.saved, "pages": len(self.conns), "now": time.time(),
                "conflicts": [{"id": c.id, "from": _utf16(raw, c.start), "to": _utf16(raw, c.end), "base": c.base,
                               "theirs": c.theirs, "at": c.at, "since": c.since, "zone": c.zone, "agent": c.agent,
                               "asked": c.asked} for c in sorted(self.conflicts.values(), key=lambda c: c.start)],
                "hold": self._hold(), "asking": self._hold() == "ask",
                "zone": [[_utf16(raw, a), _utf16(raw, b)] for a, b in self.zone],
                "marks": [{"from": _utf16(raw, a), "to": _utf16(raw, b), "gatherer": g, "channel": c}
                          for a, b, g, c in self.marks if b > a]}

    def _send(self, name: str, value, but: Optional[str] = None) -> None:
        for conn in list(self.conns.values()):
            if conn.id != but:
                conn.queue.put((name, value))

    def _restate(self) -> None:
        text = str(self.text)
        raw = text.encode("utf-8")
        for c in list(self.conflicts.values()):     # made the file's by hand: settled
            if raw[c.start:c.end].decode("utf-8", errors="replace") == c.theirs:
                del self.conflicts[c.id]
        self.dirty = text != self.disk
        self._send("state", self.state())

    def _hold(self) -> str:
        """How the file's changes on disk are taken: the strictest of its panels' holds (HOLDS), "zone" with none."""
        return max((c.hold for c in self.conns.values()), key=HOLDS.index, default="zone")

    def hold(self, cid: str, how: str) -> dict:
        """How the panel `cid` takes the file's changes on disk from now: HOLDS."""
        if how not in HOLDS:
            raise DocError(f"hold {how!r}: {', '.join(HOLDS)}")
        with self.lock:
            conn = self.conns.get(cid)
            if conn is None:
                raise DocError("the file is no longer open here. Open it again.")
            conn.hold = how
            self._restate()
            return self.state()

    def join(self, cid: str, client: int, hold: str = "zone") -> Conn:
        if hold not in HOLDS:
            raise DocError(f"hold {hold!r}: {', '.join(HOLDS)}")
        with self.lock:
            old = self.conns.pop(cid, None)
            if old is not None:                     # the panel's stream again (it reconnected): the old one ends
                old.queue.put(None)
            conn = Conn(cid, client, hold)
            conn.queue.put(("init", {"epoch": self.epoch, "update": self.doc.get_update(),
                                     "sv": self.doc.get_state(), "state": None,
                                     "aware": [c.aware for c in self.conns.values() if c.aware]}))
            self.conns[cid], self.idle_since = conn, None
            self._restate()
            return conn

    def leave(self, conn: Conn) -> None:
        with self.lock:
            if self.conns.get(conn.id) is not conn:
                return
            del self.conns[conn.id]
            self._send("left", {"client": conn.client})
            self._restate()
            if not self.conns:
                self.idle_since = time.time()

    def edit(self, cid: str, update: bytes) -> dict:
        with self.lock:
            self._from_page = True
            try:
                self.doc.apply_update(update)
            finally:
                self._from_page = False
            self._send("update", {"update": update}, but=cid)
            self._restate()
            return self.state()

    def aware(self, cid: str, update: bytes) -> None:
        with self.lock:
            conn = self.conns.get(cid)
            if conn is None:
                raise DocError("the file is no longer open here. Open it again.")
            conn.aware = update
            self._send("aware", {"update": update}, but=cid)

    def check(self) -> None:
        """Take in the file's change on disk, if it has one."""
        with self.lock:
            try:
                sig = _signature(os.stat(self.path))
            except FileNotFoundError:
                if not self.missing:
                    self.missing = True
                    self._restate()
                return
            if sig == self.sig and not self.missing:
                return
            try:
                text, sig = read(self.path)
            except _Changing:
                return                              # being written: the next look
            except (DocError, OSError) as exc:      # no longer text, or too large: kept as it was here
                self.sig, self.error = sig, str(exc)
                self._restate()
                return
            self.missing, self.error, self.sig = False, "", sig
            if text == self.disk:
                return self._restate()
            mine = str(self.text)
            ours = [c for c in self.conflicts.values() if c.agent is None]     # the disk's (not an actor's put)
            hold = self._hold()
            asking = hold == "ask"                  # every line guarded: each change asked about
            guard = [(-1, len(mine.splitlines(True)) + 1)] if asking else \
                [] if hold == "never" else self._lines(mine, self.zone)
            merged, found, _ = merge(self.disk, mine, text, guard,
                                     self._lines(mine, [(c.start, c.end) for c in ours]), theirs_wins=hold == "never")
            if merged != mine:
                before = self.doc.get_state()
                change(self.text, merged)
                self._send("update", {"update": self.doc.get_update(before), "disk": True})
            raw = merged.encode("utf-8")
            for start, end, was, theirs, zone in found:
                b0 = len(merged[:start].encode("utf-8"))
                b1 = b0 + len(merged[start:end].encode("utf-8"))
                since = time.time()
                for old in [c for c in self.conflicts.values() if c.agent is None]:   # the same lines' conflict
                    if old.start <= b1 and b0 <= old.end:                           # before: this one in its place
                        since = min(since, old.since)
                        del self.conflicts[old.id]
                c = Conflict(b0, b1, was, theirs, zone and not asking, since, asked=asking)
                if raw[b0:b1].decode("utf-8") != theirs:
                    self.conflicts[c.id] = c
            self.disk, self.changed = text, time.time()
            self._restate()

    def settle(self, conflict: str, take: str, text: Optional[str] = None, theirs: Optional[str] = None,
               mine: Optional[str] = None) -> dict:
        """A conflict settled: the panels' lines kept (`mine`), the file's in their place (`theirs`), or the file's
        after them (`both`) -- or `text`, which a panel made of the file's lines in its box, in their place (`edited`;
        `theirs` and `mine`: the file's lines and the panels' it began from, as `settling` says)."""
        with self.lock:
            c = self.settling(conflict, take, text, theirs, mine)
            raw = str(self.text).encode("utf-8")
            here = raw[c.start:c.end].decode("utf-8", "replace")
            if _put_by(c, why="approve") and take in ("theirs", "both") and here != c.base:
                raise DocError("these lines changed since it was proposed. Reject it or edit it in its box.")
            # what the file on disk has here now: the file's lines, where it asked; else the document's
            before = (raw[:c.start] + c.theirs.encode("utf-8") + raw[c.end:]).decode("utf-8") if c.asked \
                else raw.decode("utf-8")
            del self.conflicts[c.id]
            self.take(c, take, text)
            if c.asked or _put_by(c):               # the lines it settles as, written to the file
                self._put_disk(before, str(self.text))
            self._restate()
            return self.state()

    def settling(self, conflict: str, take: str, text: Optional[str] = None, theirs: Optional[str] = None,
                 mine: Optional[str] = None) -> Conflict:
        """The conflict `take` may settle. Edited (`text`), only if the file's lines are still those the panel began
        from (`theirs`) -- not changed again on disk, or by its actor, meanwhile -- and the panels' lines too (`mine`):
        else the panel is to look again, not to put its lines over what it did not see."""
        if take not in TAKES:
            raise DocError(f"take {take!r}: {', '.join(TAKES)}")
        c = self.conflicts.get(conflict)
        if c is None:
            raise DocError("that conflict is settled already")
        if take == "edited":
            if not isinstance(text, str):
                raise DocError("edited: the lines, please")
            if theirs is not None and theirs != c.theirs:
                raise DocError("the proposed lines changed since you started editing. Check them again.")
            if mine is not None and mine != str(self.text).encode("utf-8")[c.start:c.end].decode("utf-8", "replace"):
                raise DocError("your lines changed since you started editing. Check them again.")
        return c

    def _replace(self, c: Conflict, text: str) -> None:
        """`c`'s lines in the document made `text` -- sent to every panel -- the other conflicts where they were (one
        at either edge is not this one's to grow)."""
        start, end, n = c.start, c.end, len(text.encode("utf-8"))
        others = {o.id: (o.start, o.end) for o in self.conflicts.values() if o is not c}
        before = self.doc.get_state()
        if end > start:
            del self.text[start:end]
        if text:
            self.text.insert(start, text)
        c.start, c.end, shift = start, start + n, n - (end - start)
        for o in self.conflicts.values():
            if o.id in others:
                a, b = others[o.id]
                o.start, o.end = (a, b) if b <= start else (a + shift, b + shift) if a >= end else (o.start, o.end)
        self._send("update", {"update": self.doc.get_update(before)})

    def take(self, c: Conflict, take: str, text: Optional[str] = None) -> None:
        """What settling `c` puts in the document: nothing (`mine`), its lines in place of the panels' (`theirs`), or
        after them (`both`), or `text` in place of the panels' (`edited`: the panels' lines now, the conflict zone's)
        -- sent to every panel."""
        if take == "edited":
            self._unzone(c.start, c.end)
            self._replace(c, text or "")
            self.zone.append([c.start, c.end])
            self._join_zone()
            return
        if take == "mine":
            return
        before = self.doc.get_state()
        if take == "theirs":
            if c.end > c.start:
                del self.text[c.start:c.end]
            if c.theirs:
                self.text.insert(c.start, c.theirs)
        elif c.theirs:
            mine = str(self.text).encode("utf-8")[c.start:c.end]
            self.text.insert(c.end, ("\n" if mine and not mine.endswith(b"\n") else "") + c.theirs)
        self._send("update", {"update": self.doc.get_update(before)})

    def view(self, channel: Optional[str] = None) -> str:
        """The text as the actor `channel` would have it: its proposals (Room.put's) in, each in place of its lines."""
        with self.lock:
            raw = str(self.text).encode("utf-8")
            out, at = [], 0
            if channel:
                for c in sorted((c for c in self.conflicts.values() if _put_by(c, channel, "approve")),
                                key=lambda c: c.start):
                    if c.start < at:                # (they never overlap: one actor's are made together)
                        continue
                    out += [raw[at:c.start], c.theirs.encode("utf-8")]
                    at = c.end
            return b"".join(out + [raw[at:]]).decode("utf-8")

    def put(self, seen: str, wanted: str, by: dict, how: str) -> dict:
        """An actor's change, `wanted` -- the whole text as it wants it -- made of `seen` (what it read: `view`,
        its proposals in, for "propose"), put in as `how` says (PUTS; module doc). Where the text changed meanwhile, its
        change is merged onto it; where they meet, refused. `by`: who it is, as the app says ({gatherer, channel, ...}),
        kept on what is held. -> {landed: lines changed, held: [conflict ids], proposed: [ids], state}."""
        if how not in PUTS:
            raise DocError(f"how {how!r}: {', '.join(PUTS)}")
        if not isinstance(by, dict) or not by.get("channel"):
            raise DocError("who is changing it? (by: {channel, ...})")
        channel = by["channel"]
        with self.lock:
            self.check()                            # the file's own change first
            now = self.view(channel) if how == "propose" else str(self.text)
            if now != seen:
                wanted, found, _ = merge(seen, now, wanted)
                if found:
                    raise DocError("the file changed where you are changing it, since you read it: read it again")
            doc = str(self.text)
            if how == "propose":
                return self._propose(doc, wanted, by)
            lines, want = doc.splitlines(True), wanted.splitlines(True)
            guard = self._lines(doc, self.zone)
            held_at = self._lines(doc, [(c.start, c.end) for c in self.conflicts.values()])
            out: List[str] = []
            spots: List[tuple] = []                 # (landed?, start line, end line in out, base, theirs)
            at = 0
            for tag, i1, i2, j1, j2 in _opcodes(lines, want):
                if tag == "equal":
                    continue
                out += lines[at:i1]
                base, new = lines[i1:i2], want[j1:j2]
                if _guarded(i1, i2, guard) or _meets(i1, i2, held_at):     # lines the panels are editing: theirs
                    spots.append((False, len(out), len(out) + len(base), "".join(base), "".join(new)))
                    out += base
                else:
                    spots.append((True, len(out), len(out) + len(new), "".join(base), "".join(new)))
                    out += new
                at = i2
            out += lines[at:]
            landed = "".join(out)
            starts = [0]
            for line in out:
                starts.append(starts[-1] + len(line.encode("utf-8")))
            if landed != doc:
                before = self.doc.get_state()
                change(self.text, landed)
                self._send("update", {"update": self.doc.get_update(before), "by": channel})
            self.marks = [m for m in self.marks if (m[2], m[3]) != (by.get("gatherer"), channel)]
            held = []
            for ok, a, b, base, theirs in spots:
                if ok:
                    if b > a:                       # what it put in, in its hue
                        self.marks.append([starts[a], starts[b], by.get("gatherer"), channel])
                    continue
                c = Conflict(starts[a], starts[b], base, theirs, True, agent={**by, "put": True, "why": "zone"})
                self.conflicts[c.id] = c
                held.append(c.id)
            if landed != doc:
                self._put_disk(doc, landed)
            self._restate()
            return {"landed": sum(1 for s in spots if s[0]), "held": held, "proposed": [], "state": self.state()}

    def _propose(self, doc: str, wanted: str, by: dict) -> dict:
        """`wanted`, the actor's text, as its proposals: each change from the document, its lines whole -- in place of
        those it had (one alike to one before keeps its id)."""
        channel = by["channel"]
        old = {(c.base, c.theirs, c.start): c for c in self.conflicts.values() if _put_by(c, channel, "approve")}
        lines, want = doc.splitlines(True), wanted.splitlines(True)
        starts = [0]
        for line in lines:
            starts.append(starts[-1] + len(line.encode("utf-8")))
        made = []
        for tag, i1, i2, j1, j2 in _opcodes(lines, want):
            if tag == "equal":
                continue
            base, theirs = "".join(lines[i1:i2]), "".join(want[j1:j2])
            was = old.pop((base, theirs, starts[i1]), None)
            made.append(was or Conflict(starts[i1], starts[i2], base, theirs, agent={**by, "put": True,
                                                                                     "why": "approve"}))
        for c in old.values():
            del self.conflicts[c.id]
        for c in made:
            self.conflicts[c.id] = c
        self._restate()
        return {"landed": 0, "held": [], "proposed": [c.id for c in made], "state": self.state()}

    def _put_disk(self, before: str, after: str) -> bool:
        """The change from `before` to `after` (the document's) written to the file, onto what it has -- the lines
        the panels typed and did not save left out. False, nothing written, where the change meets those: the next
        save writes it."""
        for _ in range(3):
            merged, found, _ = merge(before, self.disk, after)
            if found:
                return False
            if merged == self.disk:
                return True
            sig = self._write(merged)
            if sig is not None:
                self.disk, self.sig, self.missing = merged, sig, False
                return True
            self.check()                            # changed on disk meanwhile: taken in, and again
        return False

    def save(self) -> dict:
        with self.lock:
            shown = set(self.conflicts)
            for _ in range(3):
                self.check()                        # the file's own change first, merged in
                if set(self.conflicts) - shown:     # where it was edited here too: shown, not saved over
                    raise DocError("The file changed on disk in lines edited here. Resolve the conflicts, then save.")
                text = str(self.text)
                sig = self._write(text)
                if sig is not None:
                    break
            else:
                raise DocError("the file keeps changing on disk. Try saving again in a moment.")
            self.disk, self.sig = text, sig
            for c in [c for c in self.conflicts.values() if c.agent is None]:
                del self.conflicts[c.id]            # those shown: settled as the lines kept here (an actor's put wait)
            self.missing, self.error, self.saved = False, "", time.time()
            self._restate()
            return self.state()

    def _write(self, text: str) -> Optional[tuple]:
        """`text` written in place of the file; None, and nothing written, if the file changed since it was last
        looked at."""
        try:
            mode = stat.S_IMODE(os.stat(self.path).st_mode)
        except FileNotFoundError:
            mode = 0o644
        fd, temp = tempfile.mkstemp(prefix="." + os.path.basename(self.path) + ".", suffix=TEMP,
                                    dir=os.path.dirname(self.path))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(text.encode("utf-8"))
            os.chmod(temp, mode)
            try:
                now = _signature(os.stat(self.path))
            except FileNotFoundError:
                now = None
            if now != (None if self.missing else self.sig):
                os.unlink(temp)
                return None
            os.replace(temp, self.path)
        except BaseException:
            if os.path.exists(temp):
                os.unlink(temp)
            raise
        return _signature(os.stat(self.path))


# -------------------------------------------------------------------------------------------- a panel's stream


def frame(name: str, value: dict) -> Tuple[dict, Optional[bytes]]:
    """An event of a room's, as its panel's stream sends it (module doc): head {name, value}, the Yjs bytes of its
    `update` the frame's data -- an init's state vector and the other panels' cursors in its value, in base64."""
    value = dict(value or {})
    data = value.pop("update", None)
    if isinstance(value.get("sv"), (bytes, bytearray)):
        value["sv"] = b64(bytes(value["sv"]))
    if isinstance(value.get("aware"), list):
        value["aware"] = [b64(bytes(a)) for a in value["aware"]]
    return {"name": name, "value": value}, (bytes(data) if data is not None else None)


class Opened:
    """A panel's stream of a file it opened (LiveDocs.open): each event of the room for it, as a frame (head, data),
    until another stream of the same panel takes its place, or it is closed (`close`: the panel gone, its stream
    cancelled) -- then it leaves the room (its cursor gone from the others')."""

    def __init__(self, room: Room, conn: Conn):
        self.room, self.conn = room, conn
        self._closed = threading.Event()
        self._lock = threading.Lock()

    def __iter__(self):
        try:
            while not self._closed.is_set():
                try:
                    item = self.conn.queue.get(timeout=GONE_CHECK)
                except queue.Empty:
                    continue
                if item is None:
                    return
                yield frame(*item)
        finally:
            self.close()

    def close(self) -> None:
        with self._lock:
            if self._closed.is_set():
                return
            self._closed.set()
        try:
            self.room.leave(self.conn)
        finally:
            self.conn.queue.put(None)


# -------------------------------------------------------------------------------------------- every file open


class LiveDocs:
    """Every file open for editing in the app's backend, each looked at on disk every POLL seconds while it is open
    (module doc) -- the looks a thread of their own while any file is open. Each method raises DocError for what it
    refuses: the file is not text, is too large, is not under its root, is not open, has changed meanwhile, ..."""

    def __init__(self, poll: Optional[float] = None):
        self.rooms: Dict[str, Room] = {}
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.poll = POLL if poll is None else poll
        self.thread: Optional[threading.Thread] = None

    def _room(self, path: str, root: str, create: bool = False) -> Room:
        real = resolve(path, root)
        with self.lock:
            room = self.rooms.get(real)
            if room is None:
                if not create:
                    raise DocError(f"{path} is not open. Open it again.")
                for _ in range(5):
                    try:
                        room = self.rooms[real] = Room(real)
                        break
                    except _Changing:
                        time.sleep(0.05)
                else:
                    raise DocError(f"{path} keeps changing on disk. Try opening it again in a moment.")
                self._watching()
        return room

    # -- the panels'

    def join(self, path: str, root: str, cid: str, client: int, hold: str = "zone") -> Tuple[Room, Conn]:
        if not cid:
            raise DocError("a connection id, please")
        room = self._room(path, root, create=True)
        return room, room.join(cid, client, hold)

    def open(self, path: str, root: str, cid: str, client: int, hold: str = "zone") -> Opened:
        """The file opened by the panel `cid` (its Yjs client id `client`, its hold `hold`): its stream (Opened)."""
        return Opened(*self.join(path, root, cid, client, hold))

    def leave_seat(self, cid: str) -> None:
        """The panel `cid` gone: each file it had open left, its stream of it ended."""
        with self.lock:
            rooms = list(self.rooms.values())
        for room in rooms:
            conn = room.conns.get(cid)
            if conn is not None:
                try:
                    room.leave(conn)
                finally:
                    conn.queue.put(None)

    def hold(self, path: str, root: str, cid: str, how: str) -> dict:
        return self._room(path, root).hold(cid, how)

    def state(self, path: str, root: str) -> dict:
        room = self._room(path, root)
        with room.lock:
            return room.state()

    def view(self, path: str, root: str, channel: Optional[str] = None) -> str:
        return self._room(path, root, create=True).view(channel)

    def put(self, path: str, root: str, seen: str, wanted: str, by: dict, how: str) -> dict:
        return self._room(path, root, create=True).put(seen, wanted, by, how)

    def edit(self, path: str, root: str, cid: str, update: bytes) -> dict:
        return self._room(path, root).edit(cid, update)

    def aware(self, path: str, root: str, cid: str, update: bytes) -> None:
        self._room(path, root).aware(cid, update)

    def save(self, path: str, root: str) -> dict:
        return self._room(path, root).save()

    def settle(self, path: str, root: str, conflict: str, take: str, text: Optional[str] = None,
               theirs: Optional[str] = None, mine: Optional[str] = None) -> dict:
        return self._room(path, root).settle(conflict, take, text, theirs, mine)

    def clear_zone(self, path: str, root: str) -> dict:
        return self._room(path, root).clear_zone()

    # -- a folder's listing

    def _proposed(self, path: str, folder: bool) -> int:
        """How many actors' proposals wait in the file `path` (a real path) -- or, a folder, in the files under it --
        open by a panel or not."""
        top = path.rstrip("/") + "/"
        return sum(_put_by(c, why="approve") for p, room in list(self.rooms.items())
                   if (p.startswith(top) if folder else p == path) for c in list(room.conflicts.values()))

    def listed(self, got: dict, directory: str, root: str,
               writers: Callable[[List[str], float], Dict[str, List[dict]]], since: Optional[float] = None) -> dict:
        """Galaxia's listing of the directory (`got`: docs.listing's), each entry with what the rooms say of it: how
        many panels have it open (`pages`), whether it has changes no one saved (`dirty`), its conflicts with the file
        on disk (`conflicts`), how many actors' proposals wait in it, open by a panel or not (`proposed`: a folder's, in
        the files in it), and the actors whose changes to it wait for the reader (`waiting`: [{gatherer, channel}]; a
        folder's, of the files in it, all the way down). `writers(dirs, since)`: who changed what in the folders
        (Galaxia's docs.writers), asked only where a conflict with the disk is to be credited."""
        real = resolve(directory, root)
        entries = got.get("entries") or []
        for e in entries:
            if not isinstance(e, dict) or not isinstance(e.get("name"), str):
                continue
            path = os.path.join(real, e["name"])
            room = self.rooms.get(os.path.realpath(path) if os.path.islink(path) else path)
            e["pages"] = len(room.conns) if room else 0
            e["dirty"] = bool(room and room.dirty)
            e["conflicts"] = sum(c.agent is None for c in list(room.conflicts.values())) if room else 0
            e["proposed"] = self._proposed(os.path.realpath(path), bool(e.get("dir")))
        top = real.rstrip("/") + "/"
        credited = any(c.agent is None for p, room in list(self.rooms.items()) if p.startswith(top)
                       for c in list(room.conflicts.values()))
        changed: Dict[str, List[dict]] = {}
        if credited:
            try:
                changed = writers([real, os.path.abspath(directory)], time.time() - RECENT if since is None else since)
            except Exception:                       # noqa: BLE001 - no one to credit: the actors' changes not known
                changed = {}
        waiting = self._waiting(real, changed if isinstance(changed, dict) else {})
        for e in entries:
            if isinstance(e, dict) and isinstance(e.get("name"), str):
                e["waiting"] = [{"gatherer": g, "channel": c} for g, c in sorted(waiting.get(e["name"], set()))]
        return got

    def _waiting(self, real: str, changed: Dict[str, List[dict]]) -> Dict[str, set]:
        """By entry of the directory `real`: the actors (gatherer, channel) with a change to a file open here (it, or
        one in it) that waits for the reader -- put in through the app and not taken in yet (a proposal, or lines the
        panels are editing: Room.put); or one to lines the panels changed too, a conflict not settled: every actor whose
        change to the file (`changed`: `writers`, by its path from `real`) is recorded from the conflict's start on."""
        top, out = real.rstrip("/") + "/", {}
        for path, room in list(self.rooms.items()):
            if not path.startswith(top):
                continue
            rel = path[len(top):]
            for c in list(room.conflicts.values()):
                if c.agent is not None:
                    whose = [(c.agent.get("gatherer"), c.agent.get("channel"))]
                else:
                    whose = [(w.get("gatherer"), w.get("channel")) for w in changed.get(rel) or []
                             if isinstance(w, dict) and float(w.get("at") or 0) >= c.since - CREDIT]
                out.setdefault(rel.split("/")[0], set()).update(k for k in whose if k[0] and k[1])
        return out

    # -- the looks

    def _watching(self) -> None:
        """The looks' thread, started if none runs (with self.lock held: a file just opened)."""
        if self.thread is None and not self.stop.is_set():
            self.thread = threading.Thread(target=self._watch, name="galaxia-fileedit-live-docs", daemon=True)
            self.thread.start()

    def _watch(self) -> None:
        while not self.stop.wait(self.poll):
            self.look()
            with self.lock:
                if not self.rooms:                  # every file closed: no looks until the next is opened
                    self.thread = None
                    return

    def look(self) -> None:
        """Each open file looked at: its change on disk taken in; with no panel left, its conflict zone cleared, and the
        file closed if nothing in it is unsaved, and no actor's change put in through the app waits in it."""
        for real, room in list(self.rooms.items()):
            try:
                room.check()
            except Exception:                       # noqa: BLE001 - the next look; the panel keeps what it has
                pass
            with self.lock, room.lock:
                idle = None if room.idle_since is None else time.time() - room.idle_since
                if idle is not None and idle > ZONE_GRACE and room.zone:
                    room.zone = []                  # its panels closed it
                held = any(_put_by(c) for c in room.conflicts.values())   # an actor's, waiting for the panels
                if idle is not None and not room.dirty and not held and idle > LINGER:
                    self.rooms.pop(real, None)

    def close(self) -> None:
        """No more looks -- one under way ended first (STOP_WAIT at most) -- and every panel's stream ended."""
        self.stop.set()
        thread = self.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(STOP_WAIT)
        for room in list(self.rooms.values()):
            for conn in list(room.conns.values()):
                conn.queue.put(None)
