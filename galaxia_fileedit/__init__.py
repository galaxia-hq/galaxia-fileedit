"""galaxia_fileedit: a folder's files, each text file edited live -- the user, the actors and the file on disk
together, as Galaxia shares them (`galaxia.docs`) -- and any other file shown, for a Galaxia app built on it (the Files
app, the LaTeX editor). A library, not an app: an app's backend makes a FileEdit, its panel imports the panel's modules.

    backend.py    FileEdit: what an app's setup(galaxia) makes, `FileEdit(galaxia, called=...)`, registering on the
                  object its panel's requests (edit/..., mode, on_disk, files/changes: a route each), its mode, its
                  agents' file tools (<app>_read, _edit, _write, _open), the guard on their own edit tools, and the
                  route its panel's code is served by (fileedit/<path...>) -- the app registering its own beside them
    chooser.py    the system's Open dialog and file manager, on the dashboard's machine
    panel/        the panel's code (PANEL): ES modules -- page.js, editor*.js, recent.js, plain.js, start.js, which the
                  app's own module, its panel's entry, imports -- editor.css, panel.css, vendor/editor.js (CodeMirror
                  and Yjs, built by panel-src/ in this library's repository) and pdfjs/, pdf.js's viewer, for a PDF it
                  shows

Its panel's code is served by the app's own backend, from its own origin: FileEdit registers the route
`fileedit/<path...>`, answered with the file of PANEL it names (Response.file_at), so a panel loads it at
/api/fileedit/... (its backend's requests: Galaxia's panel kit). The app's module gives its own parts to edAdd
(editor.js), then starts the panel (start.js's edStart), which connects it (`Galaxia.connect()`):

    <link rel="stylesheet" href="/api/fileedit/panel.css">
    <link rel="stylesheet" href="/api/fileedit/editor.css">
    ...
    import { edStart } from "/api/fileedit/start.js";

It imports only galaxia_app and galaxia_interface of Galaxia, which an app is given (it does not depend on them: an
app's environment has Galaxia's copies, the ones it speaks with). Standard library only, as they are."""

from . import chooser  # noqa: F401
from .backend import FILE_TOOLS, MODES, ON_DISK, PANEL, USER, Changed, FileEdit, resolve  # noqa: F401

__version__ = "0.1.0"

__all__ = ["FileEdit", "Changed", "MODES", "ON_DISK", "USER", "FILE_TOOLS", "PANEL", "resolve", "chooser",
           "__version__"]
