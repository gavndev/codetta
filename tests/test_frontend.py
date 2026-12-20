"""The page's JavaScript modules fit together: every import points at a real module and a
name it really exports. (A browser stops the whole page on a broken import.)"""
import re
from pathlib import Path

STATIC = Path(__file__).parent.parent / "src" / "codetta" / "web" / "static"
MODULES = [STATIC / "app.js", *sorted((STATIC / "js").glob("*.js"))]
IMPORT = re.compile(r'^import \{([^}]*)\} from "(\./[^"]+)";', re.MULTILINE)
EXPORT = re.compile(r"^export (?:async )?(?:function\*? |class |const |let |var )([A-Za-z_$][\w$]*)", re.MULTILINE)
EXPORT_PATTERN = re.compile(r"^export (?:const|let|var) \{([^}]*)\}", re.MULTILINE)


def exports_of(path: Path) -> set[str]:
    text = path.read_text("utf-8")
    names = set(EXPORT.findall(text))
    # `export const a = 1, b = 2;` and `export const { a, b } = ...`
    for m in re.finditer(r"^export (?:const|let|var) (.+?);\s*$", text, re.MULTILINE | re.DOTALL):
        names |= set(re.findall(r"(?:^|,)\s*([A-Za-z_$][\w$]*)\s*=", m.group(1)))
    for m in EXPORT_PATTERN.finditer(text):
        names |= {n.split(":")[-1].strip() for n in m.group(1).split(",") if n.strip()}
    return names


def test_the_page_loads_app_js_as_a_module():
    html = (STATIC / "index.html").read_text("utf-8")
    assert re.search(r'<script src="/static/app\.js\?v=\d+" type="module"></script>', html)


def test_every_import_names_something_its_module_exports():
    assert len(MODULES) > 10
    for mod in MODULES:
        for names, target in IMPORT.findall(mod.read_text("utf-8")):
            dep = (mod.parent / target).resolve()
            assert dep.is_file(), f"{mod.name} imports {target}, which doesn't exist"
            missing = {n.split(" as ")[0].strip() for n in names.split(",") if n.strip()} - exports_of(dep)
            assert not missing, f"{mod.name} imports {sorted(missing)} from {target}, which doesn't export them"


def test_modules_only_import_from_codetta_itself():
    for mod in MODULES:
        for stmt in re.findall(r"^import [^;]*;", mod.read_text("utf-8"), re.MULTILINE):
            assert re.search(r'from "\./[\w/.-]+\.js";$', stmt), f"{mod.name}: {stmt}"


def test_the_page_knows_the_servers_import_limit():
    """The page skips files over the limit up front (a browser can't show the server's answer
    once it has stopped reading an upload), so both sides must agree on the number."""
    from codetta.core.importer import MAX_IMPORT_BYTES
    js = (STATIC / "js" / "files.js").read_text("utf-8")
    m = re.search(r"const MAX_IMPORT_BYTES = (\d+) \* 1024 \*\* 3;", js)
    assert m and int(m.group(1)) * 1024 ** 3 == MAX_IMPORT_BYTES


def test_every_module_is_preloaded():
    """The page asks for every module up front (no waterfall of imports); the links must match
    the import addresses exactly, or the browser would fetch each module twice."""
    html = (STATIC / "index.html").read_text("utf-8")
    preloaded = set(re.findall(r'<link rel="modulepreload" href="/static/js/([\w-]+\.js)">', html))
    assert preloaded == {p.name for p in (STATIC / "js").glob("*.js")}


def test_settings_page_has_every_section_and_unique_ids():
    """Settings took over the account sheet's boxes: each id must exist exactly once, or a renderer
    fills the wrong copy."""
    import collections
    import re
    html = (STATIC / "index.html").read_text("utf-8")
    ids = collections.Counter(re.findall(r'\bid="([^"]+)"', html))
    assert [k for k, n in ids.items() if n > 1] == []
    for section in ("general", "library", "inbox", "listening", "apps", "connections", "about"):
        assert f'data-section="{section}"' in html
    for box in ("conn-list", "slskd-box", "subsonic-box", "listenbrainz-box", "lidarr-box", "mediaserver-box",
                "set-pattern", "set-care", "set-inbox", "password-form", "log-tile", "lang-select"):
        assert ids[box] == 1, box
    js = (STATIC / "js" / "settings.js").read_text("utf-8")
    for section in ("general", "library", "inbox", "listening", "apps", "connections", "about"):
        assert f'id: "{section}"' in js


def test_every_window_can_be_closed():
    """Every window with a Close/Cancel button ([data-close]) is one the page wires up: the sheets
    all at once in wiring.js, Settings and the account menu in their own modules. (Save covers,
    Paste a tracklist, Tags from file names and ReplayGain once had no way out but Escape.)"""
    html = (STATIC / "index.html").read_text("utf-8")
    wiring = (STATIC / "js" / "wiring.js").read_text("utf-8")
    assert 'querySelectorAll("dialog.sheet:not(#confirm-dialog)")' in wiring
    for cls, did, body in re.findall(r'<dialog class="([^"]*)" id="([^"]*)"(.*?)</dialog>', html, re.DOTALL):
        if did == "confirm-dialog":
            continue
        classes = cls.split()
        assert "sheet" in classes or did in ("settings-dialog", "account-dialog"), f"#{did} isn't wired to close"


def test_scripts_reach_static_files_by_relative_addresses():
    """The page's files are served under /static/v-<stamp>/ and kept by the browser for good. A script
    that asked for "/static/…" itself would step outside the stamp and could get an old copy after an update."""
    for js in [*sorted((STATIC / "js").glob("*.js")), STATIC / "app.js", STATIC / "theme.js"]:
        assert "/static/" not in js.read_text("utf-8"), js.name


def test_every_function_a_module_calls_from_another_is_imported():
    """A function from another module, called without being imported, only fails when that code runs:
    once it took down every Library folder page. Text and comments are left out before looking."""
    import re

    root = Path(__file__).resolve().parent.parent / "src" / "codetta" / "web" / "static" / "js"
    strip = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`(?:\\.|[^`\\])*`', re.S)
    exports: dict[str, list[str]] = {}
    for f in root.glob("*.js"):
        for m in re.finditer(r"export (?:async )?(?:function\*?|const|let|class) ([A-Za-z_$][\w$]*)", f.read_text()):
            exports.setdefault(m.group(1), []).append(f.name)
    missing = []
    for f in sorted(root.glob("*.js")):
        src = f.read_text()
        imported = {n.strip().split(" as ")[-1].strip() for m in re.finditer(r"import \{([^}]*)\} from", src)
                    for n in m.group(1).split(",") if n.strip()}
        code = strip.sub(" ", src)
        defined = set(re.findall(r"(?:function\*?|const|let|var|class)\s+([A-Za-z_$][\w$]*)", code))
        defined |= {n.strip() for m in re.finditer(r"(?:const|let)\s*\{([^}]*)\}", code) for n in m.group(1).split(",")}
        for name, homes in exports.items():
            if f.name in homes or name in imported or name in defined:
                continue
            if re.search(r"(?<![\w$.#])" + re.escape(name) + r"\s*\(", code):  # (#: inside a pattern like /#yours(…/)
                missing.append(f"{f.name} calls {name} (from {', '.join(homes)}) without importing it")
    assert not missing, missing
