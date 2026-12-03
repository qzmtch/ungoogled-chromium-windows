#!/usr/bin/env python3
"""Move bookmark appearance controls into a dedicated native modal dialog."""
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
        raise RuntimeError(f"{label}: expected exactly one source anchor, found {count}")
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


def ensure_include(source: str, include: str, anchor: str, label: str) -> str:
    if include in source:
        return source
    return replace_once(source, anchor, anchor + include, label)


def verify_dialog_delegate_passkey_api(root: Path) -> None:
    rel = "ui/views/window/dialog_delegate.h"
    _path, source = read_source(root, rel)
    required = (
        "using DdvPassKey = base::PassKey<DialogDelegateView>;",
        "explicit DialogDelegateView(DdvPassKey)",
        "static DdvPassKey CreatePassKey()",
        "friend class ::BookmarkEditorView;",
    )
    for item in required:
        if item not in source:
            raise RuntimeError(
                f"{rel}: expected Chromium 141 DialogDelegateView friend/passkey API; "
                f"missing {item!r}. Refusing an unsafe dialog-constructor rewrite."
            )


def patch_header(root: Path) -> None:
    rel = "chrome/browser/ui/views/bookmarks/bookmark_editor_view.h"
    path, source = read_source(root, rel)
    marker = "PORTABLE_BOOKMARK_APPEARANCE_MODAL_DECLARATIONS"
    if marker not in source:
        if "#include <memory>" not in source:
            include_matches = list(re.finditer(r"(?m)^#include [<\"].+$", source))
            if not include_matches:
                raise RuntimeError(f"{rel}: include block not found")
            at = include_matches[-1].end()
            source = source[:at] + "\n#include <memory>" + source[at:]
        old_decl = "  void TogglePortableBookmarkAppearancePanel();\n"
        new_decl = old_decl + '''  // PORTABLE_BOOKMARK_APPEARANCE_MODAL_DECLARATIONS
  std::unique_ptr<views::View> BuildPortableBookmarkAppearancePanel();
  void OnPortableBookmarkAppearanceDialogClosed();
'''
        source = replace_once(source, old_decl, new_decl, f"{rel}: methods")
        member_anchor = "  raw_ptr<views::MdTextButton> portable_appearance_toggle_ = nullptr;\n"
        member_new = member_anchor + "  bool portable_appearance_dialog_open_ = false;\n"
        source = replace_once(source, member_anchor, member_new, f"{rel}: dialog state")
    else:
        for required in (
            "BuildPortableBookmarkAppearancePanel();",
            "OnPortableBookmarkAppearanceDialogClosed();",
            "portable_appearance_dialog_open_ = false;",
        ):
            if required not in source:
                raise RuntimeError(f"{rel}: incomplete modal declarations: {required}")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def dialog_class_code() -> str:
    return r'''namespace {
// PORTABLE_BOOKMARK_APPEARANCE_MODAL_DIALOG
class PortableBookmarkAppearanceDialog final
    : public views::DialogDelegateView {
 public:
  PortableBookmarkAppearanceDialog(
      views::DialogDelegateView::DdvPassKey pass_key,
      std::unique_ptr<views::View> controls,
      base::RepeatingCallback<bool()> save_callback,
      base::OnceClosure close_callback)
      : views::DialogDelegateView(std::move(pass_key)) {
    SetTitle(u"Оформление закладки");
    SetModalType(ui::mojom::ModalType::kWindow);
    SetCanResize(true);
    SetButtons(static_cast<int>(ui::mojom::DialogButton::kOk) |
               static_cast<int>(ui::mojom::DialogButton::kCancel));
    SetButtonLabel(ui::mojom::DialogButton::kOk, u"Сохранить");
    SetButtonLabel(ui::mojom::DialogButton::kCancel, u"Отмена");
    SetAcceptCallbackWithClose(std::move(save_callback));
    SetCloseCallback(std::move(close_callback));
    auto* layout = SetLayoutManager(std::make_unique<views::BoxLayout>(
        views::BoxLayout::Orientation::kVertical, gfx::Insets(12), 0));
    auto scroll_view = std::make_unique<views::ScrollView>();
    scroll_view->ClipHeightTo(220, 430);
    scroll_view->SetContents(std::move(controls));
    layout->SetFlexForView(AddChildView(std::move(scroll_view)), 1);
    SetPreferredSize(gfx::Size(580, 560));
  }
};
}  // namespace
'''


def build_controls_method_from_old_init(old_method: str) -> str:
    signature = "void BookmarkEditorView::InitPortableBookmarkAppearance()"
    if not old_method.startswith(signature):
        raise RuntimeError("Unexpected InitPortableBookmarkAppearance() signature")
    # The current controls initializer is generated by apply_portable_bookmark_appearance.py.
    button_block = '''  portable_appearance_toggle_ = AddChildView(
      std::make_unique<views::MdTextButton>(
          base::BindRepeating(
              &BookmarkEditorView::TogglePortableBookmarkAppearancePanel,
              base::Unretained(this)),
          u"Оформление закладки"));
'''
    if old_method.count(button_block) != 1:
        raise RuntimeError("InitPortableBookmarkAppearance(): expected one inline appearance button block")
    method = old_method.replace(button_block, "", 1)
    panel_block = '''  portable_appearance_panel_ =
      AddChildView(std::make_unique<views::View>());
'''
    replacement_panel = '''  auto panel = std::make_unique<views::View>();
  portable_appearance_panel_ = panel.get();
'''
    if method.count(panel_block) != 1:
        raise RuntimeError("InitPortableBookmarkAppearance(): panel creation anchor not found")
    method = method.replace(panel_block, replacement_panel, 1)
    styling_start = method.find("  const bool has_styling =")
    if styling_start < 0:
        raise RuntimeError("InitPortableBookmarkAppearance(): has_styling block not found")
    closing = "  portable_appearance_panel_->SetVisible(has_styling);"
    styling_end = method.find(closing, styling_start)
    if styling_end < 0:
        raise RuntimeError("InitPortableBookmarkAppearance(): visibility assignment not found")
    styling_end += len(closing)
    method = method[:styling_start] + "  return panel;" + method[styling_end:]
    method = method.replace(signature, "std::unique_ptr<views::View> BookmarkEditorView::BuildPortableBookmarkAppearancePanel()", 1)
    guard_old = '''  if (details_.type != BookmarkEditor::EditDetails::EXISTING_NODE ||
      !details_.existing_node) {
    return;
  }
'''
    guard_new = '''  if (details_.type != BookmarkEditor::EditDetails::EXISTING_NODE ||
      !details_.existing_node) {
    return nullptr;
  }
'''
    if method.count(guard_old) != 1:
        raise RuntimeError("Build controls: existing-node guard not found")
    method = method.replace(guard_old, guard_new, 1)
    method = method.replace(
        "// PORTABLE_BOOKMARK_APPEARANCE_EDITOR_METHODS",
        "// PORTABLE_BOOKMARK_APPEARANCE_BUILD_CONTROLS",
        1,
    )
    if "return panel;" not in method or "AddChildView(std::make_unique<views::MdTextButton>" in method:
        raise RuntimeError("Build controls transformation did not complete safely")
    return method


def patch_source(root: Path) -> None:
    rel = "chrome/browser/ui/views/bookmarks/bookmark_editor_view.cc"
    path, source = read_source(root, rel)
    include_anchor = '#include "base/functional/bind.h"\n'
    for include in (
        '#include "base/functional/callback.h"\n',
        '#include "ui/gfx/geometry/size.h"\n',
        '#include "ui/base/mojom/dialog_button.mojom.h"\n',
        '#include "ui/base/mojom/ui_base_types.mojom-shared.h"\n',
        '#include "ui/views/controls/scroll_view.h"\n',
        '#include "ui/views/window/dialog_delegate.h"\n',
        '#include "ui/views/layout/box_layout.h"\n',
        '#include "ui/views/widget/widget.h"\n',
    ):
        source = ensure_include(source, include, include_anchor,
                                f"{rel}: {include.strip()}")
    class_marker = "PORTABLE_BOOKMARK_APPEARANCE_MODAL_DIALOG"
    if class_marker not in source:
        using_anchor = "using bookmarks::BookmarkNode;\n"
        source = replace_once(source, using_anchor,
                              using_anchor + "\n" + dialog_class_code() + "\n",
                              f"{rel}: dialog class")
    build_marker = "PORTABLE_BOOKMARK_APPEARANCE_BUILD_CONTROLS"
    init_sig = "void BookmarkEditorView::InitPortableBookmarkAppearance() {"
    toggle_sig = "void BookmarkEditorView::TogglePortableBookmarkAppearancePanel() {"
    init_start, init_end = find_function_bounds(source, init_sig,
                                                 f"{rel}: InitPortableBookmarkAppearance")
    old_init = source[init_start:init_end]
    if build_marker not in source:
        if "std::unique_ptr<views::View> BookmarkEditorView::BuildPortableBookmarkAppearancePanel()" in source:
            raise RuntimeError(f"{rel}: modal controls method exists without its idempotency marker")
        build_method = build_controls_method_from_old_init(old_init)
        build_method = "// PORTABLE_BOOKMARK_APPEARANCE_BUILD_CONTROLS\n" + build_method
        init_method = r'''// PORTABLE_BOOKMARK_APPEARANCE_BUTTON_ONLY
void BookmarkEditorView::InitPortableBookmarkAppearance() {
  if (details_.type != BookmarkEditor::EditDetails::EXISTING_NODE ||
      !details_.existing_node) {
    return;
  }
  portable_appearance_toggle_ = AddChildView(
      std::make_unique<views::MdTextButton>(
          base::BindRepeating(
              &BookmarkEditorView::TogglePortableBookmarkAppearancePanel,
              base::Unretained(this)),
          u"Оформление…"));
}
'''
        source = source[:init_start] + init_method + "\n" + build_method + source[init_end:]
    elif "std::unique_ptr<views::View> BookmarkEditorView::BuildPortableBookmarkAppearancePanel()" not in source:
        raise RuntimeError(f"{rel}: modal controls marker exists without its method")
    if "PORTABLE_BOOKMARK_APPEARANCE_MODAL_TOGGLE" not in source:
        toggle_start, toggle_end = find_function_bounds(
            source, toggle_sig, f"{rel}: TogglePortableBookmarkAppearancePanel")
        new_toggle = r'''// PORTABLE_BOOKMARK_APPEARANCE_MODAL_TOGGLE
void BookmarkEditorView::TogglePortableBookmarkAppearancePanel() {
  if (portable_appearance_dialog_open_ || !details_.existing_node || !GetWidget()) {
    return;
  }
  std::unique_ptr<views::View> controls =
      BuildPortableBookmarkAppearancePanel();
  if (!controls) {
    return;
  }
  portable_appearance_dialog_open_ = true;
  // BookmarkEditorView is an existing DialogDelegateView friend in Chromium 141.
  // Create the private passkey here, in the authorized friend member function,
  // then pass it to the separate dialog subclass.
  auto* dialog = new PortableBookmarkAppearanceDialog(
      views::DialogDelegateView::CreatePassKey(),
      std::move(controls),
      base::BindRepeating(
          &BookmarkEditorView::SavePortableBookmarkAppearance,
          base::Unretained(this)),
      base::BindOnce(
          &BookmarkEditorView::OnPortableBookmarkAppearanceDialogClosed,
          base::Unretained(this)));
  views::Widget* widget = views::DialogDelegate::CreateDialogWidget(
      dialog, GetWidget()->GetNativeWindow(), GetWidget()->GetNativeView());
  widget->Show();
  widget->Activate();
}
void BookmarkEditorView::OnPortableBookmarkAppearanceDialogClosed() {
  portable_appearance_dialog_open_ = false;
  portable_appearance_panel_ = nullptr;
  portable_show_icon_ = nullptr;
  portable_show_text_ = nullptr;
  portable_bold_ = nullptr;
  portable_italic_ = nullptr;
  portable_shadow_ = nullptr;
  portable_text_color_ = nullptr;
  portable_background_color_ = nullptr;
  portable_font_size_ = nullptr;
  portable_corner_radius_ = nullptr;
  portable_border_color_ = nullptr;
  portable_border_width_ = nullptr;
  portable_padding_ = nullptr;
  portable_icon_path_ = nullptr;
}
'''
        source = source[:toggle_start] + new_toggle + source[toggle_end:]
    required = (
        "BuildPortableBookmarkAppearancePanel()",
        "PORTABLE_BOOKMARK_APPEARANCE_MODAL_DIALOG",
        "PORTABLE_BOOKMARK_APPEARANCE_BUTTON_ONLY",
        "PORTABLE_BOOKMARK_APPEARANCE_MODAL_TOGGLE",
        "CreateDialogWidget(",
        "SetAcceptCallbackWithClose(",
        "SetCloseCallback(",
        "ClipHeightTo(220, 430)",
        "views::DialogDelegateView::DdvPassKey pass_key",
        ": views::DialogDelegateView(std::move(pass_key))",
        "views::DialogDelegateView::CreatePassKey(),",
    )
    for item in required:
        if item not in source:
            raise RuntimeError(f"{rel}: modal editor transformation incomplete: {item}")
    if "portable_appearance_panel_ =\n      AddChildView(std::make_unique<views::View>());" in source:
        raise RuntimeError(f"{rel}: appearance controls are still attached to the main editor")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def main() -> int:
    try:
        if len(sys.argv) != 2:
            raise RuntimeError("Usage: apply_portable_bookmark_editor_window.py <chromium-source-tree>")
        root = Path(sys.argv[1]).resolve()
        if not (root / "chrome/VERSION").is_file():
            raise RuntimeError(f"Not a Chromium source tree: {root}")
        verify_dialog_delegate_passkey_api(root)
        patch_header(root)
        patch_source(root)
        print(
            "Applied separate native bookmark-appearance dialog: compact Edit Bookmark button, "
            "scrollable styling controls, and fixed Save/Cancel actions."
        )
        return 0
    except Exception as exc:
        print(f"ERROR applying portable bookmark editor window: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
