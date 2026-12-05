# galaxia-fileedit

The file editor [Galaxia](https://github.com/galaxia-hq/Galaxia)'s Files app and LaTeX editor are built on: a folder's
files, each text file edited live -- the user, the actors and the file on disk together, in live documents the app's
own backend holds -- and any other file shown (an image, a PDF, a sound, a video). Its agents' file tools
(`<app>_read`, `_edit`, `_write`, `_open`), the guard on their own edit tools, the mode (Live, Review, Hands off) and
how changes on disk are taken come with it.

A library, not an app: the Python package `galaxia_fileedit`, with its panel's code inside it.

```
galaxia_fileedit/      the package: FileEdit (backend.py), the live documents (livedocs.py), the system's dialogs
                       (chooser.py)
  panel/               its panel's code, package data: ES modules (start.js, editor.js, plain.js, ...), stylesheets,
                       vendor/editor.js (CodeMirror 6 and Yjs, bundled), pdfjs/ (pdf.js's viewer, for a PDF it shows)
panel-src/             what vendor/editor.js is built from (build.mjs)
tests/                 its Python tests, and its test app Filer (tests/filer/: FileEdit alone)
e2e/                   its browser tests, on Filer
```

## Use

An app's pyproject names it at a tag (`galaxia_app` is not a dependency: Galaxia gives an app its own copy):

```toml
[project]
dependencies = ["galaxia-fileedit @ git+https://github.com/galaxia-hq/galaxia-fileedit@v0.2.1"]
```

Galaxia installs an app with dependencies into an environment of its own, so the library is fetched as the app is,
with the same access to GitHub -- and its own dependency, pycrdt, from PyPI. Its manifest asks `docs` (and
`edit_guard`, for the guard; `context`, for its agents told the mode), names the tools of FileEdit's it has, and
declares the events `<app>.mode` and `<app>.on_disk`.

### The live documents

Each text file open live is one Yjs document (pycrdt) the app's backend holds -- one per file, shared by every
instance and panel of the app (`galaxia_fileedit.livedocs`, the rules Galaxia's platform held them by before 0.2.0):
the user's panels each an editor of it, and the file on disk one more, what is written to it merged in around what was
typed and not saved; the conflict zone, conflicts, and an agent's change put in live or proposed, as the mode says. A
panel opens a file over a stream from its backend (`edit/open`, a Response.stream of frames: the panel kit's
`galaxia.stream`) and sends its edits, cursor and hold to it (`edit/update`, `edit/aware`, `edit/hold`); a panel gone
(`panels.on_close`) leaves the files it had open.

Of Galaxia's shared files (`docs`) the library asks only what is not a live document: a folder's listing (each entry
filled in with what the live documents say of it), a file's kind, Go to file's list, a new file or folder, an actor's
changes to a file (`docs.changes`) and who changed what (`docs.writers`). An app's own code reads a file as its panels
have it through FileEdit (`FileEdit.docs(here).view(path, root)`), not Galaxia's `here.docs`, which no longer holds
them.

Its backend makes a FileEdit in its `setup`:

```python
from galaxia_fileedit import FileEdit

def setup(galaxia):
    FileEdit(galaxia, called="Files app",     # "the user's Files app", as its agents are told
             tools=("open",), guard=False)    # its files edited plain (the panel's `plain` part): no live tools, no guard
```

FileEdit registers its panel's requests (`edit/...`), its agents' tools, the guard, the mode -- and the route that
serves its panel's code, `fileedit/<path...>`, from the installed package (`Response.file_at` under its folder,
`galaxia_fileedit.PANEL`). So the app's panel loads it from the app's own origin, at `/api/fileedit/`:

```html
<link rel="stylesheet" href="/_galaxia/kit.css">
<link rel="stylesheet" href="/api/fileedit/panel.css">
<link rel="stylesheet" href="/api/fileedit/editor.css">
...
<script src="/_galaxia/kit.js"></script>
<script src="/_galaxia/galaxia.js"></script>
<script type="module">
import { edAdd } from "/api/fileedit/editor.js";
import { edPlain } from "/api/fileedit/plain.js";
import { edStart } from "/api/fileedit/start.js";
edAdd({ plain: edPlain });                    // the app's own parts, then the panel started
edStart();
</script>
```

Galaxia's panel lint follows those imports into the installed package when told where it is:

```sh
python -m galaxia.testing.lint_panels --served "/api/fileedit/=$(python -c 'import galaxia_fileedit; print(galaxia_fileedit.PANEL)')"
```

## Develop

A venv with Galaxia and this library installed (Python 3.11 or newer), and the browser tests' Node packages (Node 22,
pnpm through corepack):

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ../Galaxia                       # a checkout of Galaxia
(cd ../Galaxia && node build.mjs)               # its platform's page, which the tests serve
pip install -e .
corepack pnpm install --frozen-lockfile
corepack pnpm exec playwright install chromium firefox webkit
```

An app being changed with it installs it from here instead of its tag: `pip install -e ../galaxia-fileedit` in the
app's venv (pycrdt with it).

`vendor/editor.js` is built from `panel-src/` (CodeMirror, Yjs and their languages at the versions its lockfile pins,
and Galaxia's highlighter, taken from a Galaxia checkout so an actor's changes are coloured as Galaxia's Chat colours
them):

```sh
cd panel-src && npm ci && GALAXIA=../../Galaxia npm run build
```

## Test

With the venv active:

```sh
python -m unittest discover -s tests                                          # its Python tests
python -m galaxia_app.conformance --app tests/filer -- python -m filer.backend   # its test app against the protocol
python -m galaxia.testing.lint_panels --app tests/filer \
  --served /api/fileedit/=galaxia_fileedit/panel --modules galaxia_fileedit/panel   # its panel, linted
corepack pnpm e2e                                                             # its browser tests: Chromium, Firefox, WebKit
```

`corepack pnpm e2e --project=firefox` runs one engine; `GALAXIA_E2E_PORT` sets the test dashboard's port.

## Release

A version is a tag, `v<version>` (pyproject.toml's `version`, and `galaxia_fileedit.__version__`): the apps built on it
pin one, and move to the next by changing their pin.

## CI

`.github/workflows/tests.yml` runs all of these on each pull request, push to `main` and tag (and by hand, against a
Galaxia branch if given). Galaxia's repository is private, so CI checks it out with a deploy key:

1. `ssh-keygen -t ed25519 -N "" -C galaxia-fileedit-ci -f galaxia_deploy_key`
2. In galaxia-hq/Galaxia, Settings > Deploy keys: add `galaxia_deploy_key.pub`, read-only.
3. Here, Settings > Secrets and variables > Actions: a secret `GALAXIA_DEPLOY_KEY` holding `galaxia_deploy_key` (the
   private key). Then delete both files.

Without the secret, a run says so in a notice and runs no tests.

This repository is private too: an app's CI that installs it needs a deploy key of this repository's (the app's
README says how).
