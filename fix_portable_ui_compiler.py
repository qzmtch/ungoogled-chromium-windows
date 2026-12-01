#!/usr/bin/env python3
"""Fix Chromium 141 C++ compatibility issues introduced by portable UI hooks.

Run after apply_portable_ui_features.py against the Chromium source tree.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

EXPECTED_VERSION = (141, 0, 7390, 122)


def read_source(root: Path, relative: str) -> tuple[Path, str]:
    path = root / relative
    if not path.is_file():
        raise RuntimeError(f"Chromium source file not found: {relative}")
    return path, path.read_text(encoding="utf-8")


def write_if_changed(path: Path, before: str, after: str) -> None:
    if before != after:
        path.write_text(after, encoding="utf-8", newline="\n")


def verify_chromium_version(root: Path) -> None:
    path = root / "chrome/VERSION"
    if not path.is_file():
        raise RuntimeError("chrome/VERSION not found; refusing to apply a version-specific fix")
    values: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"(MAJOR|MINOR|BUILD|PATCH)=(\d+)", line.strip())
        if match:
            values[match.group(1)] = int(match.group(2))
    version = tuple(values.get(key, -1) for key in ("MAJOR", "MINOR", "BUILD", "PATCH"))
    if version != EXPECTED_VERSION:
        formatted = ".".join(str(part) for part in version)
        expected = ".".join(str(part) for part in EXPECTED_VERSION)
        raise RuntimeError(
            f"This compatibility fix targets Chromium {expected}, but source tree is {formatted}."
        )


def ensure_include(source: str, include: str, anchors: tuple[str, ...], label: str) -> str:
    """Add an include once, using the first known stable include as its anchor."""
    if include in source:
        return source

    for anchor in anchors:
        count = source.count(anchor)
        if count == 1:
            return source.replace(anchor, include + anchor, 1)
        if count > 1:
            raise RuntimeError(f"{label}: include anchor is ambiguous ({count} matches): {anchor.strip()}")
    raise RuntimeError(f"{label}: no known include anchor was found for {include.strip()}")


def fix_bookmark_icons(root: Path) -> None:
    relative = "chrome/browser/ui/views/bookmarks/bookmark_bar_view.cc"
    path, source = read_source(root, relative)
    required_marker = "PORTABLE_UI_BOOKMARK_SCHEME_COLORS"
    if required_marker not in source:
        raise RuntimeError(f"{relative}: portable bookmark color block was not found")
    source = ensure_include(
        source,
        '#include "components/vector_icons/vector_icons.h"\n',
        (
            '#include "chrome/browser/ui/views/bookmarks/bookmark_bar_view.h"\n',
            '#include "components/url_formatter/elide_url.h"\n',
        ),
        relative,
    )
    custom_icon = "kPortableJavascriptBookmarkIcon"
    legacy_icon = "vector_icons::kCodeIcon"
    if custom_icon in source:
        # Current project UI uses a custom vector lettermark that draws JS,
        # rather than Chromium's generic angle-bracket/code icon. Its types
        # come from vector_icon_types.h, not from the generated icon catalogue.
        source = ensure_include(
            source,
            '#include "ui/gfx/vector_icon_types.h"\n',
            (
                '#include "components/vector_icons/vector_icons.h"\n',
                '#include "chrome/browser/ui/views/bookmarks/bookmark_bar_view.h"\n',
            ),
            relative,
        )
        custom_requirements = (
            "gfx::PathElement kPortableJavascriptBookmarkPath",
            "gfx::VectorIconRep kPortableJavascriptBookmarkReps",
            "gfx::VectorIcon kPortableJavascriptBookmarkIcon",
            "ui::ImageModel::FromVectorIcon(kPortableJavascriptBookmarkIcon",
        )
        for item in custom_requirements:
            if item not in source:
                raise RuntimeError(f"{relative}: custom JS bookmark icon is incomplete: {item}")
        # Chromium 141's gfx::VectorIconRep contains one raw_span<const
        # PathElement> member. A pointer-plus-size aggregate initializer
        # compiles on older Chromium branches but is invalid here.
        rep_pattern = re.compile(
            r"(?s)static\s+const\s+gfx::VectorIconRep\s+"
            r"kPortableJavascriptBookmarkReps\[\]\s*=\s*"
            r"\{\s*\{\s*kPortableJavascriptBookmarkPath\s*\}\s*,?\s*\};"
        )
        if not rep_pattern.search(source):
            raise RuntimeError(
                f"{relative}: JS bookmark VectorIconRep must use the Chromium 141 "
                "single-field raw_span initializer {kPortableJavascriptBookmarkPath}"
            )
    elif legacy_icon not in source:
        raise RuntimeError(
            f"{relative}: neither the custom JS lettermark ({custom_icon}) nor the legacy "
            f"{legacy_icon} reference was found"
        )
    if "vector_icons::kDatabaseIcon" not in source:
        raise RuntimeError(f"{relative}: expected data: bookmark icon is missing: vector_icons::kDatabaseIcon")

    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def find_cpp_function_bounds(source: str, signature: str, label: str) -> tuple[int, int]:
    """Locate one C++ function by signature and return its [start, end) bounds."""
    matches = [match.start() for match in re.finditer(re.escape(signature), source)]
    if len(matches) != 1:
        raise RuntimeError(f"{label}: expected one function signature, found {len(matches)}")

    start = matches[0]
    opening_brace = source.find("{", start + len(signature))
    if opening_brace < 0:
        raise RuntimeError(f"{label}: opening brace was not found")

    depth = 0
    state = "code"
    quote = ""
    index = opening_brace
    while index < len(source):
        char = source[index]
        following = source[index + 1] if index + 1 < len(source) else ""

        if state == "code":
            if char == "/" and following == "/":
                state = "line_comment"
                index += 2
                continue
            if char == "/" and following == "*":
                state = "block_comment"
                index += 2
                continue
            if char in ('"', "'"):
                state = "quoted"
                quote = char
                index += 1
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return start, index + 1
        elif state == "line_comment":
            if char == "\n":
                state = "code"
        elif state == "block_comment":
            if char == "*" and following == "/":
                state = "code"
                index += 2
                continue
        else:  # quoted string or character literal
            if char == "\\":
                index += 2
                continue
            if char == quote:
                state = "code"

        index += 1

    raise RuntimeError(f"{label}: function braces are unbalanced")


def fix_bookmark_bar_mouse_events(root: Path) -> None:
    relative = "chrome/browser/ui/views/frame/browser_view.cc"
    path, source = read_source(root, relative)
    marker = "PORTABLE_BOOKMARK_BAR_AUTOHIDE_MOUSE_EVENT"
    if source.count(marker) != 1:
        raise RuntimeError(
            f"{relative}: expected one bookmark-bar auto-hide mouse-handler marker, "
            f"found {source.count(marker)}"
        )

    signature = "void BrowserView::OnMouseEvent(ui::MouseEvent* event)"
    start, end = find_cpp_function_bounds(source, signature, f"{relative}: OnMouseEvent")
    function_source = source[start:end]
    if marker not in function_source:
        raise RuntimeError(f"{relative}: auto-hide marker is not inside BrowserView::OnMouseEvent")

    # Scope the enum compatibility conversion to the legacy auto-hide handler.
    # The new EventMonitor and OnEvent implementation legitimately use the
    # same scoped EventType identifiers elsewhere in this translation unit.
    replacements = (
        ("ui::ET_MOUSE_MOVED", "ui::EventType::kMouseMoved"),
        ("ui::ET_MOUSE_ENTERED", "ui::EventType::kMouseEntered"),
    )
    for old, new in replacements:
        old_count = function_source.count(old)
        new_count = function_source.count(new)
        if old_count == 1 and new_count == 0:
            function_source = function_source.replace(old, new, 1)
        elif old_count == 0 and new_count == 1:
            # This handler has already been migrated; preserve idempotence.
            pass
        else:
            raise RuntimeError(
                f"{relative}: expected one occurrence of either {old!r} or {new!r} "
                f"inside BrowserView::OnMouseEvent; found old={old_count}, new={new_count}"
            )

    if "ui::ET_MOUSE_MOVED" in function_source or "ui::ET_MOUSE_ENTERED" in function_source:
        raise RuntimeError(f"{relative}: obsolete unscoped mouse event identifiers remain in OnMouseEvent")

    updated = source[:start] + function_source + source[end:]
    write_if_changed(path, path.read_text(encoding="utf-8"), updated)


def fix_redundant_event_handler_base(root: Path) -> None:
    relative = "chrome/browser/ui/views/frame/browser_view.h"
    path, source = read_source(root, relative)
    if "public views::ClientView," not in source:
        raise RuntimeError(f"{relative}: expected views::ClientView base was not found")
    if "void OnMouseEvent(ui::MouseEvent* event) override;" not in source:
        raise RuntimeError(f"{relative}: portable OnMouseEvent override was not found")
    pattern = re.compile(r"(?m)^(?P<indent>[ \t]*)public ui::EventHandler,\r?\n")
    matches = list(pattern.finditer(source))
    if len(matches) == 1:
        source = pattern.sub("", source, count=1)
    elif len(matches) > 1:
        raise RuntimeError(
            f"{relative}: found {len(matches)} direct ui::EventHandler base declarations"
        )
    # Zero matches means this cleanup has already been applied.
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def fix_bookmark_context_menu_browser_window(root: Path) -> None:
    relative = "chrome/browser/ui/bookmarks/bookmark_context_menu_controller.cc"
    path, source = read_source(root, relative)
    marker = "PORTABLE_BOOKMARK_BAR_AUTOHIDE_EXECUTE"
    call = "browser_->window()->BookmarkBarStateChanged("
    if marker not in source or call not in source:
        raise RuntimeError(
            f"{relative}: portable bookmark-bar auto-hide command was not found"
        )
    include = '#include "chrome/browser/ui/browser_window.h"\n'
    if include not in source:
        anchor = '#include "chrome/browser/ui/browser.h"\n'
        count = source.count(anchor)
        if count != 1:
            raise RuntimeError(
                f"{relative}: expected one browser.h include anchor, found {count}"
            )
        source = source.replace(anchor, anchor + include, 1)
    elif source.count(include) != 1:
        raise RuntimeError(f"{relative}: duplicate browser_window.h includes found")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def main() -> int:
    try:
        if len(sys.argv) != 2:
            raise RuntimeError("Usage: fix_portable_ui_compiler.py <chromium-source-tree>")
        root = Path(sys.argv[1]).resolve()
        verify_chromium_version(root)
        fix_bookmark_icons(root)
        fix_bookmark_bar_mouse_events(root)
        fix_redundant_event_handler_base(root)
        fix_bookmark_context_menu_browser_window(root)
        print(
            "Applied Chromium 141 portable UI compile fixes: bookmark vector icon headers "
            "and JS lettermark validation, scoped mouse event types, redundant EventHandler "
            "base cleanup, and the BrowserWindow definition include."
        )
        return 0
    except Exception as exc:
        print(f"ERROR applying portable UI compiler fixes: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
