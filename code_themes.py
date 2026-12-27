"""Shared palettes for fenced code, independent of the document colours."""
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from pygments.token import Comment, Keyword, Name, Number, Operator, String

from code_syntax import COLORS


@dataclass(frozen=True)
class CodeTheme:
    key: str
    name: str
    dark: bool
    background: str
    foreground: str
    muted: str
    accent: str
    border: str
    colors: Mapping


def _default(dark):
    panel = (("#30373b", "#dce3e4", "#a0b1b4", "#75cfba", "#4b585d") if dark else
             ("#f4f6f7", "#303a3c", "#62737a", "#16786c", "#d9e1e2"))
    return CodeTheme("default", "Markleaf 默认", dark, *panel,
                     MappingProxyType({kind: pair[dark] for kind, pair in COLORS.items()}))


def _theme(key, name, *, dark, background, foreground, muted, accent, border,
           keyword, type_name, function, variable, string, number, comment,
           tag, attribute, decorator, operator, builtin=None, identifier=None):
    # Pygments distinguishes declared variables from general identifiers only
    # in some languages. Keep both roles available to the palette.
    colors = {
        Comment: comment, Keyword.Type: type_name, Keyword: keyword,
        Name.Tag: tag, Name.Attribute: attribute, Name.Class: type_name,
        Name.Decorator: decorator, Name.Function: function,
        Name.Builtin: builtin or function, Name.Variable: variable,
        Name: identifier or foreground, Operator: operator,
        String.Interpol: operator, String: string, Number: number,
    }
    return CodeTheme(key, name, dark, background, foreground, muted, accent, border,
                     MappingProxyType(colors))


# The persisted key is independent of the translated label and list order.
_DEFAULT_DARK = _default(True)
THEMES = {theme.key: theme for theme in (
    _default(False),
    _theme("android-light", "Android Studio Light", dark=False,
           background="#ffffff", foreground="#080808", muted="#696e73", accent="#0059a8",
           border="#dfe1e5", keyword="#000080", type_name="#17505a", function="#00627a",
           variable="#660e7a", string="#067d17", number="#1750eb", comment="#707070",
           tag="#0033b3", attribute="#871094", decorator="#876800", operator="#393b40"),
    _theme("vs-light", "Visual Studio Light", dark=False,
           background="#ffffff", foreground="#000000", muted="#646464", accent="#005a9e",
           border="#dedede", keyword="#0000ff", type_name="#16757b", function="#74531f",
           variable="#001080", string="#a31515", number="#075c2c", comment="#008000",
           tag="#800000", attribute="#e00000", decorator="#136b76", operator="#333333"),
    _theme("vscode-light", "VS Code Light+", dark=False,
           background="#ffffff", foreground="#000000", muted="#687078", accent="#005fb8",
           border="#e5e5e5", keyword="#0000ff", type_name="#217872", function="#795e26",
           variable="#001080", string="#a31515", number="#098658", comment="#008000",
           tag="#800000", attribute="#d00000", decorator="#795e26", operator="#5b5b5b",
           identifier="#001080"),
    _theme("github-light", "GitHub Light", dark=False,
           background="#f6f8fa", foreground="#1f2328", muted="#59636e", accent="#0969da",
           border="#d1d9e0", keyword="#cf222e", type_name="#953800", function="#6639ba",
           variable="#953800", string="#0a3069", number="#0550ae", comment="#59636e",
           tag="#116329", attribute="#0550ae", decorator="#6639ba", operator="#cf222e",
           builtin="#0550ae"),
    _theme("darcula", "Android Studio Darcula", dark=True,
           background="#2b2b2b", foreground="#a9b7c6", muted="#979ba0", accent="#77bdfb",
           border="#484a4c", keyword="#e28a45", type_name="#a9b7c6", function="#ffc66d",
           variable="#bf8bc9", string="#8fb573", number="#73a6d6", comment="#999999",
           tag="#e8bf6a", attribute="#b4c7dc", decorator="#c8c86e", operator="#a9b7c6",
           builtin="#88bdf7"),
    _theme("vs-dark", "Visual Studio Dark", dark=True,
           background="#1e1e1e", foreground="#dcdcdc", muted="#a0a0a0", accent="#75beff",
           border="#414141", keyword="#569cd6", type_name="#4ec9b0", function="#dcdcaa",
           variable="#9cdcfe", string="#d69d85", number="#b5cea8", comment="#71a35b",
           tag="#569cd6", attribute="#9cdcfe", decorator="#4ec9b0", operator="#dcdcdc"),
    _theme("vscode-dark", "VS Code Dark+", dark=True,
           background="#1e1e1e", foreground="#d4d4d4", muted="#a0a0a0", accent="#4fc1ff",
           border="#404040", keyword="#569cd6", type_name="#4ec9b0", function="#dcdcaa",
           variable="#9cdcfe", string="#ce9178", number="#b5cea8", comment="#6a9955",
           tag="#569cd6", attribute="#9cdcfe", decorator="#dcdcaa", operator="#d4d4d4",
           identifier="#9cdcfe"),
    _theme("github-dark", "GitHub Dark", dark=True,
           background="#161b22", foreground="#e6edf3", muted="#9198a1", accent="#58a6ff",
           border="#30363d", keyword="#ff7b72", type_name="#ffa657", function="#d2a8ff",
           variable="#ffa657", string="#a5d6ff", number="#79c0ff", comment="#9198a1",
           tag="#7ee787", attribute="#79c0ff", decorator="#d2a8ff", operator="#ff7b72",
           builtin="#79c0ff"),
    _theme("monokai", "Monokai", dark=True,
           background="#272822", foreground="#f8f8f2", muted="#a6a390", accent="#66d9ef",
           border="#49483e", keyword="#ff5794", type_name="#66d9ef", function="#a6e22e",
           variable="#fdad43", string="#e6db74", number="#b798ff", comment="#a6a390",
           tag="#ff5794", attribute="#a6e22e", decorator="#a6e22e", operator="#ff5794",
           builtin="#66d9ef"),
    _theme("dracula", "Dracula", dark=True,
           background="#282a36", foreground="#f8f8f2", muted="#9aa8d1", accent="#8be9fd",
           border="#44475a", keyword="#ff79c6", type_name="#8be9fd", function="#50fa7b",
           variable="#ffb86c", string="#f1fa8c", number="#bd93f9", comment="#939fca",
           tag="#ff79c6", attribute="#50fa7b", decorator="#50fa7b", operator="#ff79c6",
           builtin="#8be9fd"),
    _theme("one-dark", "One Dark", dark=True,
           background="#282c34", foreground="#abb2bf", muted="#9199a8", accent="#61afef",
           border="#454b57", keyword="#c678dd", type_name="#e5c07b", function="#61afef",
           variable="#e77b83", string="#98c379", number="#d19a66", comment="#9199a8",
           tag="#e77b83", attribute="#d19a66", decorator="#e5c07b", operator="#56b6c2",
           builtin="#56b6c2"),
)}


def resolve_theme(theme_id: str, dark: bool) -> CodeTheme:
    """Unknown or obsolete settings fall back to following the app."""
    theme = THEMES.get(theme_id, THEMES["default"])
    return _DEFAULT_DARK if theme.key == "default" and dark else theme
