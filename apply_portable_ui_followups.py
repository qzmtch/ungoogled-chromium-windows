#!/usr/bin/env python3
"""Apply narrowly-scoped post-fixes for portable Chromium UI layout."""
from __future__ import annotations

import re
import sys
from pathlib import Path


def read_source(root: Path, relative: str) -> tuple[Path, str]:
    path = root / relative
    if not path.is_file():
        raise RuntimeError(f"Chromium source file not found: {relative}")
    return path, path.read_text(encoding="utf-8")


def write_if_changed(path: Path, old: str, new: str) -> None:
    if old != new:
        path.write_text(new, encoding="utf-8", newline="\n")


def replace_once_or_present(source: str, old: str, new: str, label: str) -> str:
    if new in source:
        return source
    count = source.count(old)
    if count != 1:
        raise RuntimeError(
            f"{label}: expected exactly one source anchor, found {count}. "
            "Chromium source may have changed."
        )
    return source.replace(old, new, 1)


def apply_compact_tab_geometry(root: Path) -> None:
    rel = "chrome/browser/ui/layout_constants.cc"
    path, source = read_source(root, rel)
    marker = "PORTABLE_COMPACT_TAB_VISIBILITY_TUNING"
    if marker in source:
        required = (
            "IsPortableCompactUiEnabled()) ? (",
            " - 2) : (",
            "IsPortableCompactUiEnabled()) ? 1 : (",
            "gfx::Insets::VH(3, 4)",
        )
        for item in required:
            if item not in source:
                raise RuntimeError(f"{rel}: compact tab tuning is incomplete: {item}")
        return

    # The first portable UI post-processor has already wrapped these values
    # in the runtime compact-mode preference. Tune only those generated arms.
    tab_height = re.compile(
        r"(?ms)(case\s+TAB_HEIGHT\s*:\s*\{?.*?return\s+"
        r"\(!touch_ui\s*&&\s*IsPortableCompactUiEnabled\(\)\)\s*\?\s*\("
        r".*?)(\s-\s*5)(\)\s*:\s*\()"
    )
    matches = list(tab_height.finditer(source))
    if len(matches) != 1:
        raise RuntimeError(
            f"{rel}: expected one compact TAB_HEIGHT '- 5' arm, found {len(matches)}"
        )
    source = tab_height.sub(lambda m: m.group(1) + " - 2" + m.group(3), source, count=1)

    strip_padding = re.compile(
        r"(?ms)(case\s+TAB_STRIP_PADDING\s*:\s*.*?return\s+"
        r"\(!touch_ui\s*&&\s*IsPortableCompactUiEnabled\(\)\)\s*\?\s*)3"
        r"(\s*:\s*\()"
    )
    matches = list(strip_padding.finditer(source))
    if len(matches) != 1:
        raise RuntimeError(
            f"{rel}: expected one compact TAB_STRIP_PADDING '3' arm, found {len(matches)}"
        )
    source = strip_padding.sub(lambda m: m.group(1) + "1" + m.group(2), source, count=1)

    margin_case = re.compile(r"(?ms)(case\s+TOOLBAR_INTERIOR_MARGIN\s*:.*?)(\n\s*case\s+|\n\s*default\s*:)")
    margin_matches = list(margin_case.finditer(source))
    if len(margin_matches) != 1:
        raise RuntimeError(
            f"{rel}: expected one TOOLBAR_INTERIOR_MARGIN case, found {len(margin_matches)}"
        )
    block = margin_matches[0].group(1)
    if block.count("gfx::Insets::VH(5, 4)") != 1:
        raise RuntimeError(f"{rel}: compact TOOLBAR_INTERIOR_MARGIN value was not found exactly once")
    new_block = block.replace("gfx::Insets::VH(5, 4)", "gfx::Insets::VH(3, 4)", 1)
    source = source[:margin_matches[0].start(1)] + new_block + source[margin_matches[0].end(1):]

    insert_anchor = "#include \"chrome/browser/ui/layout_constants.h\"\n"
    if insert_anchor not in source:
        raise RuntimeError(f"{rel}: cannot find include anchor for tuning marker")
    # Keep a marker in the source so a rerun can verify its intended values.
    comment = "// PORTABLE_COMPACT_TAB_VISIBILITY_TUNING: restore label room while keeping the strip compact (-2 DIP).\n"
    source = source.replace(insert_anchor, insert_anchor + comment, 1)
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def apply_bookmark_bar_overlay(root: Path) -> None:
    rel = "chrome/browser/ui/views/frame/browser_view_layout.cc"
    path, source = read_source(root, rel)
    if "PORTABLE_BOOKMARK_BAR_AUTOHIDE_OVERLAY" not in source:
        include_anchor = '#include "chrome/browser/ui/browser.h"\n'
        includes = (
            '#include "chrome/browser/profiles/profile.h"\n'
            '#include "components/bookmarks/common/bookmark_pref_names.h"\n'
            '#include "components/prefs/pref_service.h"\n'
        )
        if include_anchor not in source:
            raise RuntimeError(f"{rel}: browser.h include anchor not found")
        for include in includes.splitlines(keepends=True):
            if include not in source:
                source = source.replace(include_anchor, include_anchor + include, 1)
                include_anchor = include_anchor + include

        # Chromium 141's LayoutBookmarkBar() advances available_bounds.y().
        # Remember the content top and restore it only for the optional
        # auto-hide mode; normal always-visible bars retain stock layout.
        old = '''  if (bookmark_bar_) {
    available_bounds.set_y(
        std::max(toolbar_->bounds().bottom(), available_bounds.y()));
    LayoutBookmarkBar(available_bounds);
  }
'''
        new = '''  // PORTABLE_BOOKMARK_BAR_AUTOHIDE_OVERLAY
  const int portable_bookmark_content_top =
      std::max(toolbar_->bounds().bottom(), available_bounds.y());
  bool portable_bookmark_overlay_enabled = false;
  if (browser_view_ && browser_view_->browser() &&
      browser_view_->browser()->profile()) {
    portable_bookmark_overlay_enabled =
        browser_view_->browser()->profile()->GetPrefs()->GetBoolean(
            bookmarks::prefs::kPortableBookmarkBarAutoHide);
  }
  int portable_bookmark_overlay_height = 0;
  if (bookmark_bar_) {
    available_bounds.set_y(portable_bookmark_content_top);
    LayoutBookmarkBar(available_bounds);
    portable_bookmark_overlay_height = bookmark_bar_->bounds().height();
  }
'''
        source = replace_once_or_present(source, old, new, f"{rel}: bookmark-bar layout")
        end_anchor = "  LayoutInfoBar(available_bounds);\n"
        end_addition = end_anchor + '''  // When the bar is revealed by the auto-hide preference, remove only the
  // bookmark bar's contribution from the content offset. Keep any separator
  // spacing calculated by Chromium. Infobars retain the normal stacked layout.
  if (portable_bookmark_overlay_enabled && bookmark_bar_ &&
      bookmark_bar_->GetVisible() && !IsInfobarVisible() &&
      portable_bookmark_overlay_height > 0) {
    available_bounds.set_y(std::max(
        portable_bookmark_content_top,
        available_bounds.y() - portable_bookmark_overlay_height));
  }
'''
        source = replace_once_or_present(
            source, end_anchor, end_addition, f"{rel}: end of bookmark/info-bar layout"
        )
    else:
        for required in (
            "portable_bookmark_content_top",
            "portable_bookmark_overlay_enabled",
            "portable_bookmark_overlay_height = bookmark_bar_->bounds().height();",
            "available_bounds.y() - portable_bookmark_overlay_height",
            "!IsInfobarVisible()",
        ):
            if required not in source:
                raise RuntimeError(f"{rel}: overlay patch is incomplete: {required}")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: apply_portable_ui_followups.py <chromium-source-root>", file=sys.stderr)
        return 2
    root = Path(sys.argv[1]).resolve()
    try:
        apply_compact_tab_geometry(root)
        apply_bookmark_bar_overlay(root)
    except Exception as exc:  # Fail in build-1 before Ninja rather than ship a partial patch.
        print(f"ERROR applying portable UI follow-ups: {exc}", file=sys.stderr)
        return 1
    print("Applied portable UI follow-ups: bookmark-bar overlay and compact tab visibility tuning.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
