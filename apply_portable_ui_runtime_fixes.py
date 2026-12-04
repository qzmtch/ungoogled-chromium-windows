#!/usr/bin/env python3
"""Apply compact-tab visibility and bookmark-bar auto-hide runtime fixes."""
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


def replace_once(source: str, old: str, new: str, label: str) -> str:
    if new in source:
        return source
    count = source.count(old)
    if count != 1:
        raise RuntimeError(f"{label}: expected exactly one anchor, found {count}")
    return source.replace(old, new, 1)


def find_function_bounds(source: str, signature: str, label: str) -> tuple[int, int]:
    matches = [m.start() for m in re.finditer(re.escape(signature), source)]
    if len(matches) != 1:
        raise RuntimeError(f"{label}: expected one function signature, found {len(matches)}")
    start = matches[0]
    brace = source.find("{", start)
    if brace < 0:
        raise RuntimeError(f"{label}: opening brace not found")
    depth = 0
    state = "code"
    quote = ""
    i = brace
    while i < len(source):
        ch = source[i]
        nxt = source[i + 1] if i + 1 < len(source) else ""
        if state == "code":
            if ch == "/" and nxt == "/":
                state = "line"
                i += 2
                continue
            if ch == "/" and nxt == "*":
                state = "block"
                i += 2
                continue
            if ch in ('"', "'"):
                state, quote = "quote", ch
                i += 1
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return start, i + 1
        elif state == "line":
            if ch == "\n":
                state = "code"
        elif state == "block":
            if ch == "*" and nxt == "/":
                state = "code"
                i += 2
                continue
        else:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                state = "code"
        i += 1
    raise RuntimeError(f"{label}: unbalanced function braces")


def patch_tab_metrics(root: Path) -> None:
    # Keep compact geometry from apply_portable_ui_followups.py. The bug is in
    # Chromium's minimum-height visibility gate, not in the compact geometry.
    rel = "chrome/browser/ui/layout_constants.cc"
    _, source = read_source(root, rel)
    tab_case = re.compile(
        r"(?ms)^[ \t]*case[ \t]+TAB_HEIGHT:[ \t]*(?:\{[ \t]*)?(?:(?!^[ \t]*case[ \t]+).)*?^[ \t]*return[ \t]+([^;]+);"
    )
    matches = list(tab_case.finditer(source))
    if len(matches) != 1 or " - 2) : (" not in matches[0].group(1):
        raise RuntimeError(f"{rel}: expected the established compact TAB_HEIGHT -2 DIP expression")
    strip_case = re.compile(
        r"(?ms)^[ \t]*case[ \t]+TAB_STRIP_PADDING:[ \t]*\n[ \t]*return[ \t]+([^;]+);"
    )
    strip_matches = list(strip_case.finditer(source))
    if len(strip_matches) != 1 or "IsPortableCompactUiEnabled()) ? 1 : (" not in strip_matches[0].group(1):
        raise RuntimeError(f"{rel}: expected the established compact TAB_STRIP_PADDING value of 1")


def patch_tab_visibility_threshold(root: Path) -> None:
    rel = "chrome/browser/ui/views/tabs/tab.cc"
    path, source = read_source(root, rel)
    for include in (
        '#include "chrome/browser/ui/layout_constants.h"\n',
        '#include "ui/base/pointer/touch_ui_controller.h"\n',
    ):
        if include not in source:
            anchor = '#include "chrome/browser/ui/tabs/tab_style.h"\n'
            if anchor not in source:
                raise RuntimeError(f"{rel}: required include anchor missing for {include.strip()}")
            source = source.replace(anchor, include + anchor, 1)
    marker = "PORTABLE_COMPACT_TAB_VISIBILITY_THRESHOLD"
    if marker not in source:
        anchor = "  if (height() < GetLayoutConstant(TAB_HEIGHT)) {\n"
        replacement = (
            "  // PORTABLE_COMPACT_TAB_VISIBILITY_THRESHOLD\n"
            "  // Compact mode shortens the tab by 2 DIP. Compare against that same\n"
            "  // effective height so favicons, alert indicators and close buttons remain\n"
            "  // available instead of treating every compact tab as vertically collapsed.\n"
            "  const int portable_tab_height_tolerance =\n"
            "      !ui::TouchUiController::Get()->touch_ui() &&\n"
            "              IsPortableCompactUiEnabled()\n"
            "          ? 2\n"
            "          : 0;\n"
            "  if (height() <\n"
            "      GetLayoutConstant(TAB_HEIGHT) - portable_tab_height_tolerance) {\n"
        )
        source = replace_once(source, anchor, replacement, f"{rel}: tab visibility threshold")
    else:
        for required in (
            "!ui::TouchUiController::Get()->touch_ui()",
            "IsPortableCompactUiEnabled()",
            "GetLayoutConstant(TAB_HEIGHT) - portable_tab_height_tolerance",
        ):
            if required not in source:
                raise RuntimeError(f"{rel}: compact tab visibility threshold is incomplete: {required}")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def patch_appearance_settings(root: Path) -> None:
    rel = "chrome/browser/resources/settings/appearance_page/appearance_page.html"
    path, source = read_source(root, rel)
    marker = "PORTABLE_BOOKMARK_BAR_AUTOHIDE_SETTINGS_TOGGLE"
    if marker not in source:
        anchor = '''        <settings-toggle-button
            hidden="[[!pageVisibility.bookmarksBar]]"
            pref="{{prefs.bookmark_bar.show_on_all_tabs}}"
            label="$i18n{showBookmarksBar}">
        </settings-toggle-button>
'''
        addition = anchor + '''        <!-- PORTABLE_BOOKMARK_BAR_AUTOHIDE_SETTINGS_TOGGLE -->
        <settings-toggle-button class="hr" id="portableBookmarkBarAutoHide"
            hidden="[[!pageVisibility.bookmarksBar]]"
            pref="{{prefs.bookmark_bar.portable_auto_hide}}"
            label="$i18n{portableBookmarkBarAutoHide}">
        </settings-toggle-button>
'''
        source = replace_once(source, anchor, addition, rel)
    write_if_changed(path, path.read_text(encoding="utf-8"), source)

    rel = "chrome/app/settings_strings.grdp"
    path, source = read_source(root, rel)
    string_id = "IDS_SETTINGS_PORTABLE_BOOKMARK_BAR_AUTOHIDE"
    if string_id not in source:
        closing = "</grit-part>"
        message = '''  <message name="IDS_SETTINGS_PORTABLE_BOOKMARK_BAR_AUTOHIDE" desc="Label for the optional automatic bookmark bar hide setting">
    Автоматически скрывать панель закладок
  </message>
'''
        if source.count(closing) != 1:
            raise RuntimeError(f"{rel}: expected one closing grit-part tag")
        source = source.replace(closing, message + closing, 1)
    write_if_changed(path, path.read_text(encoding="utf-8"), source)

    rel = "chrome/browser/ui/webui/settings/settings_localized_strings_provider.cc"
    path, source = read_source(root, rel)
    key = "portableBookmarkBarAutoHide"
    entry = '      {"portableBookmarkBarAutoHide", IDS_SETTINGS_PORTABLE_BOOKMARK_BAR_AUTOHIDE},\n'
    if key not in source:
        anchor = '      {"showBookmarksBar", IDS_SETTINGS_SHOW_BOOKMARKS_BAR},\n'
        source = replace_once(source, anchor, anchor + entry, rel)
    write_if_changed(path, path.read_text(encoding="utf-8"), source)

    rel = "chrome/browser/extensions/api/settings_private/prefs_util.cc"
    path, source = read_source(root, rel)
    include = '#include "components/bookmarks/common/bookmark_pref_names.h"\n'
    if include not in source:
        anchor = '#include "chrome/common/pref_names.h"\n'
        if anchor not in source:
            raise RuntimeError(f"{rel}: stable include anchor was not found")
        source = source.replace(anchor, include + anchor, 1)
    key = "bookmarks::prefs::kPortableBookmarkBarAutoHide"
    if key not in source:
        pattern = re.compile(
            r"(?m)^(?P<indent>[ \t]*)\(\*s_allowlist\)\[[^\]\n]*kShowBookmarkBar\]\s*=\s*\n"
            r"(?P=indent)[ \t]*settings_api::PrefType::kBoolean;"
        )
        matches = list(pattern.finditer(source))
        if len(matches) != 1:
            raise RuntimeError(
                f"{rel}: expected one kShowBookmarkBar boolean allowlist entry, found {len(matches)}"
            )
        match = matches[0]
        addition = match.group(0) + (
            "\n"
            f"{match.group('indent')}(*s_allowlist)[{key}] =\n"
            f"{match.group('indent')}    settings_api::PrefType::kBoolean;"
        )
        source = source[:match.start()] + addition + source[match.end():]
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def patch_browser_view_header(root: Path) -> None:
    rel = "chrome/browser/ui/views/frame/browser_view.h"
    path, source = read_source(root, rel)
    for include in (
        '#include "components/bookmarks/common/bookmark_pref_names.h"\n',
        '#include "ui/events/event.h"\n',
        '#include "ui/events/event_observer.h"\n',
        '#include "ui/views/event_monitor.h"\n',
    ):
        if include not in source:
            anchor = '#include "ui/views/window/client_view.h"\n'
            if source.count(anchor) != 1:
                raise RuntimeError(f"{rel}: client_view include anchor missing or ambiguous")
            source = source.replace(anchor, include + anchor, 1)
    if "public ui::EventObserver," not in source:
        anchor = "                    public views::ClientView,\n"
        source = replace_once(
            source, anchor, anchor + "                    public ui::EventObserver,\n", rel
        )
    if "void OnEvent(const ui::Event& event) override;" not in source:
        anchor = "  void OnMouseEvent(ui::MouseEvent* event) override;\n"
        if source.count(anchor) != 1:
            raise RuntimeError(f"{rel}: portable OnMouseEvent declaration missing or ambiguous")
        source = source.replace(
            anchor, anchor + "  void OnEvent(const ui::Event& event) override;\n", 1
        )
    auto_method = "void OnPortableBookmarkBarAutoHidePrefChanged();"
    if auto_method not in source:
        anchor = "   void OnPortableCompactUiPrefChanged();\n"
        if source.count(anchor) != 1:
            raise RuntimeError(f"{rel}: compact preference method anchor missing or ambiguous")
        source = source.replace(
            anchor, anchor + "   void OnPortableBookmarkBarAutoHidePrefChanged();\n", 1
        )
    if "portable_bookmark_bar_event_monitor_" not in source:
        anchor = "  bool portable_bookmark_bar_revealed_ = false;\n"
        if source.count(anchor) != 1:
            raise RuntimeError(f"{rel}: bookmark-bar auto-hide state member anchor missing or ambiguous")
        source = source.replace(
            anchor,
            anchor + "  std::unique_ptr<views::EventMonitor> portable_bookmark_bar_event_monitor_;\n",
            1,
        )
    source = source.replace(
        "  raw_ptr<ui::EventTarget> portable_bookmark_bar_event_target_ = nullptr;\n", ""
    )
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def remove_legacy_event_target_registration(source: str, rel: str) -> str:
    """Remove legacy registration without assuming the marker is adjacent."""
    added_sig = "void BrowserView::AddedToWidget() {"
    added_start, added_end = find_function_bounds(source, added_sig, f"{rel}: AddedToWidget")
    added_body = source[added_start:added_end]
    marker = "  // PORTABLE_BOOKMARK_BAR_AUTOHIDE_REGISTER\n"
    legacy_block = '''  if (!portable_bookmark_bar_event_target_ && GetWidget() &&
      GetWidget()->GetNativeView()) {
    portable_bookmark_bar_event_target_ = GetWidget()->GetNativeView();
    portable_bookmark_bar_event_target_->AddPreTargetHandler(this);
  }
'''
    marker_count = added_body.count(marker)
    legacy_count = added_body.count(legacy_block)
    if marker_count == 0 and legacy_count == 0:
        return source
    if marker_count != 1 or legacy_count != 1:
        raise RuntimeError(
            f"{rel}: legacy EventTarget registration is incomplete or ambiguous "
            f"(marker={marker_count}, registration={legacy_count}); refusing partial migration"
        )
    added_body = added_body.replace(marker, "", 1)
    added_body = added_body.replace(legacy_block, "", 1)
    return source[:added_start] + added_body + source[added_end:]


def patch_browser_view_source(root: Path) -> None:
    rel = "chrome/browser/ui/views/frame/browser_view.cc"
    path, source = read_source(root, rel)
    for include in (
        '#include "ui/events/event.h"\n',
        '#include "ui/events/event_observer.h"\n',
        '#include "ui/views/event_monitor.h"\n',
    ):
        if include not in source:
            anchor = '#include "chrome/browser/profiles/profile.h"\n'
            if source.count(anchor) != 1:
                raise RuntimeError(f"{rel}: profile include anchor missing or ambiguous")
            source = source.replace(anchor, anchor + include, 1)

    init_sig = "void BrowserView::InitializePortableCompactUiPref() {"
    init_start, init_end = find_function_bounds(source, init_sig, f"{rel}: InitializePortableCompactUiPref")
    init_body = source[init_start:init_end]
    if "kPortableBookmarkBarAutoHide" not in init_body:
        marker = "  OnPortableCompactUiPrefChanged();\n"
        if init_body.count(marker) != 1:
            raise RuntimeError(f"{rel}: compact pref initialization callback anchor missing")
        addition = '''  portable_compact_ui_pref_change_registrar_.Add(
      bookmarks::prefs::kPortableBookmarkBarAutoHide,
      base::BindRepeating(
          &BrowserView::OnPortableBookmarkBarAutoHidePrefChanged,
          base::Unretained(this)));
  OnPortableCompactUiPrefChanged();
  OnPortableBookmarkBarAutoHidePrefChanged();
'''
        init_body = init_body.replace(marker, addition, 1)
        source = source[:init_start] + init_body + source[init_end:]

    auto_callback_marker = "PORTABLE_BOOKMARK_BAR_AUTOHIDE_PREF_CALLBACK"
    if auto_callback_marker not in source:
        compact_sig = "void BrowserView::OnPortableCompactUiPrefChanged() {"
        compact_start, _ = find_function_bounds(
            source, compact_sig, f"{rel}: OnPortableCompactUiPrefChanged"
        )
        callback = '''// PORTABLE_BOOKMARK_BAR_AUTOHIDE_PREF_CALLBACK
void BrowserView::OnPortableBookmarkBarAutoHidePrefChanged() {
  if (!browser_ || !bookmark_bar_view_) {
    return;
  }
  const bool auto_hide = browser_->GetProfile()->GetPrefs()->GetBoolean(
      bookmarks::prefs::kPortableBookmarkBarAutoHide);
  const BookmarkBar::State requested_state = bookmark_bar_state();
  portable_bookmark_bar_revealed_ = false;
  bookmark_bar_view_->SetBookmarkBarState(
      requested_state == BookmarkBar::SHOW && auto_hide
          ? BookmarkBar::HIDDEN
          : requested_state,
      BookmarkBar::DONT_ANIMATE_STATE_CHANGE);
  PreferredSizeChanged();
  InvalidateLayout();
}
'''
        source = source[:compact_start] + callback + source[compact_start:]

    event_marker = "PORTABLE_BOOKMARK_BAR_AUTOHIDE_EVENT_MONITOR"
    if event_marker not in source:
        on_mouse_sig = "void BrowserView::OnMouseEvent(ui::MouseEvent* event) {"
        on_mouse_start, _ = find_function_bounds(source, on_mouse_sig, f"{rel}: OnMouseEvent")
        on_event = '''void BrowserView::OnEvent(const ui::Event& event) {
  // PORTABLE_BOOKMARK_BAR_AUTOHIDE_EVENT_MONITOR
  if (!event.IsMouseEvent() ||
      (event.type() != ui::EventType::kMouseMoved &&
       event.type() != ui::EventType::kMouseEntered &&
       event.type() != ui::EventType::kMouseExited)) {
    return;
  }
  if (!browser_ || !bookmark_bar_view_ ||
      !portable_bookmark_bar_event_monitor_ ||
      !browser_->GetProfile()->GetPrefs()->GetBoolean(
          bookmarks::prefs::kPortableBookmarkBarAutoHide) ||
      bookmark_bar_state() != BookmarkBar::SHOW) {
    return;
  }
  const gfx::Point screen_point =
      portable_bookmark_bar_event_monitor_->GetLastMouseLocation();
  LocationBarView* location_bar = GetLocationBarView();
  if (!location_bar) {
    return;
  }
  const gfx::Rect location_bounds = location_bar->GetBoundsInScreen();
  const gfx::Rect bookmark_bounds = bookmark_bar_view_->GetBoundsInScreen();
  const bool pointer_in_location = location_bounds.Contains(screen_point);
  const bool pointer_in_bookmarks = bookmark_bar_view_->GetVisible() &&
                                    bookmark_bounds.Contains(screen_point);
  // Allow the short vertical transition between the address field and the
  // bookmark bar, but close when the pointer leaves the browser window or
  // moves into tabs/content instead of the bookmark bar.
  const int transition_bottom =
      bookmark_bar_view_->GetVisible()
          ? std::max(bookmark_bounds.bottom(), location_bounds.bottom() + 56)
          : location_bounds.bottom() + 56;
  const bool pointer_in_transition =
      GetBoundsInScreen().Contains(screen_point) &&
      screen_point.y() >= location_bounds.bottom() &&
      screen_point.y() <= transition_bottom;
  const bool should_reveal =
      pointer_in_location ||
      (portable_bookmark_bar_revealed_ &&
       (pointer_in_bookmarks || pointer_in_transition));
  if (should_reveal == portable_bookmark_bar_revealed_) {
    return;
  }
  portable_bookmark_bar_revealed_ = should_reveal;
  bookmark_bar_view_->SetBookmarkBarState(
      should_reveal ? BookmarkBar::SHOW : BookmarkBar::HIDDEN,
      BookmarkBar::ANIMATE_STATE_CHANGE);
  InvalidateLayout();
}
'''
        source = source[:on_mouse_start] + on_event + source[on_mouse_start:]

    source = remove_legacy_event_target_registration(source, rel)
    old_unregister = '''  // PORTABLE_BOOKMARK_BAR_AUTOHIDE_UNREGISTER
  if (portable_bookmark_bar_event_target_) {
    portable_bookmark_bar_event_target_->RemovePreTargetHandler(this);
    portable_bookmark_bar_event_target_ = nullptr;
  }
'''
    if old_unregister in source:
        source = source.replace(old_unregister, "", 1)
    elif "PORTABLE_BOOKMARK_BAR_AUTOHIDE_UNREGISTER" in source:
        raise RuntimeError(f"{rel}: old EventTarget unregister block changed; refusing partial migration")
    if "portable_bookmark_bar_event_target_" in source:
        raise RuntimeError(f"{rel}: legacy EventTarget member reference remains after migration")

    added_sig = "void BrowserView::AddedToWidget() {"
    added_start, added_end = find_function_bounds(source, added_sig, f"{rel}: AddedToWidget")
    added_body = source[added_start:added_end]
    monitor_create = '''  if (!portable_bookmark_bar_event_monitor_ && GetWidget() &&
      GetWidget()->GetNativeWindow()) {
    portable_bookmark_bar_event_monitor_ =
        views::EventMonitor::CreateWindowMonitor(
            this, GetWidget()->GetNativeWindow(),
            {ui::EventType::kMouseMoved, ui::EventType::kMouseEntered,
             ui::EventType::kMouseExited});
  }
'''
    if "CreateWindowMonitor(" not in added_body:
        init_anchor = "  InitializePortableCompactUiPref();\n"
        if added_body.count(init_anchor) != 1:
            raise RuntimeError(f"{rel}: AddedToWidget compact-pref anchor missing")
        added_body = added_body.replace(init_anchor, init_anchor + monitor_create, 1)
        source = source[:added_start] + added_body + source[added_end:]

    removed_sig = "void BrowserView::RemovedFromWidget() {"
    removed_start, removed_end = find_function_bounds(source, removed_sig, f"{rel}: RemovedFromWidget")
    removed_body = source[removed_start:removed_end]
    reset_line = "  portable_bookmark_bar_event_monitor_.reset();\n"
    if reset_line not in removed_body:
        removed_body = removed_body.replace(removed_sig + "\n", removed_sig + "\n" + reset_line, 1)
        source = source[:removed_start] + removed_body + source[removed_end:]

    compact_sig = "void BrowserView::OnPortableCompactUiPrefChanged() {"
    compact_start, compact_end = find_function_bounds(
        source, compact_sig, f"{rel}: OnPortableCompactUiPrefChanged"
    )
    compact_body = source[compact_start:compact_end]
    refresh_marker = "PORTABLE_COMPACT_TAB_CHILD_LAYOUT_REFRESH"
    old_refresh = '''  // PORTABLE_COMPACT_TAB_CHILD_LAYOUT_REFRESH
  if (tab_strip_region_view_) {
    tab_strip_region_view_->PreferredSizeChanged();
    tab_strip_region_view_->InvalidateLayout();
    if (TabStrip* portable_tab_strip = tabstrip()) {
      portable_tab_strip->PreferredSizeChanged();
      portable_tab_strip->InvalidateLayout();
    }
  }
'''
    new_refresh = '''  // PORTABLE_COMPACT_TAB_CHILD_LAYOUT_REFRESH
  // PreferredSizeChanged() is protected on View and cannot be called on child
  // View instances from BrowserView. InvalidateLayout() is public and marks
  // each child and all of its ancestors for a relayout.
  if (tab_strip_region_view_) {
    tab_strip_region_view_->InvalidateLayout();
    if (TabStrip* portable_tab_strip = tabstrip()) {
      portable_tab_strip->InvalidateLayout();
    }
  }
'''
    if old_refresh in compact_body:
        compact_body = compact_body.replace(old_refresh, new_refresh, 1)
        source = source[:compact_start] + compact_body + source[compact_end:]
    elif new_refresh not in compact_body:
        if refresh_marker in compact_body:
            raise RuntimeError(f"{rel}: compact child-layout refresh block is present but unrecognized")
        anchor = "  InvalidateLayout();\n"
        if compact_body.count(anchor) != 1:
            raise RuntimeError(f"{rel}: compact callback invalidate anchor missing")
        compact_body = compact_body.replace(anchor, anchor + new_refresh, 1)
        source = source[:compact_start] + compact_body + source[compact_end:]

    required_runtime_markers = (
        "PORTABLE_BOOKMARK_BAR_AUTOHIDE_PREF_CALLBACK",
        "PORTABLE_BOOKMARK_BAR_AUTOHIDE_EVENT_MONITOR",
        "CreateWindowMonitor(",
        "portable_bookmark_bar_event_monitor_.reset();",
        "PORTABLE_COMPACT_TAB_CHILD_LAYOUT_REFRESH",
    )
    for required in required_runtime_markers:
        if required not in source:
            raise RuntimeError(f"{rel}: runtime auto-hide/compact patch is incomplete: {required}")
    if "tab_strip_region_view_->PreferredSizeChanged()" in source or "portable_tab_strip->PreferredSizeChanged()" in source:
        raise RuntimeError(f"{rel}: illegal protected PreferredSizeChanged() calls remain on child Views")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def main() -> int:
    try:
        if len(sys.argv) != 2:
            raise RuntimeError("Usage: apply_portable_ui_runtime_fixes.py <chromium-source-tree>")
        root = Path(sys.argv[1]).resolve()
        if not (root / "chrome/VERSION").is_file():
            raise RuntimeError(f"Not a Chromium source tree: {root}")
        patch_tab_metrics(root)
        patch_tab_visibility_threshold(root)
        patch_appearance_settings(root)
        patch_browser_view_header(root)
        patch_browser_view_source(root)
        print(
            "Applied portable UI runtime fixes: compact tab control visibility, tab-strip layout refresh, "
            "Appearance auto-hide setting, and window-wide bookmark-bar reveal monitoring."
        )
        return 0
    except Exception as exc:
        print(f"ERROR applying portable UI runtime fixes: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
