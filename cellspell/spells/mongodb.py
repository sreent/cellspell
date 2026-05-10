"""cellspell.spells.mongodb — MongoDB cell magic with lenient mongosh parsing.

The cell magic accepts mongosh-style syntax — trailing commas, ISODate(),
ObjectId(), NumberLong(), JS line/block comments — by translating the cell
to MongoDB Extended JSON v2 before parsing with bson.json_util.

Usage:
    %load_ext cellspell.mongodb     # Load only this spell
    %load_ext cellspell             # Or load all spells

Commands:
    %mongo_connect mongodb://localhost:27017/mydb    Connect to a database
    %mongo_info                                       Show connection info

    %%mongodb
    db.<collection>.<method>(<args>)
"""

import re
from urllib.parse import urlparse

from IPython.core.magic import Magics, cell_magic, line_magic, magics_class


_INSTALL_HINT = (
    "Install it with:\n"
    "  pip install pymongo\n"
    "  pip install cellspell[mongodb]"
)


def _check_bson():
    try:
        from bson import json_util  # noqa: F401
    except ImportError as e:
        raise RuntimeError(f"bson (from pymongo) not installed. {_INSTALL_HINT}") from e


def _check_pymongo():
    _check_bson()
    try:
        import pymongo  # noqa: F401
    except ImportError as e:
        raise RuntimeError(f"pymongo not installed. {_INSTALL_HINT}") from e


def _walk_outside_strings(text, on_chunk):
    """Apply on_chunk to non-string segments. Strings are returned untouched.

    Recognizes both single- and double-quoted strings with backslash escapes,
    so commas, braces, and helpers that appear inside string literals are not
    rewritten.
    """
    out = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in ('"', "'"):
            quote = c
            start = i
            i += 1
            while i < n and text[i] != quote:
                if text[i] == "\\" and i + 1 < n:
                    i += 2
                else:
                    i += 1
            if i < n:
                i += 1
            out.append(text[start:i])
        else:
            start = i
            while i < n and text[i] not in ('"', "'"):
                i += 1
            out.append(on_chunk(text[start:i]))
    return "".join(out)


_HELPER_REWRITES = [
    (
        re.compile(r"ISODate\(\s*[\"'](\d{4}-\d{2}-\d{2})[\"']\s*\)"),
        r'{"$date": "\1T00:00:00Z"}',
    ),
    (
        re.compile(r"ISODate\(\s*[\"']([^\"']+)[\"']\s*\)"),
        r'{"$date": "\1"}',
    ),
    (
        re.compile(r"ObjectId\(\s*[\"']([0-9a-fA-F]+)[\"']\s*\)"),
        r'{"$oid": "\1"}',
    ),
    (
        re.compile(r"NumberLong\(\s*[\"']?(-?\d+)[\"']?\s*\)"),
        r'{"$numberLong": "\1"}',
    ),
    (
        re.compile(r"NumberDecimal\(\s*[\"']([^\"']+)[\"']\s*\)"),
        r'{"$numberDecimal": "\1"}',
    ),
]


def to_extended_json(text):
    """Translate mongosh-style syntax to MongoDB Extended JSON v2.

    Handles JS line/block comments, trailing commas, and the common shell
    helpers (ISODate, ObjectId, NumberLong, NumberDecimal).
    """
    # Helpers like ISODate("...") span a string literal, so rewrite them
    # before string-aware passes. (We accept that helpers occurring inside
    # a string literal would also be rewritten — vanishingly rare.)
    for pat, repl in _HELPER_REWRITES:
        text = pat.sub(repl, text)

    def clean(chunk):
        chunk = re.sub(r"//[^\n]*", "", chunk)
        chunk = re.sub(r"/\*.*?\*/", "", chunk, flags=re.DOTALL)
        chunk = re.sub(r",(\s*[\]}])", r"\1", chunk)
        return chunk

    return _walk_outside_strings(text, clean)


def _find_matching_paren(text, open_idx):
    depth = 0
    i = open_idx
    n = len(text)
    while i < n:
        c = text[i]
        if c in ('"', "'"):
            quote = c
            i += 1
            while i < n and text[i] != quote:
                i += 2 if text[i] == "\\" and i + 1 < n else 1
            i += 1
        elif c == "(":
            depth += 1
            i += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
            i += 1
        else:
            i += 1
    return -1


def _split_top_level_commas(text):
    parts = []
    depth = 0
    start = 0
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in ('"', "'"):
            quote = c
            i += 1
            while i < n and text[i] != quote:
                i += 2 if text[i] == "\\" and i + 1 < n else 1
            i += 1
        elif c in "([{":
            depth += 1
            i += 1
        elif c in ")]}":
            depth -= 1
            i += 1
        elif c == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
            i += 1
        else:
            i += 1
    if start < n:
        parts.append(text[start:n])
    return parts


_CALL_HEAD_RE = re.compile(
    r"^\s*db\.(?P<collection>[A-Za-z_]\w*)\.(?P<method>[A-Za-z_]\w*)\s*\("
)


def _strip_leading_comments(text):
    while True:
        new = re.sub(r"^\s+", "", text)
        new = re.sub(r"^//[^\n]*\n?", "", new)
        new = re.sub(r"^/\*.*?\*/", "", new, count=1, flags=re.DOTALL)
        if new == text:
            return text
        text = new


def parse_cell(text):
    """Parse a mongosh-style cell into (collection, method, [args])."""
    from bson import json_util

    text = _strip_leading_comments(text)
    m = _CALL_HEAD_RE.match(text)
    if not m:
        first = text.strip().splitlines()[0] if text.strip() else "(empty)"
        raise ValueError(
            "Cell must start with: db.<collection>.<method>(...)\n"
            f"Got: {first!r}"
        )

    open_idx = m.end() - 1
    close_idx = _find_matching_paren(text, open_idx)
    if close_idx == -1:
        raise ValueError("Unmatched '(' in cell")

    args_text = text[open_idx + 1 : close_idx]
    args = []
    for raw in _split_top_level_commas(args_text):
        raw = raw.strip()
        if not raw:
            continue
        translated = to_extended_json(raw)
        try:
            args.append(json_util.loads(translated))
        except Exception as e:
            raise ValueError(
                "Failed to parse argument as Extended JSON.\n"
                f"  Translated: {translated}\n"
                f"  Error: {e}"
            ) from e

    return m.group("collection"), m.group("method"), args


_METHOD_ALIAS = {
    "insert": "insert_one",
    "insertOne": "insert_one",
    "insertMany": "insert_many",
    "findOne": "find_one",
    "updateOne": "update_one",
    "updateMany": "update_many",
    "replaceOne": "replace_one",
    "deleteOne": "delete_one",
    "deleteMany": "delete_many",
    "remove": "delete_one",
    "count": "count_documents",
    "countDocuments": "count_documents",
}


def _execute(collection, method, args):
    py_method = _METHOD_ALIAS.get(method, method)
    if method == "insert" and args and isinstance(args[0], list):
        py_method = "insert_many"

    fn = getattr(collection, py_method, None)
    if fn is None:
        raise ValueError(f"Unsupported method: {method!r}")

    result = fn(*args) if args else fn()
    if py_method in ("find", "aggregate"):
        return list(result)
    return result


@magics_class
class MongoMagics(Magics):
    """Jupyter magics for running MongoDB commands via PyMongo."""

    _client = None
    _db = None
    _uri = None

    @line_magic
    def mongo_connect(self, line):
        """Connect to a MongoDB database.

        Usage: %mongo_connect mongodb://localhost:27017/mydb
        """
        _check_pymongo()
        from pymongo import MongoClient

        uri = line.strip()
        if not uri:
            print("Usage: %mongo_connect <mongodb-uri>")
            return

        try:
            client = MongoClient(uri, serverSelectionTimeoutMS=3000)
            client.admin.command("ping")
        except Exception as e:
            print(f"✗ Connection failed: {e}")
            return

        db_name = urlparse(uri).path.lstrip("/").split("?")[0] or "test"
        self._client = client
        self._db = client[db_name]
        self._uri = uri
        print(f"✓ Connected to {uri}")
        print(f"  Default database: {db_name}")

    @line_magic
    def mongo_info(self, line):
        """Show current MongoDB connection info."""
        _check_pymongo()
        if self._client is None:
            print("Not connected. Use: %mongo_connect <uri>")
            return
        print(f"URI:         {self._uri}")
        print(f"Database:    {self._db.name}")
        try:
            collections = self._db.list_collection_names()
            print(f"Collections: {collections or '(none)'}")
        except Exception as e:
            print(f"  (could not list collections: {e})")

    @cell_magic
    def mongodb(self, line, cell):
        """Run a MongoDB command using mongosh-style syntax.

        Accepts trailing commas, ISODate(), ObjectId(), NumberLong(),
        NumberDecimal(), and JS-style line/block comments.
        """
        _check_bson()
        try:
            collection, method, args = parse_cell(cell)
        except ValueError as e:
            print(f"Parse error: {e}")
            return

        if self._db is None:
            print("(not connected — showing parsed cell)")
            print(f"  collection: {collection}")
            print(f"  method:     {method}")
            for i, arg in enumerate(args):
                print(f"  args[{i}]:    {arg!r}")
            return

        try:
            return _execute(self._db[collection], method, args)
        except Exception as e:
            print(f"Execution error: {e}")


def load_ipython_extension(ipython):
    """Load the MongoDB spell."""
    _check_bson()
    ipython.register_magics(MongoMagics)
    print("✓ mongodb spell loaded — %mongo_connect, %mongo_info, %%mongodb")


def unload_ipython_extension(ipython):
    """Unload the MongoDB spell."""
    pass
