"""Shared, source-preserving code highlighting for the editor and exports."""
from functools import lru_cache

from pygments.token import Comment, Keyword, Name, Number, Operator, String


CODE_FAMILIES = ("Consolas", "monospace")
CODE_PADDING = 12


def code_font_size(size):
    return max(12, size - 1)


def number_prefix(number, total):
    """Right-align within this code block, leaving two spaces before the text."""
    return f"{number:>{len(str(total))}}  "


CODE_LANGUAGES = (
    ("Java", "java"), ("Kotlin", "kotlin"), ("XML", "xml"), ("纯文本", ""),
    ("Python", "python"), ("JavaScript", "javascript"), ("TypeScript", "typescript"),
    ("JSON", "json"), ("HTML", "html"), ("CSS", "css"), ("SQL", "sql"),
    ("C", "c"), ("C++", "cpp"), ("C#", "csharp"), ("Go", "go"),
    ("Shell", "bash"), ("YAML", "yaml"),
)
_LABELS = {name: label for label, name in CODE_LANGUAGES}

ALIASES = {
    "kt": "kotlin", "kts": "kotlin", "gradle.kts": "kotlin", "kotlin-script": "kotlin",
    "gradle": "groovy", "axml": "xml", "android-xml": "xml", "xaml": "xml", "svg": "xml",
    "py": "python", "js": "javascript", "ts": "typescript", "yml": "yaml",
    "c++": "cpp", "c#": "csharp", "cs": "csharp", "sh": "bash", "shell": "bash",
    "plain": "", "plaintext": "", "txt": "", "text": "",
}

# Each pair gives the colour on light and dark paper. More specific token
# types come first, e.g. Keyword.Type must precede Keyword.
COLORS = {
    Comment: ("#62737a", "#a0b1b4"),
    Keyword.Type: ("#066f78", "#63d2cc"),
    Keyword: ("#77409c", "#d3aaff"),
    Name.Tag: ("#984449", "#ff9e97"),
    Name.Attribute: ("#215f99", "#88c7fa"),
    Name.Class: ("#066f78", "#63d2cc"),
    Name.Decorator: ("#935612", "#efbf7f"),
    Name.Function: ("#215f99", "#88c7fa"),
    Name.Builtin: ("#215f99", "#88c7fa"),
    Name.Variable: ("#814369", "#efacd0"),
    Name: ("#303a3c", "#dce3e4"),
    Operator: ("#303a3c", "#dce3e4"),
    String.Interpol: ("#a14a20", "#ffba8e"),
    String: ("#16704d", "#91d9b2"),
    Number: ("#a14a20", "#ffba8e"),
}

MAX_CODE_CHARS = 100_000


def language_name(info: str) -> str:
    """Read the first word of a fence info string, leaving attributes alone."""
    words = info.split(maxsplit=1)
    if not words:
        return ""
    name = words[0].lower().removeprefix("language-")
    return ALIASES.get(name, name)


def language_label(info: str) -> str:
    language = language_name(info)
    return _LABELS.get(language, language)


@lru_cache(maxsize=64)
def _lexer(language):
    from pygments.lexers import get_lexer_by_name
    from pygments.util import ClassNotFound

    try:
        return get_lexer_by_name(language, stripnl=False, ensurenl=False)
    except (ClassNotFound, ImportError):
        return None


@lru_cache(maxsize=256)
def _kind(token):
    return next((kind for kind in COLORS if token in kind), None)


def code_tokens(code: str, info: str):
    """Return (start, end, token kind) in Python offsets for one whole fence.

    Tokenize across line breaks so comments, raw strings and attributes can
    continue onto later lines. Always display slices of the original source.
    """
    language = language_name(info)
    if not language or not code or len(code) > MAX_CODE_CHARS:
        return []
    lexer = _lexer(language)
    if lexer is None:
        return []
    spans = []
    try:
        # Some lexers use a trailing newline to recognize a final // comment.
        # Give them the terminator without adding it to the rendered document.
        source = code if code.endswith("\n") else code + "\n"
        for start, token, value in lexer.get_tokens_unprocessed(source):
            kind = _kind(token)
            if kind is None or not value or start >= len(code):
                continue
            end = min(start + len(value), len(code))
            if spans and start < spans[-1][1]:
                continue
            if spans and spans[-1][1] == start and spans[-1][2] == kind:
                spans[-1] = (spans[-1][0], end, kind)
            else:
                spans.append((start, end, kind))
    except (RecursionError, ValueError, IndexError, ImportError):
        # A malformed or unfinished snippet must still be editable verbatim.
        return []
    return spans


def code_spans(code: str, info: str):
    """Return the original light/dark colour pairs for the Markleaf palette."""
    return [(start, end, COLORS[kind]) for start, end, kind in code_tokens(code, info)]
