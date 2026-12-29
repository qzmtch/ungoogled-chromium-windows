#!/usr/bin/env python3
"""Add per-bookmark appearance controls to Chromium's native Edit Bookmark dialog."""
from __future__ import annotations

import re
import sys
from pathlib import Path


META_PREFIX = "portable.appearance."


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


def add_include(source: str, include: str, anchor: str, label: str) -> str:
    if include in source:
        return source
    if source.count(anchor) != 1:
        raise RuntimeError(f"{label}: include anchor is missing or ambiguous")
    return source.replace(anchor, anchor + include, 1)


def find_function_bounds(source: str, signature: str, label: str) -> tuple[int, int]:
    starts = [m.start() for m in re.finditer(re.escape(signature), source)]
    if len(starts) != 1:
        raise RuntimeError(f"{label}: expected one function signature, found {len(starts)}")
    start = starts[0]
    brace = source.find("{", start + len(signature))
    if brace < 0:
        raise RuntimeError(f"{label}: opening brace was not found")

    depth = 0
    i = brace
    state = "code"
    quote = ""
    while i < len(source):
        ch = source[i]
        nxt = source[i + 1] if i + 1 < len(source) else ""
        if state == "code":
            if ch == "/" and nxt == "/":
                state = "line_comment"
                i += 2
                continue
            if ch == "/" and nxt == "*":
                state = "block_comment"
                i += 2
                continue
            if ch in ('"', "'"):
                quote = ch
                state = "quoted"
                i += 1
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return start, i + 1
        elif state == "line_comment":
            if ch == "\n":
                state = "code"
        elif state == "block_comment":
            if ch == "*" and nxt == "/":
                state = "code"
                i += 2
                continue
        elif state == "quoted":
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                state = "code"
        i += 1
    raise RuntimeError(f"{label}: function body braces are unbalanced")


def find_matching_brace(source: str, open_brace: int, label: str) -> int:
    depth = 0
    i = open_brace
    state = "code"
    quote = ""
    while i < len(source):
        ch = source[i]
        nxt = source[i + 1] if i + 1 < len(source) else ""
        if state == "code":
            if ch == "/" and nxt == "/":
                state = "line_comment"
                i += 2
                continue
            if ch == "/" and nxt == "*":
                state = "block_comment"
                i += 2
                continue
            if ch in ('"', "'"):
                quote = ch
                state = "quoted"
                i += 1
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return i
        elif state == "line_comment":
            if ch == "\n":
                state = "code"
        elif state == "block_comment":
            if ch == "*" and nxt == "/":
                state = "code"
                i += 2
                continue
        elif state == "quoted":
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                state = "code"
        i += 1
    raise RuntimeError(f"{label}: matching closing brace was not found")


def insert_public_class_method(
    source: str, class_name: str, marker: str, method_code: str, label: str
) -> str:
    if marker in source:
        return source
    class_match = re.search(
        rf"(?m)^class {re.escape(class_name)}(?:\s+final)?\s*:", source
    )
    if not class_match:
        raise RuntimeError(f"{label}: class {class_name} was not found")
    class_start = class_match.start()
    open_brace = source.find("{", class_match.end())
    if open_brace < 0:
        raise RuntimeError(f"{label}: class {class_name} opening brace was not found")
    class_end = find_matching_brace(source, open_brace, f"{label}: {class_name}")
    # Some Chromium revisions expose this helper class without a private section.
    # Insert before the first private section when present, otherwise before the
    # class closing brace (the method remains public).
    private_matches = list(
        re.finditer(r"(?m)^[ \t]*private:[ \t]*$", source[class_start:class_end])
    )
    insert_at = (
        class_start + private_matches[0].start()
        if private_matches
        else class_end
    )
    return source[:insert_at] + method_code + source[insert_at:]


def patch_editor_header(root: Path) -> None:
    rel = "chrome/browser/ui/views/bookmarks/bookmark_editor_view.h"
    path, source = read_source(root, rel)
    if "PORTABLE_BOOKMARK_APPEARANCE_DECLARATIONS" not in source:
        source = add_include(
            source,
            "class Checkbox;\nclass MdTextButton;\nclass View;\n",
            "namespace views {\nclass LabelButton;\n",
            f"{rel}: Views forward declarations",
        )
        method_anchor = "  void AddLabels();\n"
        methods = '''  void AddLabels();

  // PORTABLE_BOOKMARK_APPEARANCE_DECLARATIONS
  void InitPortableBookmarkAppearance();
  bool SavePortableBookmarkAppearance();
  void TogglePortableBookmarkAppearancePanel();
'''
        source = replace_once_or_present(source, method_anchor, methods, f"{rel}: methods")
        member_anchor = "  raw_ptr<views::Textfield> title_tf_ = nullptr;\n"
        members = '''  raw_ptr<views::Textfield> title_tf_ = nullptr;

  // PORTABLE_BOOKMARK_APPEARANCE_CONTROLS
  raw_ptr<views::MdTextButton> portable_appearance_toggle_ = nullptr;
  raw_ptr<views::View> portable_appearance_panel_ = nullptr;
  raw_ptr<views::Checkbox> portable_show_icon_ = nullptr;
  raw_ptr<views::Checkbox> portable_show_text_ = nullptr;
  raw_ptr<views::Checkbox> portable_bold_ = nullptr;
  raw_ptr<views::Checkbox> portable_italic_ = nullptr;
  raw_ptr<views::Checkbox> portable_shadow_ = nullptr;
  raw_ptr<views::Textfield> portable_text_color_ = nullptr;
  raw_ptr<views::Textfield> portable_background_color_ = nullptr;
  raw_ptr<views::Textfield> portable_font_size_ = nullptr;
  raw_ptr<views::Textfield> portable_corner_radius_ = nullptr;
  raw_ptr<views::Textfield> portable_border_color_ = nullptr;
  raw_ptr<views::Textfield> portable_border_width_ = nullptr;
  raw_ptr<views::Textfield> portable_padding_ = nullptr;
  raw_ptr<views::Textfield> portable_icon_path_ = nullptr;
'''
        source = replace_once_or_present(
            source, member_anchor, members, f"{rel}: appearance control members"
        )
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def patch_editor_source(root: Path) -> None:
    rel = "chrome/browser/ui/views/bookmarks/bookmark_editor_view.cc"
    path, source = read_source(root, rel)
    header_anchor = '#include "base/functional/bind.h"\n'
    for include in (
        '#include "base/files/file_path.h"\n',
        '#include "base/files/file_util.h"\n',
        '#include "base/strings/string_number_conversions.h"\n',
        '#include "base/strings/utf_string_conversions.h"\n',
        '#include "base/strings/string_util.h"\n',
        '#include "ui/gfx/geometry/insets.h"\n',
        '#include "ui/views/controls/button/checkbox.h"\n',
        '#include "ui/views/controls/button/md_text_button.h"\n',
    ):
        source = add_include(source, include, '#include "base/functional/bind.h"\n',
                             f"{rel}: {include.strip()}")

    if "PORTABLE_BOOKMARK_APPEARANCE_EDITOR_METHODS" not in source:
        method_code = r'''// PORTABLE_BOOKMARK_APPEARANCE_EDITOR_METHODS
void BookmarkEditorView::TogglePortableBookmarkAppearancePanel() {
  if (!portable_appearance_panel_) {
    return;
  }
  portable_appearance_panel_->SetVisible(
      !portable_appearance_panel_->GetVisible());
  PreferredSizeChanged();
}

void BookmarkEditorView::InitPortableBookmarkAppearance() {
  if (details_.type != BookmarkEditor::EditDetails::EXISTING_NODE ||
      !details_.existing_node) {
    return;
  }
  const BookmarkNode* node = details_.existing_node;
  auto read_value = [node](const char* key) {
    std::string value;
    node->GetMetaInfo(key, &value);
    return value;
  };
  auto read_bool = [&read_value](const char* key, bool fallback) {
    const std::string value = read_value(key);
    return value.empty() ? fallback : value == "1";
  };

  portable_appearance_toggle_ = AddChildView(
      std::make_unique<views::MdTextButton>(
          base::BindRepeating(
              &BookmarkEditorView::TogglePortableBookmarkAppearancePanel,
              base::Unretained(this)),
          u"Оформление закладки"));
  portable_appearance_panel_ =
      AddChildView(std::make_unique<views::View>());
  portable_appearance_panel_->SetLayoutManager(
      std::make_unique<views::BoxLayout>(
          views::BoxLayout::Orientation::kVertical, gfx::Insets(4), 4));

  portable_show_icon_ = portable_appearance_panel_->AddChildView(
      std::make_unique<views::Checkbox>(u"Показывать иконку"));
  portable_show_text_ = portable_appearance_panel_->AddChildView(
      std::make_unique<views::Checkbox>(u"Показывать текст"));
  portable_bold_ = portable_appearance_panel_->AddChildView(
      std::make_unique<views::Checkbox>(u"Жирный шрифт"));
  portable_italic_ = portable_appearance_panel_->AddChildView(
      std::make_unique<views::Checkbox>(u"Курсив"));
  portable_shadow_ = portable_appearance_panel_->AddChildView(
      std::make_unique<views::Checkbox>(u"Чёрная тень текста (-2, 0)"));

  auto add_field = [this](const std::u16string& label) {
    auto field = std::make_unique<views::Textfield>();
    field->SetAccessibleName(label);
    field->SetPlaceholderText(label);
    field->SetPreferredSize(gfx::Size(260, 28));
    return portable_appearance_panel_->AddChildView(std::move(field));
  };
  portable_text_color_ = add_field(u"Цвет текста: #RRGGBB");
  portable_background_color_ = add_field(u"Цвет фона: #RRGGBB");
  portable_font_size_ = add_field(u"Размер шрифта: 8–24");
  portable_corner_radius_ = add_field(u"Скругление: 0–12");
  portable_border_color_ = add_field(u"Цвет рамки: #RRGGBB");
  portable_border_width_ = add_field(u"Толщина рамки: 0–4");
  portable_padding_ = add_field(u"Внутренний отступ: 0–12");
  portable_icon_path_ = add_field(u"Путь к своей PNG-иконке (пусто — без своей иконки)");

  portable_show_icon_->SetChecked(read_bool("portable.appearance.show_icon", true));
  portable_show_text_->SetChecked(read_bool("portable.appearance.show_text", true));
  portable_bold_->SetChecked(read_bool("portable.appearance.bold", false));
  portable_italic_->SetChecked(read_bool("portable.appearance.italic", false));
  portable_shadow_->SetChecked(read_bool("portable.appearance.shadow", false));
  portable_text_color_->SetText(base::UTF8ToUTF16(read_value("portable.appearance.text_color")));
  portable_background_color_->SetText(base::UTF8ToUTF16(read_value("portable.appearance.background_color")));
  portable_font_size_->SetText(base::UTF8ToUTF16(read_value("portable.appearance.font_size")));
  portable_corner_radius_->SetText(base::UTF8ToUTF16(read_value("portable.appearance.corner_radius")));
  portable_border_color_->SetText(base::UTF8ToUTF16(read_value("portable.appearance.border_color")));
  portable_border_width_->SetText(base::UTF8ToUTF16(read_value("portable.appearance.border_width")));
  portable_padding_->SetText(base::UTF8ToUTF16(read_value("portable.appearance.padding")));

  std::string icon_name = read_value("portable.appearance.icon_file");
  if (!icon_name.empty()) {
    const base::FilePath icon_directory =
        profile_->GetPath().DirName().AppendASCII("BookmarkIcons");
    portable_icon_path_->SetText(
        icon_directory.AppendASCII(icon_name).AsUTF16Unsafe());
  }

  const bool has_styling =
      portable_bold_->GetChecked() || portable_italic_->GetChecked() ||
      portable_shadow_->GetChecked() ||
      !portable_text_color_->GetText().empty() ||
      !portable_background_color_->GetText().empty() ||
      !portable_font_size_->GetText().empty() ||
      !portable_corner_radius_->GetText().empty() ||
      !portable_border_color_->GetText().empty() ||
      !portable_border_width_->GetText().empty() ||
      !portable_padding_->GetText().empty() || !icon_name.empty() ||
      !portable_show_icon_->GetChecked() || !portable_show_text_->GetChecked();
  portable_appearance_panel_->SetVisible(has_styling);
}

bool BookmarkEditorView::SavePortableBookmarkAppearance() {
  if (!portable_appearance_panel_ || !details_.existing_node) {
    return true;
  }
  const BookmarkNode* node = details_.existing_node;
  auto validate_color = [](views::Textfield* field) {
    std::string value = base::UTF16ToUTF8(field->GetText());
    field->SetInvalid(false);
    if (value.empty()) {
      return true;
    }
    if (!value.empty() && value.front() == '#') {
      value.erase(value.begin());
    }
    uint32_t rgb = 0;
    const bool valid = value.size() == 6 && base::HexStringToUInt(value, &rgb);
    field->SetInvalid(!valid);
    return valid;
  };
  auto validate_number = [](views::Textfield* field, int minimum, int maximum) {
    const std::string value = base::UTF16ToUTF8(field->GetText());
    field->SetInvalid(false);
    if (value.empty()) {
      return true;
    }
    int parsed = 0;
    const bool valid = base::StringToInt(value, &parsed) &&
                       parsed >= minimum && parsed <= maximum;
    field->SetInvalid(!valid);
    return valid;
  };
  if (!portable_show_icon_->GetChecked() && !portable_show_text_->GetChecked()) {
    portable_appearance_toggle_->SetTooltipText(
        u"Оставьте включённым отображение иконки или текста");
    return false;
  }
  if (!validate_color(portable_text_color_) ||
      !validate_color(portable_background_color_) ||
      !validate_number(portable_font_size_, 8, 24) ||
      !validate_number(portable_corner_radius_, 0, 12) ||
      !validate_color(portable_border_color_) ||
      !validate_number(portable_border_width_, 0, 4) ||
      !validate_number(portable_padding_, 0, 12)) {
    return false;
  }
  int requested_border_width = 0;
  const std::string requested_border_width_text =
      base::UTF16ToUTF8(portable_border_width_->GetText());
  if (!requested_border_width_text.empty()) {
    base::StringToInt(requested_border_width_text, &requested_border_width);
  }
  if (requested_border_width > 0 && portable_border_color_->GetText().empty()) {
    portable_border_color_->SetInvalid(true);
    return false;
  }

  bookmarks::BookmarkNode::MetaInfoMap updated;
  if (const auto* existing = node->GetMetaInfoMap()) {
    updated = *existing;
  }
  auto set_value = [&updated](const char* key, const std::string& value) {
    if (value.empty()) {
      updated.erase(key);
    } else {
      updated[key] = value;
    }
  };
  auto set_field = [&set_value](const char* key, views::Textfield* field) {
    set_value(key, base::UTF16ToUTF8(field->GetText()));
  };
  set_value("portable.appearance.show_icon", portable_show_icon_->GetChecked() ? "1" : "0");
  set_value("portable.appearance.show_text", portable_show_text_->GetChecked() ? "1" : "0");
  set_value("portable.appearance.bold", portable_bold_->GetChecked() ? "1" : "0");
  set_value("portable.appearance.italic", portable_italic_->GetChecked() ? "1" : "0");
  set_value("portable.appearance.shadow", portable_shadow_->GetChecked() ? "1" : "0");
  set_field("portable.appearance.text_color", portable_text_color_);
  set_field("portable.appearance.background_color", portable_background_color_);
  set_field("portable.appearance.font_size", portable_font_size_);
  set_field("portable.appearance.corner_radius", portable_corner_radius_);
  set_field("portable.appearance.border_color", portable_border_color_);
  set_field("portable.appearance.border_width", portable_border_width_);
  set_field("portable.appearance.padding", portable_padding_);

  const base::FilePath icon_directory =
      profile_->GetPath().DirName().AppendASCII("BookmarkIcons");
  std::string old_icon_name;
  node->GetMetaInfo("portable.appearance.icon_file", &old_icon_name);
  const std::string input_icon = base::UTF16ToUTF8(portable_icon_path_->GetText());
  if (input_icon.empty()) {
    updated.erase("portable.appearance.icon_file");
    if (old_icon_name == base::NumberToString(node->id()) + ".png") {
      base::DeleteFile(icon_directory.AppendASCII(old_icon_name));
    }
  } else {
    const base::FilePath source_icon =
        base::FilePath::FromUTF16Unsafe(portable_icon_path_->GetText());
    const auto icon_size = base::GetFileSize(source_icon);
    std::string png_data;
    const bool is_png_extension =
        source_icon.MatchesExtension(FILE_PATH_LITERAL(".png"));
    if (!source_icon.IsAbsolute() || !is_png_extension || !icon_size ||
        *icon_size < 24 || *icon_size > 2 * 1024 * 1024 ||
        !base::ReadFileToString(source_icon, &png_data) ||
        png_data.size() < 24 ||
        static_cast<unsigned char>(png_data[0]) != 0x89 ||
        png_data.substr(1, 3) != "PNG" || png_data.substr(12, 4) != "IHDR") {
      portable_icon_path_->SetInvalid(true);
      return false;
    }
    auto read_png_dimension = [&png_data](size_t offset) {
      return (static_cast<uint32_t>(static_cast<unsigned char>(png_data[offset])) << 24) |
             (static_cast<uint32_t>(static_cast<unsigned char>(png_data[offset + 1])) << 16) |
             (static_cast<uint32_t>(static_cast<unsigned char>(png_data[offset + 2])) << 8) |
             static_cast<uint32_t>(static_cast<unsigned char>(png_data[offset + 3]));
    };
    const uint32_t png_width = read_png_dimension(16);
    const uint32_t png_height = read_png_dimension(20);
    if (png_width == 0 || png_height == 0 || png_width > 20 || png_height > 20) {
      portable_icon_path_->SetInvalid(true);
      return false;
    }
    portable_icon_path_->SetInvalid(false);
    if (!base::CreateDirectory(icon_directory)) {
      portable_icon_path_->SetInvalid(true);
      return false;
    }
    const std::string icon_name = base::NumberToString(node->id()) + ".png";
    const base::FilePath destination_icon = icon_directory.AppendASCII(icon_name);
    if (source_icon != destination_icon &&
        !base::CopyFile(source_icon, destination_icon)) {
      portable_icon_path_->SetInvalid(true);
      return false;
    }
    set_value("portable.appearance.icon_file", icon_name);
  }

  bb_model_->SetNodeMetaInfoMap(node, updated);
  return true;
}

'''
        # Insert methods before Init() to keep them near the dialog's setup code.
        init_signature = "void BookmarkEditorView::Init() {\n"
        source = replace_once_or_present(
            source, init_signature, method_code + init_signature,
            f"{rel}: appearance method insertion",
        )
        # Add the controls after the regular Name/URL rows in the same dialog.
        init_call_anchor = "    AddLabels();\n  }\n"
        init_call_new = "    AddLabels();\n    InitPortableBookmarkAppearance();\n  }\n"
        source = replace_once_or_present(
            source, init_call_anchor, init_call_new,
            f"{rel}: Edit Bookmark dialog controls",
        )
        apply_signature = "void BookmarkEditorView::ApplyEdits(EditorNode* parent)"
        start, end = find_function_bounds(source, apply_signature, f"{rel}: ApplyEdits")
        body = source[start:end]
        save_anchor = "  DCHECK(bb_model_->loaded());\n"
        save_call = save_anchor + "  if (!SavePortableBookmarkAppearance()) {\n    return;\n  }\n"
        body = replace_once_or_present(body, save_anchor, save_call, f"{rel}: save style metadata")
        source = source[:start] + body + source[end:]
    else:
        for required in (
            "void BookmarkEditorView::InitPortableBookmarkAppearance()",
            "bool BookmarkEditorView::SavePortableBookmarkAppearance()",
            "InitPortableBookmarkAppearance();",
            "SavePortableBookmarkAppearance()",
        ):
            if required not in source:
                raise RuntimeError(f"{rel}: editor appearance patch is incomplete: {required}")

    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def extract_method_declaration(source: str, method_name: str, label: str) -> re.Match[str]:
    pattern = re.compile(
        rf"(?ms)^(?P<indent>[ \t]*)(?:virtual )?void {re.escape(method_name)}\("
        rf"(?P<params>.*?)\)\s*(?P<tail>override;|= 0;|\{{\}})"
    )
    matches = list(pattern.finditer(source))
    if len(matches) != 1:
        raise RuntimeError(
            f"{label}: expected exactly one {method_name} declaration, found {len(matches)}"
        )
    return matches[0]


def add_include_to_include_block(source: str, include: str, label: str) -> str:
    if include in source:
        return source
    matches = list(re.finditer(r"(?m)^#include .+$", source))
    if not matches:
        raise RuntimeError(f"{label}: no include block was found")
    insert_at = matches[-1].end()
    return source[:insert_at] + "\n" + include.rstrip("\n") + source[insert_at:]


def patch_merged_surface_meta_observer(root: Path, bar_header: str) -> str:
    observer_rel = "chrome/browser/bookmarks/bookmark_merged_surface_service_observer.h"
    service_h_rel = "chrome/browser/bookmarks/bookmark_merged_surface_service.h"
    service_cc_rel = "chrome/browser/bookmarks/bookmark_merged_surface_service.cc"

    observer_path, observer_header = read_source(root, observer_rel)
    if "BookmarkMetaInfoChanged(" not in observer_header:
        node_changed = extract_method_declaration(
            observer_header, "BookmarkNodeChanged", f"{observer_rel}: callback"
        )
        indent = node_changed.group("indent")
        params = node_changed.group("params")
        addition = (
            f"\n{indent}// Invoked when bookmark metadata changes.\n"
            f"{indent}virtual void BookmarkMetaInfoChanged({params}) {{}}"
        )
        observer_header = (
            observer_header[:node_changed.end()] + addition + observer_header[node_changed.end():]
        )
    write_if_changed(observer_path, observer_path.read_text(encoding="utf-8"), observer_header)

    service_h_path, service_header = read_source(root, service_h_rel)
    if "BookmarkMetaInfoChanged(" not in service_header:
        node_changed = extract_method_declaration(
            service_header, "BookmarkNodeChanged", f"{service_h_rel}: model observer callback"
        )
        addition = node_changed.group(0).replace(
            "BookmarkNodeChanged", "BookmarkMetaInfoChanged", 1
        )
        service_header = (
            service_header[:node_changed.end()] + "\n" + addition + service_header[node_changed.end():]
        )
    write_if_changed(service_h_path, service_h_path.read_text(encoding="utf-8"), service_header)

    service_cc_path, service_source = read_source(root, service_cc_rel)
    if "BookmarkMergedSurfaceService::BookmarkMetaInfoChanged(" not in service_source:
        signature = "void BookmarkMergedSurfaceService::BookmarkNodeChanged("
        start, end = find_function_bounds(
            service_source, signature, f"{service_cc_rel}: BookmarkNodeChanged"
        )
        original = service_source[start:end]
        brace = original.find("{")
        method_signature = original[:brace].replace(
            "BookmarkNodeChanged", "BookmarkMetaInfoChanged", 1
        )
        callback = (
            method_signature
            + "{\n  for (auto& observer : observers_) {\n"
            + "    observer.BookmarkMetaInfoChanged(node);\n"
            + "  }\n}"
        )
        service_source = service_source[:end] + "\n\n" + callback + service_source[end:]
    write_if_changed(service_cc_path, service_cc_path.read_text(encoding="utf-8"), service_source)

    if "BookmarkMetaInfoChanged(" not in bar_header:
        node_changed = extract_method_declaration(
            bar_header, "BookmarkNodeChanged", "bookmark_bar_view.h: merged observer callback"
        )
        addition = node_changed.group(0).replace(
            "BookmarkNodeChanged", "BookmarkMetaInfoChanged", 1
        )
        bar_header = bar_header[:node_changed.end()] + "\n" + addition + bar_header[node_changed.end():]
    return bar_header


def patch_legacy_bookmark_model_observer(bar_header: str) -> str:
    if "BookmarkMetaInfoChanged(" in bar_header:
        return bar_header
    node_changed = extract_method_declaration(
        bar_header, "BookmarkNodeChanged", "bookmark_bar_view.h: legacy observer callback"
    )
    addition = node_changed.group(0).replace(
        "BookmarkNodeChanged", "BookmarkMetaInfoChanged", 1
    )
    return bar_header[:node_changed.end()] + "\n" + addition + bar_header[node_changed.end():]


def patch_bookmark_bar(root: Path) -> None:
    rel_h = "chrome/browser/ui/views/bookmarks/bookmark_bar_view.h"
    path_h, header = read_source(root, rel_h)
    merged_surface = "BookmarkMergedSurfaceServiceObserver" in header
    if merged_surface:
        header = patch_merged_surface_meta_observer(root, header)
    else:
        header = patch_legacy_bookmark_model_observer(header)
    write_if_changed(path_h, path_h.read_text(encoding="utf-8"), header)

    rel = "chrome/browser/ui/views/bookmarks/bookmark_bar_view.cc"
    path, source = read_source(root, rel)
    main_include = '#include "chrome/browser/ui/views/bookmarks/bookmark_bar_view.h"\n'
    for include in (
        '#include <algorithm>\n',
        '#include <stdint.h>\n',
        '#include "base/containers/span.h"\n',
        '#include "base/files/file_path.h"\n',
        '#include "base/files/file_util.h"\n',
        '#include "base/strings/string_number_conversions.h"\n',
        '#include "base/strings/string_util.h"\n',
        '#include "ui/gfx/font.h"\n',
        '#include "ui/gfx/geometry/size.h"\n',
        '#include "ui/gfx/geometry/vector2d.h"\n',
        '#include "ui/gfx/image/image.h"\n',
        '#include "ui/base/models/image_model.h"\n',
        '#include "ui/gfx/shadow_value.h"\n',
        '#include "third_party/skia/include/core/SkColor.h"\n',
        '#include "ui/views/background.h"\n',
        '#include "ui/views/border.h"\n',
        '#include "ui/views/controls/label.h"\n',
        '#include "ui/views/controls/image_view.h"\n',
    ):
        source = add_include(source, include, main_include, f"{rel}: {include.strip()}")

    # LabelButton::label() is protected in Chromium 141. Expose a narrow
    # appearance helper from bookmark-specific subclasses instead of touching
    # the label through BookmarkBarView. Chromium revisions place the URL
    # button base either in this .cc or in bookmark_button.h, so support both.
    font_method = """  // PORTABLE_BOOKMARK_APPEARANCE_FONT_METHOD
  void SetPortableAppearanceFont(int requested_size, bool bold, bool italic) {
    const auto current_font = label()->font_list();
    const int size = requested_size >= 8 && requested_size <= 24
                         ? requested_size
                         : current_font.GetFontSize();
    const int style = italic ? gfx::Font::ITALIC : gfx::Font::NORMAL;
    const gfx::Font::Weight weight =
        bold ? gfx::Font::Weight::BOLD : current_font.GetFontWeight();
    label()->SetFontList(current_font.Derive(
        size - current_font.GetFontSize(), style, weight));
  }

"""
    icon_method = """  // PORTABLE_BOOKMARK_APPEARANCE_ICON_SIZE_METHOD
  void SetPortableAppearanceIconMaximumSize(int maximum_size) {
    auto* image_view = static_cast<views::ImageView*>(image_container_view());
    if (!image_view || maximum_size <= 0) {
      return;
    }
    const gfx::Size source_size = image_view->GetImage().size();
    const int largest_dimension =
        std::max(source_size.width(), source_size.height());
    if (source_size.IsEmpty() || largest_dimension <= maximum_size) {
      return;
    }
    const gfx::Size fitted_size(
        std::max(1, (source_size.width() * maximum_size + largest_dimension / 2) /
                        largest_dimension),
        std::max(1, (source_size.height() * maximum_size + largest_dimension / 2) /
                        largest_dimension));
    image_view->SetImageSize(fitted_size);
  }

"""

    if "class BookmarkButtonBase" in source:
        source = insert_public_class_method(
            source, "BookmarkButtonBase", "PORTABLE_BOOKMARK_APPEARANCE_FONT_METHOD",
            font_method, f"{rel}: BookmarkButtonBase font method"
        )
        source = insert_public_class_method(
            source, "BookmarkButtonBase", "PORTABLE_BOOKMARK_APPEARANCE_ICON_SIZE_METHOD",
            icon_method, f"{rel}: BookmarkButtonBase icon presentation method"
        )
    else:
        rel_button_h = "chrome/browser/ui/views/bookmarks/bookmark_button.h"
        button_h_path, button_h = read_source(root, rel_button_h)
        for include in (
            '#include "ui/gfx/font.h"\n',
            '#include "ui/gfx/geometry/size.h"\n',
            '#include "ui/views/controls/image_view.h"\n',
            '#include "ui/views/controls/label.h"\n',
        ):
            if include not in button_h:
                include_anchor = '#include "ui/views/controls/button/label_button.h"\n'
                button_h = add_include(
                    button_h, include, include_anchor,
                    f"{rel_button_h}: {include.strip()}"
                )
        button_h = insert_public_class_method(
            button_h, "BookmarkButtonBase", "PORTABLE_BOOKMARK_APPEARANCE_FONT_METHOD",
            font_method, f"{rel_button_h}: BookmarkButtonBase font method"
        )
        button_h = insert_public_class_method(
            button_h, "BookmarkButtonBase", "PORTABLE_BOOKMARK_APPEARANCE_ICON_SIZE_METHOD",
            icon_method, f"{rel_button_h}: BookmarkButtonBase icon presentation method"
        )
        write_if_changed(button_h_path, button_h_path.read_text(encoding="utf-8"), button_h)
        bookmark_button_include = '#include "chrome/browser/ui/views/bookmarks/bookmark_button.h"\n'
        if bookmark_button_include not in source:
            source = add_include(
                source, bookmark_button_include,
                '#include "chrome/browser/ui/views/bookmarks/bookmark_bar_view.h"\n',
                f"{rel}: bookmark button base include"
            )

    menu_method = """  // PORTABLE_BOOKMARK_APPEARANCE_MENU_FONT_METHOD
  void SetPortableAppearanceFont(int requested_size, bool bold, bool italic) {
    const auto current_font = label()->font_list();
    const int size = requested_size >= 8 && requested_size <= 24
                         ? requested_size
                         : current_font.GetFontSize();
    const int style = italic ? gfx::Font::ITALIC : gfx::Font::NORMAL;
    const gfx::Font::Weight weight =
        bold ? gfx::Font::Weight::BOLD : current_font.GetFontWeight();
    label()->SetFontList(current_font.Derive(
        size - current_font.GetFontSize(), style, weight));
  }

"""
    if "class BookmarkMenuButtonBase" in source:
        source = insert_public_class_method(
            source, "BookmarkMenuButtonBase",
            "PORTABLE_BOOKMARK_APPEARANCE_MENU_FONT_METHOD", menu_method,
            f"{rel}: BookmarkMenuButtonBase font method"
        )
        source = insert_public_class_method(
            source, "BookmarkMenuButtonBase", "PORTABLE_BOOKMARK_APPEARANCE_ICON_SIZE_METHOD",
            icon_method, f"{rel}: BookmarkMenuButtonBase icon presentation method"
        )
    else:
        # Newer Chromium revisions moved this class into its own header.
        rel_menu_h = "chrome/browser/ui/views/bookmarks/bookmark_menu_button_base.h"
        menu_path, menu_header = read_source(root, rel_menu_h)
        menu_header = add_include_to_include_block(
            menu_header, '#include "ui/gfx/font.h"\n',
            f"{rel_menu_h}: gfx font include"
        )
        menu_header = add_include_to_include_block(
            menu_header, '#include "ui/views/controls/label.h"\n',
            f"{rel_menu_h}: Views label include"
        )
        menu_header = add_include_to_include_block(
            menu_header, '#include "ui/gfx/geometry/size.h"\n',
            f"{rel_menu_h}: gfx size include"
        )
        menu_header = add_include_to_include_block(
            menu_header, '#include "ui/views/controls/image_view.h"\n',
            f"{rel_menu_h}: ImageView include"
        )
        menu_header = insert_public_class_method(
            menu_header, "BookmarkMenuButtonBase",
            "PORTABLE_BOOKMARK_APPEARANCE_MENU_FONT_METHOD", menu_method,
            f"{rel_menu_h}: BookmarkMenuButtonBase font method"
        )
        menu_header = insert_public_class_method(
            menu_header, "BookmarkMenuButtonBase", "PORTABLE_BOOKMARK_APPEARANCE_ICON_SIZE_METHOD",
            icon_method, f"{rel_menu_h}: BookmarkMenuButtonBase icon presentation method"
        )
        write_if_changed(menu_path, menu_path.read_text(encoding="utf-8"), menu_header)
        menu_base_include = '#include "chrome/browser/ui/views/bookmarks/bookmark_menu_button_base.h"\n'
        if menu_base_include not in source:
            source = add_include(
                source, menu_base_include, main_include,
                f"{rel}: bookmark menu button base include"
            )

    # Metadata changes are forwarded through the merged surface service when
    # the current Chromium revision uses that architecture. Recreate just the
    # affected bar button to reset any property removed by the user.
    if "PORTABLE_BOOKMARK_APPEARANCE_OBSERVER_IMPL" not in source:
        if merged_surface:
            callback = '''// PORTABLE_BOOKMARK_APPEARANCE_OBSERVER_IMPL
void BookmarkBarView::BookmarkMetaInfoChanged(const bookmarks::BookmarkNode* node) {
  auto it = std::find_if(bookmark_buttons_.begin(), bookmark_buttons_.end(),
                         [node](const auto& entry) { return entry.second == node; });
  if (it == bookmark_buttons_.end()) {
    return;
  }
  const size_t index = static_cast<size_t>(it - bookmark_buttons_.begin());
  RemoveBookmarkButton(index);
  InsertBookmarkButtonAtIndex(CreateBookmarkButton(node, index), index);
  LayoutAndPaint();
}

'''
            anchor = "void BookmarkBarView::BookmarkNodeChanged("
        else:
            # Keep compatibility with the older direct BookmarkModelObserver
            # implementation used by earlier Chromium branches.
            callback = '''// PORTABLE_BOOKMARK_APPEARANCE_OBSERVER_IMPL
void BookmarkBarView::BookmarkMetaInfoChanged(BookmarkModel* model,
                                             const BookmarkNode* node) {
  if (!model || !node || node->parent() != model->bookmark_bar_node()) {
    return;
  }
  const int index = model->bookmark_bar_node()->GetIndexOf(node);
  if (index < 0 || index >= GetBookmarkButtonCount()) {
    return;
  }
  std::unique_ptr<views::View> old_button =
      RemoveChildView(GetBookmarkButton(index));
  AddChildViewAt(CreateBookmarkButton(node), index);
  old_button.reset();
  LayoutAndPaint();
}

'''
            anchor = "void BookmarkBarView::BookmarkNodeChanged("
        _, callback_end = find_function_bounds(source, anchor, f"{rel}: BookmarkNodeChanged")
        source = source[:callback_end] + "\n\n" + callback + source[callback_end:]

    # Apply project-owned per-node styles after favicon and built-in JS/data
    # icon selection, making an explicit user icon the highest-priority choice.
    if "PORTABLE_BOOKMARK_APPEARANCE_RENDER" not in source:
        configure_signature = "void BookmarkBarView::ConfigureButton("
        start, end = find_function_bounds(source, configure_signature, f"{rel}: ConfigureButton")
        body = source[start:end]
        appearance = r'''  // PORTABLE_BOOKMARK_APPEARANCE_RENDER
  auto read_appearance = [node](const char* key) {
    std::string value;
    node->GetMetaInfo(key, &value);
    return value;
  };
  auto read_appearance_int = [&read_appearance](const char* key,
                                                int fallback,
                                                int minimum,
                                                int maximum) {
    const std::string value = read_appearance(key);
    int parsed = fallback;
    if (!value.empty() && base::StringToInt(value, &parsed)) {
      return std::clamp(parsed, minimum, maximum);
    }
    return fallback;
  };
  auto parse_appearance_color = [&read_appearance](const char* key,
                                                   SkColor* color) {
    std::string value = read_appearance(key);
    if (value.empty()) {
      return false;
    }
    if (value.front() == '#') {
      value.erase(value.begin());
    }
    uint32_t rgb = 0;
    if (value.size() != 6 || !base::HexStringToUInt(value, &rgb)) {
      return false;
    }
    *color = SkColorSetRGB((rgb >> 16) & 0xff, (rgb >> 8) & 0xff, rgb & 0xff);
    return true;
  };

  const bool show_icon = read_appearance("portable.appearance.show_icon") != "0";
  const bool show_text = read_appearance("portable.appearance.show_text") != "0";
  if (!show_text) {
    button->SetText(std::u16string());
  }
  if (!show_icon) {
    button->SetImageModel(views::Button::STATE_NORMAL, ui::ImageModel());
  }

  SkColor custom_text_color = SK_ColorTRANSPARENT;
  if (parse_appearance_color("portable.appearance.text_color", &custom_text_color)) {
    button->SetEnabledTextColors(custom_text_color);
  }
  SkColor custom_background = SK_ColorTRANSPARENT;
  if (parse_appearance_color("portable.appearance.background_color", &custom_background)) {
    const int radius = read_appearance_int(
        "portable.appearance.corner_radius", 3, 0, 12);
    button->SetBackground(views::CreateRoundedRectBackground(custom_background, radius));
  }
  const int padding = read_appearance_int(
      "portable.appearance.padding", 0, 0, 12);
  const int border_width = read_appearance_int(
      "portable.appearance.border_width", 0, 0, 4);
  SkColor custom_border = SK_ColorTRANSPARENT;
  const bool has_custom_border =
      parse_appearance_color("portable.appearance.border_color", &custom_border);
  if (border_width > 0 && has_custom_border) {
    auto border = views::CreateRoundedRectBorder(
        border_width, read_appearance_int(
            "portable.appearance.corner_radius", 3, 0, 12), custom_border);
    if (padding > 0) {
      border = views::CreatePaddedBorder(std::move(border), gfx::Insets(padding));
    }
    button->SetBorder(std::move(border));
  } else if (padding > 0) {
    button->SetBorder(views::CreateEmptyBorder(gfx::Insets(padding)));
  }

  const bool make_bold = read_appearance("portable.appearance.bold") == "1";
  const bool make_italic = read_appearance("portable.appearance.italic") == "1";
  const std::string font_size_value = read_appearance("portable.appearance.font_size");
  if (make_bold || make_italic || !font_size_value.empty()) {
    const int font_size = read_appearance_int(
        "portable.appearance.font_size", 0, 0, 24);
    if (node->is_url()) {
      static_cast<BookmarkButtonBase*>(button)->SetPortableAppearanceFont(
          font_size, make_bold, make_italic);
    } else {
      static_cast<BookmarkMenuButtonBase*>(button)->SetPortableAppearanceFont(
          font_size, make_bold, make_italic);
    }
  }
  if (read_appearance("portable.appearance.shadow") == "1") {
    gfx::ShadowValues shadows;
    shadows.emplace_back(gfx::Vector2d(-2, 0), 1, SK_ColorBLACK);
    button->SetTextShadows(shadows);
  }

  if (show_icon) {
    const std::string icon_name = read_appearance("portable.appearance.icon_file");
    if (icon_name == base::NumberToString(node->id()) + ".png" &&
        browser_ && browser_->profile()) {
      const base::FilePath icon_path = browser_->profile()->GetPath().DirName()
          .AppendASCII("BookmarkIcons").AppendASCII(icon_name);
      const auto icon_size = base::GetFileSize(icon_path);
      std::string png_data;
      if (icon_size && *icon_size > 8 &&
          *icon_size <= 2 * 1024 * 1024 &&
          base::ReadFileToString(icon_path, &png_data) && png_data.size() >= 8 &&
          static_cast<unsigned char>(png_data[0]) == 0x89 &&
          png_data.substr(1, 3) == "PNG") {
        gfx::Image custom_icon = gfx::Image::CreateFrom1xPNGBytes(
            base::span<const uint8_t>(
                reinterpret_cast<const uint8_t*>(png_data.data()),
                png_data.size()));
        if (!custom_icon.IsEmpty()) {
          button->SetImageModel(views::Button::STATE_NORMAL,
                                ui::ImageModel::FromImage(custom_icon));
          if (node->is_url()) {
            static_cast<BookmarkButtonBase*>(button)->SetPortableAppearanceIconMaximumSize(20);
          } else {
            static_cast<BookmarkMenuButtonBase*>(button)->SetPortableAppearanceIconMaximumSize(20);
          }
        }
      }
    }
  }
'''
        close_at = body.rfind("}")
        if close_at < 0:
            raise RuntimeError(f"{rel}: ConfigureButton closing brace was not found")
        body = body[:close_at].rstrip() + "\n\n" + appearance + "\n" + body[close_at:]
        source = source[:start] + body + source[end:]
    else:
        if "portable.appearance.icon_file" not in source or "CreateRoundedRectBackground" not in source:
            raise RuntimeError(f"{rel}: bookmark appearance rendering block is incomplete")

    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: apply_portable_bookmark_appearance.py <chromium-source-root>", file=sys.stderr)
        return 2
    root = Path(sys.argv[1]).resolve()
    try:
        patch_editor_header(root)
        patch_editor_source(root)
        patch_bookmark_bar(root)
    except Exception as exc:
        print(f"ERROR applying portable bookmark appearance manager: {exc}", file=sys.stderr)
        return 1
    print("Added native per-bookmark appearance controls and BookmarkNode MetaInfo rendering.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
