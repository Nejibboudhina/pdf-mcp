"""
pdf_mcp.path_compat: transparent Windows <-> WSL path translation.

The pdf-mcp server is typically launched as a child of Claude Desktop /
Claude Code via `wsl.exe -d <distro> -- pdf-mcp`, so its filesystem view
is the WSL distro's. Callers running on Windows naturally pass paths in
`C:\\Users\\...` form, which fail on the Linux side because the Windows
drive is exposed at `/mnt/c/...`.

This module lets the server accept Windows paths transparently:

  - Inputs: Windows-form paths (`C:\\X`, `C:/X`, `\\\\?\\C:\\X`, and
    `\\\\wsl$\\<distro>\\X` UNC) are converted to POSIX before the tool
    runs. POSIX paths pass through unchanged.
  - Outputs: when the original input was Windows-form, returned paths in
    the result dict are converted back so the caller sees the same form
    it gave us.

The `@translate_paths` decorator wraps each MCP tool and handles both
directions automatically. Read-side tools share a chokepoint in
`server._resolve_path`, which calls `to_posix` directly.
"""
from __future__ import annotations

import functools
import os
import re
from typing import Any, Callable, Sequence

# C:\foo  /  C:/foo  /  \\?\C:\foo  -- group 1 = drive letter
_DRIVE_RE = re.compile(r"^(?:\\\\\?\\)?([A-Za-z]):[\\/]")

# /mnt/c/foo  -- group 1 = lowercase drive letter
_MNT_RE = re.compile(r"^/mnt/([a-z])(?:/|$)")

# \\wsl$\<distro>\foo  or  \\wsl.localhost\<distro>\foo
_WSL_UNC_RE = re.compile(r"^\\\\(?:wsl\$|wsl\.localhost)\\[^\\]+\\(.*)$", re.DOTALL)


def looks_windows(value: Any) -> bool:
    """True if value is a string that looks like a Windows-form path."""
    if not isinstance(value, str):
        return False
    return bool(_DRIVE_RE.match(value) or _WSL_UNC_RE.match(value))


def to_posix(path: str) -> str:
    """
    Convert a Windows-form path to its POSIX equivalent. Idempotent.

    Examples:
        C:\\Users\\X\\f.pdf            -> /mnt/c/Users/X/f.pdf
        C:/Users/X/f.pdf              -> /mnt/c/Users/X/f.pdf
        \\\\?\\C:\\Users\\X\\f.pdf    -> /mnt/c/Users/X/f.pdf
        \\\\wsl$\\sandbox-pdf\\home\\n -> /home/n
        /home/nejib/f.pdf             -> /home/nejib/f.pdf  (unchanged)
    """
    if not isinstance(path, str) or not path:
        return path

    m = _WSL_UNC_RE.match(path)
    if m:
        return "/" + m.group(1).replace("\\", "/")

    m = _DRIVE_RE.match(path)
    if m:
        rest = path[4:] if path.startswith("\\\\?\\") else path
        drive = rest[0].lower()
        body = rest[2:].replace("\\", "/")  # drop "C:"
        if not body.startswith("/"):
            body = "/" + body
        return f"/mnt/{drive}{body}"

    return path


def to_windows(path: str) -> str:
    """
    Convert a /mnt/<drive>/... path back to Windows form. Idempotent.

    Example:
        /mnt/c/Users/X/f.pdf -> C:\\Users\\X\\f.pdf
    """
    if not isinstance(path, str) or not path:
        return path
    m = _MNT_RE.match(path)
    if not m:
        return path
    drive = m.group(1).upper()
    rest = path[6:].replace("/", "\\")  # everything after "/mnt/X"
    if rest and not rest.startswith("\\"):
        rest = "\\" + rest
    return f"{drive}:{rest}"


def _translate_value(value: Any, fn: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, list):
        return [fn(v) if isinstance(v, str) else v for v in value]
    return value


def _any_windows(value: Any) -> bool:
    if isinstance(value, str):
        return looks_windows(value)
    if isinstance(value, list):
        return any(looks_windows(v) for v in value)
    return False


# --- Helpful error messages --------------------------------------------

# Common server-side roots probed at error time (cheap, ~6 stat calls).
_VISIBLE_ROOT_CANDIDATES = (
    "/home",
    "/mnt/c",
    "/mnt/d",
    "/mnt/e",
    "/tmp",
    "/opt",
)


def visible_filesystem_roots() -> list[str]:
    """Return the subset of common server-side roots that actually exist."""
    return [r for r in _VISIBLE_ROOT_CANDIDATES if os.path.isdir(r)]


def not_found_hint(
    original: str,
    *,
    resolved: str | None = None,
    kind: str = "file",
) -> str:
    """
    Build a diagnostic error message for a missing path.

    Tells the caller (likely another AI agent in a different sandbox) why
    its path isn't reachable, what the server CAN see, and three ways to
    fix it. Used by ``FileNotFoundError`` sites in server.py and editor.py.

    Args:
        original: The path string the caller passed in.
        resolved: The path after `to_posix` and `Path.resolve()`. Shown
            only if it differs from ``original``.
        kind: Noun for the leading line — "file", "image", "PDF",
            "directory", "parent directory".
    """
    roots = ", ".join(visible_filesystem_roots()) or "(none discovered)"
    display_kind = kind[:1].upper() + kind[1:] if kind else "File"
    lines = [f"{display_kind} not found: {original}"]
    if resolved and resolved != original:
        lines.append(f"  resolved to: {resolved}")
    lines.extend(
        [
            "",
            "The pdf-mcp server runs in a separate filesystem from your client.",
            f"Server-visible roots: {roots}",
            "",
            "Three ways to make a path reachable:",
            "  - Pass a Windows path (e.g. C:\\Users\\...) — auto-translated",
            "  - Pass an HTTPS URL — auto-downloaded by the server",
            "  - Or place the file under one of the visible roots above",
        ]
    )
    return "\n".join(lines)


# --- Decorator ---------------------------------------------------------

def translate_paths(
    inputs: Sequence[str],
    outputs: Sequence[str] = (),
) -> Callable:
    """
    Decorator: convert Windows-form path kwargs to POSIX before the call,
    and convert returned paths back to Windows form if any input was
    Windows-form.

    Args:
        inputs: kwarg names whose values are paths (str) or lists of paths.
        outputs: keys in the result dict whose values are paths (str) or
            lists of paths. Translated back only when at least one input
            was Windows-form.
    """

    def decorate(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            had_windows = any(_any_windows(kwargs.get(name)) for name in inputs)

            for name in inputs:
                if name in kwargs and kwargs[name] is not None:
                    kwargs[name] = _translate_value(kwargs[name], to_posix)

            result = fn(*args, **kwargs)

            if had_windows and isinstance(result, dict):
                for key in outputs:
                    if key in result and result[key] is not None:
                        result[key] = _translate_value(result[key], to_windows)

            return result

        return wrapper

    return decorate
