"""FileEdit: the backend of an app that edits a folder's files live (the package's doc) -- each text file shared with
every panel of the app that has it open and with the file on disk, in live documents of the backend's own (livedocs.py:
LiveDocs, one per process, `FileEdit.live`), any other file shown. An app's `setup(galaxia)` makes one,
`FileEdit(galaxia, called=...)`, which registers its handlers on the object -- its instances opened and closed, its
panels gone, its agents' file tools, the guard on their own edit tools, and its panel's requests, a route each -- and
then registers its own beside them: its other tools, its other routes (a path of its own), `takes_over`. Its manifest
asks `docs` (Galaxia's: the folders' listings, a file's kind, Go to file's list, a new file, an actor's changes to a
file and who changed what -- the live documents are not Galaxia's) and `edit_guard`, for the guard; `context`, for its
agents told the mode and what the user chose; its tools are those of FILE_TOOLS it names (`tools`, each <app>_<tool>),
and its events `<app>.mode` and `<app>.on_disk`.

Its panel's requests, each a route (`galaxia.requests`), answered as JSON -- a refusal as the platform answers one,
{error: kind, message} with its status:

    edit/list, about, raw/<path...>, files, choose, reveal, create  the folders (Galaxia's listing, each entry with what
                                                                    the live documents say of it: LiveDocs.listed), a
                                                                    file's kind (or that it is a folder) and bytes, Go
                                                                    to file's list, the system's dialogs, a new file
    edit/home                                                       the home folder (a path shown with ~), and the
                                                                    system's Open dialog (`choose`, as edit/list says)
    edit/open                                                       a file opened live by the panel: its stream, as
                                                                    frames (Response.stream: livedocs.py's module doc)
                                                                    -- the panel a seat of its own (Request.panel)
    edit/opened                                                     a file the panel has open live, or closed: which
                                                                    instance has which file open (`pages`), by the
                                                                    panel's id (Request.panel); a panel gone, its files
                                                                    forgotten and left (panels.on_close)
    edit/update, save, hold, aware, settle, settle_all, zone/clear  a file open live: the panel's keys as it goes (the
                                                                    last of them one request, which outlives it), saved;
                                                                    how it takes the file's changes on disk, its cursor;
                                                                    a change held settled -- its agent told
    edit/state, view                                                a file open live: its state, as its streams send it;
                                                                    its text as the panels have it (`channel`: with that
                                                                    actor's proposals in)
    edit/text, put                                                  a file open plain: its text and version, and saved
                                                                    -- refused (409, "conflict") if it changed on disk
                                                                    since
    edit/proposals                                                  the files with agents' proposals waiting, open
                                                                    or not (the listing's `proposed`, folder by folder)
    mode                                                            its mode: GET it, POST {mode}
    on_disk                                                         how it takes changes on disk: GET it, POST {on_disk}
    files/changes                                                   an actor's changes to the file open (Galaxia's)

and, for any page of the app's origin, no instance named, the panel's code (the package's doc):

    fileedit/<path...>                                              a file of PANEL (Response.file_at): the panel's
                                                                    /api/fileedit/<path...>

A file open live is the backend's: one room per real path (LiveDocs), shared by every instance and panel of the app.
A panel opens it over its own stream (`edit/open`, the panel kit's `galaxia.stream`), each panel an editor of the file
of its own (its seat: Request.panel), and sends its edits, its cursor and how it holds the file's changes on disk by
its requests (`edit/update`, `edit/aware`, `edit/hold`); it tells the backend it has the file open (`edit/opened`),
which keeps which instance has which file open -- for its agents' tools, the guard, and the mode -- until the panel
closes it, or goes (panels.on_close: its files forgotten, and left).

Each instance is on a folder (its own), started with an actor of its own, as the Browser and DocWriter are.

An app may edit its files plain instead (its panel's `plain` part, panel/plain.js's: the Files app): a file read, edited
in the page alone, and saved whole -- no live document, no mode, no conflict zone; a save over a file changed on disk
since it was read is refused, for the reader to reload it or keep theirs (`edit/put`, `force`). Its agents then have
only <app>_open (tools=("open",)), and no guard (guard=False).

Its agents change files with its tools, not their own. A file's MODE is that of the app's instances whose folder holds
it -- open there or not -- and of those that have it open: the strictest of them. In review and handsoff, Claude Code's
Edit and Write on any such file are refused (`guard`, Galaxia's edit_guard), pointing at <app>_edit; in live, on a file
open in one. A file in no instance's folder, and open in none, is read and written on disk:

    live        the change lands at once and is written to the file -- shown in the agent's hue where the file is
                open, and what meets the lines the user is editing (the conflict zone) held for them, in a box
                (LiveDocs.put "live"); a file open nowhere, written on disk
    review      each change a proposal, the user accepting or rejecting it when they choose -- the file on disk as it
                was until they accept (LiveDocs.put "propose"), open or not: a file not open is opened for it by the
                live documents, and stays open while its proposals wait (the tree counts them, and the header, for the
                files not shown); the agent does not wait for them: it carries on, reading the file with its proposals
                in, and is told what they chose when they do. A new file is made at once: there is nothing to propose
                a change to
    handsoff    refused: the user is editing in that folder, the agent to ask them first

The mode is only of what its agents change through its tools. Whatever else changes the file on disk -- a shell
command, another harness's edit tool, a sync (Dropbox's, Overleaf's), a co-author -- is taken as the instance's ON_DISK
says, whatever the mode, the strictest of the panels with the file open counting (edit/open's and edit/hold's `hold`:
the backend tells its panels, which hold their files so):

    zone        merged in, but for the lines the user is editing (the conflict zone): held for them, in a box (the
                default)
    ask         each change asked about, not merged in: Reject puts the user's lines back on the file
    never       merged in, the conflict zone too; lines the user changed differently, and did not save, take the file's

The agent that made a change held is told what the user chose (here.agents.tell, `_told_settled`); one attached to an
instance that has used its file tools, when its mode changes (another learns it from its tools' answers, or the guard,
when it next changes a file: a message to an agent that never started would list it as one with a conversation).

    <app>.mode             {mode, by}: the instance's mode (live until one is set)
    <app>.on_disk          {on_disk, by}: how the instance takes the files' changes on disk (zone until one is set)

Of Galaxia, galaxia_app and galaxia_interface only; the live documents need pycrdt."""

import base64
import functools
import mimetypes
import os
import tempfile
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple

from galaxia_app.app import STATUS, Caller, Here, Request, Response, ToolResult
from galaxia_interface.errors import GalaxiaError, Invalid, NotFound

from . import chooser, livedocs
from .livedocs import DocError, LiveDocs

USER = ""                # `by` of what the user did, in the panel
MODES = ("live", "review", "handsoff")      # strictest last
MODE_SAID = {"live": "Live", "review": "Review", "handsoff": "Hands off"}
ON_DISK = ("never", "zone", "ask")          # how changes on disk are taken (the live documents' holds), strictest last
READ_LINES = 2000                           # the most lines <app>_read gives at once
MAX_WRITE = 2_000_000                       # the largest file its tools write
TOLD_TEXT = 1500                            # the most characters of lines the user wrote in that an agent is told
RAW_HEADERS = {"cache-control": "no-cache", "x-content-type-options": "nosniff", "content-security-policy": "sandbox"}
FILE_TOOLS = ("read", "edit", "write", "open")
#: The panel's code (the package's doc), served by the route PANEL_ROUTE: the panel's /api/fileedit/<path...>.
PANEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "panel")
PANEL_ROUTE = "fileedit"
#: What a file of the panel is served as, where Python's mimetypes says otherwise or nothing (pdf.js's modules, its
#: fonts and maps).
PANEL_TYPES = {".mjs": "text/javascript; charset=utf-8", ".js": "text/javascript; charset=utf-8",
               ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".json": "application/json",
               ".ftl": "text/plain; charset=utf-8", ".bcmap": "application/octet-stream",
               ".pfb": "application/octet-stream", ".ttf": "font/ttf", ".woff2": "font/woff2", ".svg": "image/svg+xml",
               ".gif": "image/gif", ".wasm": "application/wasm"}


class Changed(GalaxiaError):
    """A file open plain, saved over a change made on disk since the page read it: refused (409), the page to reload it
    or keep its own (`force`)."""
    kind = "conflict"


def resolve(path: str, root: str) -> str:
    """`path`, with its links followed, if it is under `root` (likewise): what the panel may read or save (as the
    live documents' own check). Invalid: not so."""
    try:
        return livedocs.resolve(path, root)
    except DocError as exc:
        raise Invalid(str(exc)) from None


class Docs:
    """The files as FileEdit has them, for one instance (`FileEdit.docs(here)`): the calls it made of Galaxia's
    `here.docs` before its live documents were its own, by the same names -- Galaxia's for the folders and the actors
    (`listing`, filled in with what the live documents say of each entry; `about`, `files`, `create`, `changes`,
    `writers`), the backend's own live documents (LiveDocs) for a file open live (`open`, `edit`, `aware`, `hold`,
    `state`, `view`, `put`, `save`, `settle`, `clear_zone`). Each refusal a GalaxiaError: a live document's, Invalid
    (its words), as Galaxia's were."""

    def __init__(self, live: LiveDocs, here: Here):
        self.live, self.here = live, here

    @staticmethod
    def _call(f, *args):
        try:
            return f(*args)
        except DocError as exc:
            raise Invalid(str(exc)) from None
        except OSError as exc:
            raise Invalid(f"{exc.filename}: {exc.strerror or exc}" if exc.filename else str(exc)) from None

    # -- Galaxia's: the folders, and the actors

    def listing(self, directory: str, root: str, since: Optional[float] = None) -> dict:
        got = self.here.docs.listing(directory, root, since)
        return self._call(self.live.listed, got, directory, root, self.writers, since)

    def about(self, path: str, root: str) -> dict:
        return self.here.docs.about(path, root)

    def files(self, directory: str, root: str) -> dict:
        return self.here.docs.files(directory, root)

    def create(self, path: str, root: str, folder: bool = False) -> dict:
        return self.here.docs.create(path, root, folder=folder)

    def changes(self, channel: str, path: str, since: float, cwd: Optional[str] = None) -> dict:
        return self.here.docs.changes(channel, path, since, cwd=cwd)

    def writers(self, directories: List[str], since: float) -> Dict[str, List[dict]]:
        return self.here.docs.writers(directories, since)

    # -- its own: a file open live

    def open(self, path: str, root: str, seat: str, client: int, hold: str = "zone") -> livedocs.Opened:
        return self._call(self.live.open, path, root, seat, client, hold)

    def edit(self, path: str, root: str, update: bytes, seat: str = "") -> dict:
        return self._call(self.live.edit, path, root, seat, update)

    def aware(self, path: str, root: str, seat: str, update: bytes) -> None:
        self._call(self.live.aware, path, root, seat, update)

    def hold(self, path: str, root: str, seat: str, how: str) -> dict:
        return self._call(self.live.hold, path, root, seat, how)

    def state(self, path: str, root: str) -> dict:
        return self._call(self.live.state, path, root)

    def view(self, path: str, root: str, channel: Optional[str] = None) -> str:
        return self._call(self.live.view, path, root, channel)

    def put(self, path: str, root: str, seen: str, wanted: str, by: dict, how: str) -> dict:
        return self._call(self.live.put, path, root, seen, wanted, by, how)

    def save(self, path: str, root: str) -> dict:
        return self._call(self.live.save, path, root)

    def settle(self, path: str, root: str, conflict: str, take: str, text: Optional[str] = None,
               theirs: Optional[str] = None, mine: Optional[str] = None) -> dict:
        return self._call(self.live.settle, path, root, conflict, take, text, theirs, mine)

    def clear_zone(self, path: str, root: str) -> dict:
        return self._call(self.live.clear_zone, path, root)


def panel_file_at(rel: str) -> Response:
    """The file of the panel's code (PANEL) at `rel`, as its route answers it: served by Galaxia from disk, under the
    package's folder (an app built on FileEdit asks `docs`, so it may serve a file under a root it names). NotFound:
    none there, or a path out of it."""
    full = os.path.realpath(os.path.join(PANEL, rel.strip("/")))
    if os.path.commonpath([full, os.path.realpath(PANEL)]) != os.path.realpath(PANEL) or not os.path.isfile(full):
        raise NotFound(f"{rel}: no such file of the editor's panel")
    kind = PANEL_TYPES.get(os.path.splitext(full)[1].lower()) or mimetypes.guess_type(full)[0] \
        or "application/octet-stream"
    return Response.file_at(full, kind, root=os.path.realpath(PANEL))


def _b64(text) -> bytes:
    try:
        return base64.b64decode(str(text or ""), validate=True)
    except ValueError:
        raise Invalid("an update in base64, please") from None


def _opt(body: dict, key: str) -> Optional[str]:
    return body[key] if isinstance(body.get(key), str) else None


def _obj(body: Any) -> dict:
    """A request's JSON body, an object (Invalid: anything else)."""
    if not isinstance(body, dict):
        raise Invalid("a JSON object, please")
    return body


def _bound(here: Optional[Here]) -> Here:
    """The instance a request is for (NotFound: it names none)."""
    if here is None:
        raise NotFound("which one? (its gatherer and instance)")
    return here


def _seat(request: Request) -> str:
    """The panel a request on a file open live comes from: its seat in the file's room (Request.panel). Invalid: it
    names none (the panel's connection not open)."""
    if not request.panel:
        raise Invalid("which panel? its request names none (the panel's connection is not open)")
    return request.panel


def _on_this_machine(request: Request) -> bool:
    """Whether the page asking is on the dashboard's own machine (the dashboard's `_here`): the system's dialogs open
    on that machine's screen, so only for such a page."""
    return request.query.get("_here") == "1"


def _since(query: Dict[str, str], default: Optional[float]) -> Optional[float]:
    try:
        return float(query["since"]) if query.get("since") else default
    except ValueError:
        raise Invalid("since: seconds, please") from None


class FileEdit:
    """An app's file editing, registered on its `galaxia` object (module doc). `called`: what its agents are told it
    is -- "the user's <called>" ("Files app", "LaTeX editor"); `tools`: the file tools its manifest names (all of
    FILE_TOOLS, or ("open",) for an app editing plain); `guard`: whether its agents' own edit tools are refused on a file
    of its folders, or open in it, as the mode says (its manifest asking `edit_guard`); `live`: its live documents (a
    LiveDocs of its own, by default: one per backend process, as an app makes one FileEdit) -- `docs(here)` the files
    as it has them, for an app's own code (Docs: the live documents, and Galaxia's `here.docs` for the rest)."""

    def __init__(self, galaxia: Any, called: str = "editor", tools: Sequence[str] = FILE_TOOLS, guard: bool = True,
                 live: Optional[LiveDocs] = None):
        self.galaxia, self.called, self.tools = galaxia, called, tuple(tools)
        self.live = live if live is not None else LiveDocs()
        self.name = galaxia.app                                  # its tools <name>_<tool>, its events <name>.mode, ...
        self.lock = threading.Lock()
        self.modes: Dict[str, str] = {}                          # instance id -> its mode, as its events say
        self.on_disks: Dict[str, str] = {}                       # instance id -> how it takes changes on disk, likewise
        self.used: set = set()                                   # the agents that used its file tools (channels)
        self.pages: Dict[str, Dict[str, Tuple[str, str]]] = {}   # a file open (real path) -> {page: (instance id, root)}
        galaxia.instances.on_open(self.opened)
        galaxia.instances.on_close(self.closed)
        galaxia.panels.on_close(self.panel_closed)
        for t in self.tools:
            galaxia.tools.handle(t, functools.partial(self._call, t))
        if guard:
            galaxia.edits.guard(self.guard)
        self._routes(galaxia.requests)

    def tool(self, t: str) -> str:
        return f"{self.name}_{t}"

    def docs(self, here: Here) -> Docs:
        """The files as it has them, for the instance `here` (Docs): its live documents, and Galaxia's for the rest."""
        return Docs(self.live, here)

    def close(self) -> None:
        """Its live documents closed: no more looks at the open files, and every panel's stream of one ended."""
        self.live.close()

    # -- its instances

    def opened(self, here: Here, args: dict) -> dict:
        """An instance on a folder: the one it shows first (its title, the folder's name)."""
        folder = here.instance.folder or ""
        if not os.path.isdir(folder):
            raise Invalid(f"no directory {folder or '(none)'}: the {self.called} shows a folder")
        return {"title": os.path.basename(folder.rstrip("/")) or folder}

    def closed(self, here: Here) -> None:
        """An instance closed: the files its pages had open, forgotten."""
        iid = here.instance.id
        with self.lock:
            for real in list(self.pages):
                got = {p: v for p, v in self.pages[real].items() if v[0] != iid}
                if got:
                    self.pages[real] = got
                else:
                    del self.pages[real]
            self.modes.pop(iid, None)
            self.on_disks.pop(iid, None)

    def panel_closed(self, here: Here, panel: str) -> None:
        """A panel gone (closed, reloaded, its page left): the files it had open, forgotten -- and left, its streams of
        them ended, as a page leaving did (its cursor gone from the others')."""
        with self.lock:
            for real in list(self.pages):
                self.pages[real].pop(panel, None)
                if not self.pages[real]:
                    del self.pages[real]
        if panel:
            self.live.leave_seat(panel)

    # -- its panel's requests

    def _routes(self, requests: Any) -> None:
        """Its panel's requests (module doc), a route each."""
        get, post = requests.get, requests.post

        @get(PANEL_ROUTE + "/<path...>")            # the panel's code (PANEL), for any page of the app's origin
        def panel_file(here, query, path):
            return panel_file_at(path)

        @get("edit/home")                           # the home folder: a path shown with ~ (it is the host's machine's);
        def home(here, query, request):             # the system's Open dialog, as edit/list says it
            return {"home": os.path.expanduser("~"), "choose": chooser.name() if _on_this_machine(request) else None}

        @post("edit/choose")
        def choose(here, body, request):
            if not _on_this_machine(request):
                raise chooser.ChooseError("The dialog would open on the dashboard's machine, not this one")
            b = _obj(body)
            return {"path": chooser.choose(str(b.get("what") or ""), str(b.get("start") or ""))}

        @get("edit/list")
        def listing(here, query, request):
            choose = chooser.name() if _on_this_machine(request) else None
            try:
                got = self.docs(_bound(here)).listing(query.get("dir", ""), query.get("root", ""), _since(query, None))
            except GalaxiaError as exc:             # a folder that cannot be listed can still be left by the dialog
                return Response.json({"error": exc.kind, "message": str(exc), "choose": choose},
                                     STATUS.get(exc.kind, 500))
            return {**got, "choose": choose}

        @get("edit/text")                           # a file open plain: its text and version (`have`: unchanged, no text)
        def text(here, query):
            _bound(here)
            real = resolve(query.get("path", ""), query.get("root", ""))
            got = _version(real)
            if got is None:
                return {"version": None, "missing": True}
            if query.get("have") == got:
                return {"version": got, "same": True}
            return {"version": got, "text": _read_file(real)}

        @get("edit/about")                          # a folder: said so, for the panel to show it in the tree
        def about(here, query, request):
            docs = self.docs(_bound(here))
            real = resolve(query.get("path", ""), query.get("root", ""))
            if os.path.isdir(real):
                return {"path": query.get("path", ""), "real": real, "kind": "folder"}
            return {**docs.about(query.get("path", ""), query.get("root", "")),
                    "reveal": chooser.shower() if _on_this_machine(request) else None}

        @get("edit/raw/<path...>")
        def raw(here, query, path):
            """The bytes of the file, as Galaxia's `about` says to serve them -- by its path, so what it names
            beside it (a page's images) is found beside it: inline (an image, a PDF for pdf.js, a video, in ranges),
            or (download) to be saved; served by Galaxia from disk. Sandboxed: a page or an SVG opened here runs
            nothing that reaches the dashboard or the panel."""
            root = query.get("root") or "/"
            got = self.docs(_bound(here)).about("/" + path.lstrip("/"), root)
            return Response.file_at(got["real"], got["type"], got["name"], bool(query.get("download")), RAW_HEADERS,
                                    root=root)

        @get("edit/files")
        def files(here, query):
            return self.docs(_bound(here)).files(query.get("dir", ""), query.get("root", ""))

        @get("edit/open")                           # a file opened live by the panel: its stream (livedocs.py's doc)
        def open_live(here, query, request):
            docs = self.docs(_bound(here))
            if not request.panel:                   # (the panel's connection not open: its stream opened again later)
                return Response.error("gone", "which panel? its request names none (the panel's connection is not "
                                              "open)", 410)
            try:
                client = int(float(query.get("client") or 0))
            except ValueError:
                raise Invalid("client: the document's Yjs client id, a number") from None
            try:
                opened = docs.open(query.get("path", ""), query.get("root", ""), request.panel, client,
                                   query.get("hold") or "zone")
            except GalaxiaError as exc:             # not opened: said on the stream, which ends (its `failed`)
                return Response.stream([livedocs.frame("failed", {"error": str(exc)})])
            return Response.stream(opened)

        @post("edit/opened")                        # a file the panel has open live, or closed (`open` false)
        def opened(here, body, request):
            return self._opened(_bound(here), _obj(body), request.panel)

        @get("edit/state")                          # a file open live: its state, as its streams send it
        def state(here, query):
            return self.docs(_bound(here)).state(query.get("path", ""), query.get("root", ""))

        @get("edit/view")                           # a file's text as the panels have it (`channel`: with that actor's
        def view(here, query):                      # proposals in) -- opened for it, if no panel has it open
            return {"text": self.docs(_bound(here)).view(query.get("path", ""), query.get("root", ""),
                                                         query.get("channel") or None)}

        @post("edit/update")                        # the panel's keys, a burst at a time -- the last of them, as it
        def update(here, body, request):            # goes, with (`save`) the save: one request
            docs, b = self.docs(_bound(here)), _obj(body)
            p, root = str(b.get("path") or ""), str(b.get("root") or "")
            state = docs.edit(p, root, _b64(b.get("update")), request.panel or "")
            return docs.save(p, root) if b.get("save") else state

        @post("edit/save")
        def save(here, body):
            b = _obj(body)
            return self.docs(_bound(here)).save(str(b.get("path") or ""), str(b.get("root") or ""))

        @post("edit/hold")                          # how the panel takes the file's changes on disk from now
        def hold(here, body, request):
            b = _obj(body)
            return self.docs(_bound(here)).hold(str(b.get("path") or ""), str(b.get("root") or ""),
                                                _seat(request), str(b.get("how") or ""))

        @post("edit/aware")                         # the panel's cursor (a y-protocols awareness update, in base64)
        def aware(here, body, request):
            b = _obj(body)
            self.docs(_bound(here)).aware(str(b.get("path") or ""), str(b.get("root") or ""), _seat(request),
                                          _b64(b.get("update")))
            return {}

        @post("edit/put")                           # a file open plain, saved whole: not over a change made since
        def put(here, body):
            _bound(here)
            b = _obj(body)
            try:
                return _put(resolve(str(b.get("path") or ""), str(b.get("root") or "")), b)
            except Changed as exc:
                return Response.error(exc.kind, str(exc), 409)

        @post("edit/zone/clear")
        def clear_zone(here, body):
            b = _obj(body)
            return self.docs(_bound(here)).clear_zone(str(b.get("path") or ""), str(b.get("root") or ""))

        @post("edit/create")
        def create(here, body):
            b = _obj(body)
            return self.docs(_bound(here)).create(str(b.get("path") or ""), str(b.get("root") or ""),
                                                  folder=bool(b.get("dir")))

        @post("edit/reveal")
        def reveal(here, body, request):
            _bound(here)
            b = _obj(body)
            if not _on_this_machine(request):
                raise chooser.ChooseError("It would open on the dashboard's machine, not this one")
            chooser.reveal(resolve(str(b.get("path") or ""), str(b.get("root") or "")))
            return {}

        @post("edit/settle")                        # a conflict settled
        def settle(here, body):
            return self._settle(_bound(here), _obj(body), every=False)

        @post("edit/settle_all")                    # every change of one actor's held in the file
        def settle_all(here, body):
            return self._settle(_bound(here), _obj(body), every=True)

        @get("edit/proposals")                      # the files with agents' proposals waiting, open or not
        def proposals(here, query):
            return {"files": self._proposals(_bound(here), query.get("root", ""))}

        @get("mode")
        def mode(here, query):
            return {"mode": self.mode(_bound(here)), "modes": list(MODES)}

        @post("mode")
        def set_mode(here, body):
            self.set_mode(_bound(here), str(_obj(body).get("mode") or ""))
            return {"mode": self.mode(here), "modes": list(MODES)}

        @get("on_disk")
        def on_disk(here, query):
            return {"on_disk": self.on_disk(_bound(here)), "choices": list(ON_DISK)}

        @post("on_disk")
        def set_on_disk(here, body):
            self.set_on_disk(_bound(here), str(_obj(body).get("on_disk") or ""))
            return {"on_disk": self.on_disk(here), "choices": list(ON_DISK)}

        @get("files/changes")
        def changes(here, query):
            since = _since(query, 0.0)
            return self.docs(_bound(here)).changes(query.get("channel", ""), query.get("path", ""), since,
                                                   cwd=query.get("cwd", "") or None)

    def _opened(self, here: Here, b: dict, panel: Optional[str] = None) -> dict:
        """The panel has the file open live, or (`open` false) no longer: kept, for its agents' tools, the guard and the
        mode (`pages`) -- by the panel its request came from (`panel`: Request.panel). A request that names none (the
        panel's connection not open as it asked) is refused: the panel tells it again once it is."""
        page = str(panel or "")
        if not page:
            raise Invalid("which panel? its request names none (the panel's connection is not open)")
        root = str(b.get("root") or "")
        real = resolve(str(b.get("path") or ""), root)
        with self.lock:
            if b.get("open", True):
                self.pages.setdefault(real, {})[page] = (here.instance.id, root)
            else:
                got = self.pages.get(real, {})
                got.pop(page, None)
                if not got:
                    self.pages.pop(real, None)
        return {"on_disk": self.on_disk(here)}

    # -- its mode

    def mode(self, here: Here) -> str:
        """The instance's mode, as its events say (live until one is set)."""
        iid = here.instance.id
        with self.lock:
            if iid in self.modes:
                return self.modes[iid]
        got = here.events.read([f"{self.name}.mode"], limit=5000)
        mode = next((e["payload"].get("mode") for e in reversed(got) if (e["payload"] or {}).get("mode") in MODES),
                    "live")
        with self.lock:                             # (one set meanwhile, while its events were read: that one)
            return self.modes.setdefault(iid, mode)

    def set_mode(self, here: Here, mode: str, by: str = USER) -> None:
        """The instance's mode, set: kept as its event, its panels and its agents told."""
        if mode not in MODES:
            raise Invalid(f"mode {mode!r}: {', '.join(MODES)}")
        if mode == self.mode(here):
            return
        with self.lock:
            self.modes[here.instance.id] = mode
        here.events.insert([{"type": f"{self.name}.mode", "payload": {"mode": mode, "by": by}}])
        try:
            here.panels.tell({"mode": mode})
        except GalaxiaError:
            pass
        edit, write, read = self.tool("edit"), self.tool("write"), self.tool("read")
        said = {"live": f"Live: your edits to files in its folder ({edit}, {write}) land at once, and are written to "
                        f"the file -- shown to the user as they land where they have it open; one to lines the user "
                        f"is editing is held for them to settle.",
                "review": f"Review: your edits to files in its folder, open there or not ({edit}, {write}), are "
                          f"proposals the user accepts or rejects in their own time -- propose and carry on with your "
                          f"task, without waiting for them. The file on disk changes only when they accept; {read} "
                          f"shows your proposals in, so your next edits build on them.",
                "handsoff": f"Hands off: do not change files in its folder; ask the user first ({edit} and {write} "
                            f"refuse them)."}[mode]
        for channel in here.agents.attached():
            if channel not in self.used:
                continue
            try:
                here.agents.tell(f"The user set the {self.called} to {said}", channel=channel, author="the user")
            except GalaxiaError:
                pass

    # -- how it takes changes on disk

    def on_disk(self, here: Here) -> str:
        """How the instance takes its files' changes on disk (ON_DISK), as its events say ("zone" until one is set)."""
        iid = here.instance.id
        with self.lock:
            if iid in self.on_disks:
                return self.on_disks[iid]
        got = here.events.read([f"{self.name}.on_disk"], limit=5000)
        how = next((e["payload"].get("on_disk") for e in reversed(got)
                    if (e["payload"] or {}).get("on_disk") in ON_DISK), "zone")
        with self.lock:                             # (one set meanwhile, while its events were read: that one)
            return self.on_disks.setdefault(iid, how)

    def set_on_disk(self, here: Here, how: str, by: str = USER) -> None:
        """How the instance takes changes on disk, set: kept as its event, its panels told -- each holds the files it
        has open so (docs.hold)."""
        if how not in ON_DISK:
            raise Invalid(f"on_disk {how!r}: {', '.join(ON_DISK)}")
        if how == self.on_disk(here):
            return
        with self.lock:
            self.on_disks[here.instance.id] = how
        here.events.insert([{"type": f"{self.name}.on_disk", "payload": {"on_disk": how, "by": by}}])
        try:
            here.panels.tell({"on_disk": how})
        except GalaxiaError:
            pass

    def _open_in(self, real: str) -> List[Tuple[Here, str]]:
        """The instances that have the file open now, each with the folder its page opened it under: as their panels
        said (`edit/opened`), of those with a panel open still."""
        with self.lock:
            got = list(self.pages.get(real, {}).values())
        if not got:
            return []
        insts = {i["id"]: i for i in self.galaxia.instances.list()}
        out, seen = [], set()
        for iid, root in got:
            if iid in seen or iid not in insts:
                continue
            here = self.galaxia.at(insts[iid])
            try:
                if here.panels.count() == 0:        # its panels gone without saying so
                    continue
            except GalaxiaError:
                continue
            seen.add(iid)
            out.append((here, root))
        return out

    def _covering(self, real: str) -> List[Here]:
        """The app's open instances whose folder holds the file, open there or not."""
        out = []
        for i in self.galaxia.instances.list():
            here = self.galaxia.at(i)
            top = os.path.realpath(here.instance.folder) if here.instance.folder else ""
            if top and (real == top or real.startswith(top.rstrip("/") + "/")):
                out.append(here)
        return out

    def file_mode(self, real: str) -> Optional[str]:
        """How an agent's change to the file lands: the strictest mode of the instances that have it open or whose
        folder holds it; None, none (its tools write the file on disk)."""
        return self._where(real)[0]

    # -- its agents' own edit tools, on a file in its folder or open in it

    def guard(self, here: Here, path: str, caller: Caller) -> Optional[str]:
        real = os.path.realpath(os.path.expanduser(path or ""))
        mode, _, shown = self._where(real)
        if mode is None or (mode == "live" and not shown):
            return None                             # its own tools: the file on disk, as theirs would
        where = self._said_where(shown)
        if mode == "handsoff":
            return f"{path} is {where}, set to Hands off: do not change it; ask the user first."
        return (f"{path} is {where}: change it with {self.tool('edit')} (or "
                f"{self.tool('write')} for the whole file) instead, so your change goes through it"
                + (" -- shown to the user as it lands." if mode == "live" else
                   " -- it is set to Review: your change is a proposal the user reviews in their own time, and you "
                   "carry on meanwhile."))

    # -- its tools

    def _call(self, tool: str, here: Here, args: dict, caller: Caller) -> ToolResult:
        if caller.channel:
            self.used.add(caller.channel)
        try:
            return getattr(self, f"_tool_{tool}")(here, args, caller)
        except GalaxiaError as exc:
            return ToolResult.error(str(exc))

    def _path(self, here: Here, args: dict, caller: Caller) -> str:
        """The tool's file: absolute, or from the agent's folder (else the instance's); its links followed. Never from
        the process's own folder, the app's installed files: a relative path with neither folder is refused."""
        p = str(args.get("path") or args.get("file_path") or "").strip()
        if not p:
            raise Invalid("which file? (path)")
        p = os.path.expanduser(p)
        if not os.path.isabs(p):
            base = caller.folder or here.instance.folder
            if not base:
                raise Invalid(f"{p}: a relative path, and no folder to take it from: give the file's absolute path")
            p = os.path.join(base, p)
        return os.path.realpath(p)

    def _where(self, real: str) -> Tuple[Optional[str], Optional[str], bool]:
        """(mode, root, shown) of the file: the strictest mode of the instances that have it open and of those whose
        folder holds it, the folder it is opened under (a page's, else the instance's), and whether a page has it
        open -- (None, None, False): none."""
        got = [(self.mode(h), root) for h, root in self._open_in(real)]
        shown = bool(got)
        got += [(self.mode(h), os.path.realpath(h.instance.folder)) for h in self._covering(real)]
        if not got:
            return None, None, False
        return max((m for m, _ in got), key=MODES.index), got[0][1], shown

    def _said_where(self, shown: bool) -> str:
        """Where a file is, as its agents are told: open in the user's app, or in its folder."""
        return f"open in the user's {self.called}" if shown else f"in the folder of the user's {self.called}"

    def _shared_open(self, here: Here, real: str, root: str) -> bool:
        """Whether its live documents have the file open now (a panel has it, or proposals wait in it)."""
        try:
            self.docs(here).state(real, root)
        except GalaxiaError:
            return False
        return True

    def _proposals(self, here: Here, root: str) -> List[dict]:
        """The files under `root` with agents' proposals waiting, open or not: [{path, n}], by path -- found folder by
        folder, through the listing's `proposed` (a folder's: in the files in it), into the folders with some."""
        out, dirs = [], [root]
        while dirs:
            folder = dirs.pop()
            try:
                got = self.docs(here).listing(folder, root)
            except GalaxiaError:
                continue
            for e in got.get("entries") or []:
                n = int(e.get("proposed") or 0)
                if n:
                    p = os.path.join(folder, e["name"])
                    if e.get("dir"):
                        dirs.append(p)
                    else:
                        out.append({"path": p, "n": n})
        return sorted(out, key=lambda f: f["path"])

    def _tool_read(self, here: Here, args: dict, caller: Caller) -> ToolResult:
        real = self._path(here, args, caller)
        mode, root, shown = self._where(real)
        note = ""
        if mode is not None and not shown and (mode != "review" or not self._shared_open(here, real, root)):
            text = _read_file(real)                 # open nowhere, and no proposal waiting in it: as on disk
        elif mode is not None:
            docs = self.docs(here)
            text = docs.view(real, root, channel=caller.channel if mode == "review" else None)
            mine = sum(1 for c in docs.state(real, root)["conflicts"] if self._held_by(c, caller.channel))
            where = self._said_where(shown)
            note = (f"{where[0].upper()}{where[1:]} ({MODE_SAID[mode]}): "
                    + ("as it is there, with what they typed and have not saved" if shown else "as it is on disk")
                    + (f"; your {mine} change{'s' if mine != 1 else ''} waiting for them shown in"
                       if mine and mode == "review" else
                       f"; {mine} change{'s' if mine != 1 else ''} of yours held for them, not in"
                       if mine else "") + ".")
        else:
            text = _read_file(real)
        lines = text.splitlines()
        try:
            start = max(int(args.get("offset") or 1), 1)
            n = max(int(args.get("limit") or READ_LINES), 1)
        except (TypeError, ValueError):
            raise Invalid("offset and limit: line numbers") from None
        shown = lines[start - 1:start - 1 + n]
        body = "\n".join(f"{k:>6}\t{line}" for k, line in enumerate(shown, start))
        more = len(lines) - (start - 1 + len(shown))
        tail = f"\n({more} more lines: offset {start + len(shown)})" if more > 0 else ""
        return ToolResult.text((note + "\n" if note else "") + (body or "(empty)") + tail)

    def _tool_edit(self, here: Here, args: dict, caller: Caller) -> ToolResult:
        real = self._path(here, args, caller)
        old, new = args.get("old_string"), args.get("new_string")
        if not isinstance(old, str) or not isinstance(new, str):
            raise Invalid("old_string and new_string, please")
        if old == new:
            raise Invalid("old_string and new_string are the same: nothing to change")
        every = bool(args.get("replace_all"))

        def edited(text: str) -> str:
            if not old:
                raise Invalid(f"old_string is empty: to write a whole file, {self.tool('write')}")
            n = text.count(old)
            if n == 0:
                raise Invalid(f"old_string is not in {real}" + (f" as it is in the {self.called}: read it again"
                                                                if self._where(real)[2] else ""))
            if n > 1 and not every:
                raise Invalid(f"old_string is in {real} {n} times: give more of the lines around it to say which, "
                              f"or replace_all")
            return text.replace(old, new) if every else text.replace(old, new, 1)
        return self._change(here, real, edited, caller)

    def _tool_write(self, here: Here, args: dict, caller: Caller) -> ToolResult:
        real = self._path(here, args, caller)
        content = args.get("content")
        if not isinstance(content, str):
            raise Invalid("content, please: the whole file")
        return self._change(here, real, lambda text: content, caller, create=True)

    def _change(self, here: Here, real: str, edited, caller: Caller, create: bool = False) -> ToolResult:
        """An agent's change to the file -- `edited(text)`, the whole of it as the agent wants it -- as its mode says
        (module doc)."""
        mode, root, shown = self._where(real)
        if mode == "handsoff":
            raise Invalid(f"{real} is {self._said_where(shown)}, set to Hands off: they are editing there. Ask them "
                          f"first.")
        exists = os.path.isfile(real)
        if mode is None or (mode == "live" and not shown) or (not exists and not shown):   # on disk: open nowhere,
            if not exists and not create:                                                  # or a new file
                raise Invalid(f"{real}: no such file ({self.tool('write')} makes one)")
            text = _read_file(real) if exists else ""
            wanted = edited(text)
            if len(wanted.encode("utf-8")) > MAX_WRITE:
                raise Invalid(f"too large: the most it writes is {MAX_WRITE} bytes")
            _write_file(real, wanted)
            if mode == "review":                    # a new file: nothing in it to propose a change to
                return ToolResult.text(f"Made {real}: a new file, so it is made at once, though the user's "
                                       f"{self.called} is set to Review. Tell the user you made it.")
            return ToolResult.text(f"{'Wrote' if exists else 'Made'} {real}: the user doesn't have it open, so it is "
                                   f"written on disk.")
        how = "propose" if mode == "review" else "live"
        docs = self.docs(here)
        seen = docs.view(real, root, channel=caller.channel if how == "propose" else None)
        wanted = edited(seen)
        if len(wanted.encode("utf-8")) > MAX_WRITE:
            raise Invalid(f"too large: the most it writes is {MAX_WRITE} bytes")
        by = {"gatherer": caller.gatherer, "channel": caller.channel, "via": self.name, "instance": here.instance.id}
        got = docs.put(real, root, seen, wanted, by, how)
        if how == "propose":
            n = len(got["proposed"])
            return ToolResult.text(
                f"Proposed: {real} is {self._said_where(shown)}, set to Review, so your change is a proposal "
                f"there ({n} of yours in this file now). Do not wait for the user: carry on with your task. They "
                f"review proposals in their own time, and you are told what they choose when they do. Your next edits "
                f"build on it ({self.tool('read')} shows the file with your proposals in); until they accept, the "
                f"file on disk is without it, so a test or build you run sees it as it was.")
        said = f"Edited {real}: it is open in the user's {self.called}, where your change shows as it lands"
        if got["landed"]:
            said += ", and it is written to the file"
        if got["held"]:
            k = len(got["held"])
            said += (f". {k} of your changes touch lines the user is editing: held for them to settle, not in the "
                     f"file yet. You will be told what they choose")
        return ToolResult.text(said + ".")

    def _tool_open(self, here: Here, args: dict, caller: Caller) -> ToolResult:
        real = self._path(here, args, caller)
        if not os.path.exists(real):
            raise Invalid(f"{real}: no such file or folder")
        try:
            line = 0 if os.path.isdir(real) else int(args.get("line") or 0)     # a folder: shown in the tree
        except (TypeError, ValueError):
            raise Invalid("line: a line number") from None
        if here.panels.count() == 0:
            raise Invalid(f"the user's {self.called} is not open now: say where to look instead")
        here.panels.tell({"show": {"path": real, "line": line}})
        return ToolResult.text(f"Shown in the user's {self.called}: {real}" + (f", line {line}" if line else "") + ".")

    # -- a change held, settled by the user: its agent told

    def _settle(self, here: Here, b: dict, every: bool) -> dict:
        """A conflict settled (edit/settle) -- or (`every`) every change of one actor's held in the file
        (edit/settle_all: {take: theirs or mine, channel}) -- the agent whose changes they were told what the user
        chose."""
        docs = self.docs(here)
        p, root = str(b.get("path") or ""), str(b.get("root") or "")
        held = {c["id"]: c for c in docs.state(p, root)["conflicts"]}
        if not every:
            ids = [str(b.get("conflict") or "")]
        else:
            channel = _opt(b, "channel")
            ids = [c["id"] for c in held.values() if self._held_by(c, channel) and (c["agent"] or {}).get("why") == "approve"]
        take, state, done, failed = str(b.get("take") or ""), None, [], ""
        for cid in ids:
            try:
                state = docs.settle(p, root, cid, take, text=_opt(b, "text"), theirs=_opt(b, "theirs"),
                                    mine=_opt(b, "mine"))
                done.append(cid)
            except GalaxiaError as exc:
                if not every:
                    raise
                failed = str(exc)                   # (one changed since: the rest still settled)
        if state is None:
            state = docs.state(p, root)
        if failed:
            state = {**state, "error": failed}
        real = os.path.realpath(p)
        for cid in done:
            c = held.get(cid)
            if c is not None and self._held_by(c, None):
                self._told_settled(real, c, take, _opt(b, "text"))
        return state

    def _held_by(self, c: dict, channel: Optional[str]) -> bool:
        """Whether a conflict of the file's state is an actor's change put in through this app -- that actor's."""
        a = c.get("agent") or {}
        if not a.get("put"):
            return False
        return a.get("via") == self.name and (channel is None or a.get("channel") == channel)

    def _told_settled(self, real: str, c: dict, take: str, text: Optional[str]) -> None:
        """The agent whose change `c` was told what the user chose -- through the instance it made it in, if it is
        still attached to it, else any of this app's it is attached to."""
        a = c["agent"] or {}
        channel = a.get("channel")
        found = []
        for i in self.galaxia.instances.list():
            here = self.galaxia.at(i)
            try:
                if channel in here.agents.attached():
                    found.append(here)
            except GalaxiaError:
                continue
        got = next((h for h in found if h.instance.id == a.get("instance")), None) or (found[0] if found else None)
        if got is None:
            return
        what = "proposed" if a.get("why") == "approve" else "made to lines they were editing"
        lines = (c.get("theirs") or "").strip("\n").splitlines()
        first = lines[0][:80] if lines else "(a deletion)"
        said = {"theirs": "accepted", "mine": "rejected",
                "both": "kept both their lines and yours, yours after theirs, for", "edited": "edited, then accepted"}
        msg = f"The user {said.get(take, take)} the change you {what} in {real} (\"{first}\"...)."
        if take == "edited" and text is not None:
            msg += f" It reads now:\n{text[:TOLD_TEXT]}"
        if take == "mine":
            msg += " The file keeps its lines there."
        try:
            got.agents.tell(msg, channel=channel, author="the user")
        except GalaxiaError:
            pass


def _version(real: str) -> Optional[str]:
    """What a file is now, to tell a change on disk by: its modification time (ns) and size; None, no such file."""
    try:
        st = os.stat(real)
    except OSError:
        return None
    if not os.path.isfile(real):
        raise Invalid(f"{real} is a folder")
    return f"{st.st_mtime_ns}-{st.st_size}"


def _put(real: str, b: dict) -> dict:
    """A file open plain, saved: `text` written in place of it, unless it changed on disk since the page read it
    (`base`, its version then; none: it was not there) -- refused then (Changed), the page to reload it or keep its own
    (`force`)."""
    text = b.get("text")
    if not isinstance(text, str):
        raise Invalid("text, please: the whole file")
    if len(text.encode("utf-8")) > MAX_WRITE:
        raise Invalid(f"too large: the most it writes is {MAX_WRITE} bytes")
    now = _version(real)
    if not b.get("force") and now != (b.get("base") or None):
        raise Changed("changed on disk since you opened it")
    _write_file(real, text)
    return {"version": _version(real)}


def _read_file(real: str) -> str:
    try:
        with open(real, "rb") as fh:
            raw = fh.read(MAX_WRITE + 1)
    except FileNotFoundError:
        raise Invalid(f"{real}: no such file") from None
    except IsADirectoryError:
        raise Invalid(f"{real} is a folder") from None
    except OSError as exc:
        raise Invalid(f"{real}: {exc.strerror or exc}") from None
    if len(raw) > MAX_WRITE:
        raise Invalid(f"{real} is too large to read here ({MAX_WRITE} bytes at most)")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Invalid(f"{real} is not UTF-8 text") from None


def _write_file(real: str, text: str) -> None:
    """`text` written in place of the file (whoever reads it meanwhile reads all of the old or all of the new), its
    mode kept; the folders above it made."""
    folder = os.path.dirname(real)
    os.makedirs(folder, exist_ok=True)
    try:
        mode = os.stat(real).st_mode & 0o7777
    except FileNotFoundError:
        mode = 0o644
    fd, temp = tempfile.mkstemp(prefix="." + os.path.basename(real) + ".", suffix=".ag-edit", dir=folder)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(text.encode("utf-8"))
        os.chmod(temp, mode)
        os.replace(temp, real)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise
