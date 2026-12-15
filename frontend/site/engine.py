"""Build only the standard-library quick game for the browser. Never ship the service package."""

from pathlib import Path
from zipfile import ZIP_DEFLATED
from zipfile import ZipFile
from zipfile import ZipInfo

root = Path(__file__).resolve().parents[2]
files = [
    "application/matches/quick.py",
    "application/matches/timeline.py",
    "domains/werewolf/capabilities.py",
    "domains/werewolf/decision_adapter.py",
    "domains/werewolf/personas.py",
    "domains/werewolf/table_bot.py",
]
for directory in ("engine", "engine/roles", "agent_harness"):
    files.extend(p.relative_to(root / "backend").as_posix() for p in (root / "backend" / directory).glob("*.py"))

with ZipFile(Path(__file__).parent / "dist" / "rules.zip", "w", ZIP_DEFLATED) as archive:
    for name in sorted(files):
        archive.writestr(ZipInfo("backend/" + name), (root / "backend" / name).read_bytes(), compress_type=ZIP_DEFLATED)


# The pinned Python runtime includes a mail stack, a web server, XML parsers, CLI
# tools and test runners. None is needed by QuickTable or the browser bootstrap.
# Keep whole packages (not a trace of one seed) including encodings and asyncio.
unused = frozenset(
    """
    email multiprocessing xml unittest http pydoc doctest tarfile html xmlrpc
    pickletools argparse pdb wsgiref optparse imaplib mailbox smtplib configparser
    nntplib ftplib cgi bdb trace pstats socketserver plistlib tomllib aifc profile
    telnetlib modulefinder mimetypes wave compileall poplib timeit cmd sunau
    fileinput tabnanny cgitb pyclbr mailcap symtable shelve rlcompleter zipapp
    uu sndhdr cProfile getpass pty netrc chunk crypt colorsys xdrlib imghdr
    antigravity webbrowser
    """.split()
)
site = Path(__file__).parent
with (
    ZipFile(site / "node_modules/pyodide/python_stdlib.zip") as source,
    ZipFile(site / "dist/python_stdlib.zip", "w") as output,
):
    for item in source.infolist():
        if item.filename.partition("/")[0].removesuffix(".py") not in unused:
            # Compress the archive as a whole in build.mjs so modules share a dictionary.
            output.writestr(ZipInfo(item.filename), source.read(item))
