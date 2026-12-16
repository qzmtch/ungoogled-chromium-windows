#!/usr/bin/env python3
"""Install the portable bookmark appearance editor in chrome://bookmarks.

This processor runs after apply_portable_bookmark_appearance.py and
apply_portable_ui_runtime_fixes.py. It deliberately reuses the existing
Bookmarks WebUI and the existing per-bookmark MetaInfo keys.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path


MARKER = "PORTABLE_BOOKMARK_APPEARANCE_TAB_EDITOR_V1"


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


def function_bounds(source: str, signature: str, label: str) -> tuple[int, int]:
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


def add_message_handler(root: Path) -> None:
    rel_h = "chrome/browser/ui/webui/bookmarks/bookmarks_message_handler.h"
    path_h, header = read_source(root, rel_h)
    declarations = (
        "  void HandleGetPortableBookmarkAppearance(const base::Value::List& args);\n"
        "  void HandleSetPortableBookmarkAppearance(const base::Value::List& args);\n"
    )
    if "HandleGetPortableBookmarkAppearance" not in header:
        anchor = "  bool CanEditBookmarks();\n"
        header = replace_once(header, anchor, declarations + anchor,
                              f"{rel_h}: message handler declarations")
    write_if_changed(path_h, path_h.read_text(encoding="utf-8"), header)

    rel = "chrome/browser/ui/webui/bookmarks/bookmarks_message_handler.cc"
    path, source = read_source(root, rel)
    main_include = '#include "chrome/browser/ui/webui/bookmarks/bookmarks_message_handler.h"\n'
    source = ensure_include(
        source, '#include <stdint.h>\n', '#include <algorithm>\n',
        f"{rel}: stdint include")
    for include in (
        '#include "base/base64.h"\n',
        '#include "base/files/file_path.h"\n',
        '#include "base/files/file_util.h"\n',
        '#include "base/strings/utf_string_conversions.h"\n',
    ):
        source = ensure_include(source, include, main_include,
                                f"{rel}: {include.strip()}")
    register_marker = "PORTABLE_BOOKMARK_APPEARANCE_WEBUI_MESSAGES"
    if register_marker not in source:
        anchor = '''  web_ui()->RegisterMessageCallback(
      "onBatchUploadPromoDismissed",
      base::BindRepeating(
          &BookmarksMessageHandler::HandleOnBatchUploadPromoDismissed,
          base::Unretained(this)));
'''
        addition = anchor + '''  // PORTABLE_BOOKMARK_APPEARANCE_WEBUI_MESSAGES
  web_ui()->RegisterMessageCallback(
      "getPortableBookmarkAppearance",
      base::BindRepeating(
          &BookmarksMessageHandler::HandleGetPortableBookmarkAppearance,
          base::Unretained(this)));
  web_ui()->RegisterMessageCallback(
      "setPortableBookmarkAppearance",
      base::BindRepeating(
          &BookmarksMessageHandler::HandleSetPortableBookmarkAppearance,
          base::Unretained(this)));
'''
        source = replace_once(source, anchor, addition,
                              f"{rel}: WebUI message registrations")

    handler_marker = "PORTABLE_BOOKMARK_APPEARANCE_WEBUI_HANDLER_IMPL"
    if handler_marker not in source:
        implementation = r'''// PORTABLE_BOOKMARK_APPEARANCE_WEBUI_HANDLER_IMPL
void BookmarksMessageHandler::HandleGetPortableBookmarkAppearance(
    const base::Value::List& args) {
  AllowJavascript();
  if (args.empty()) {
    return;
  }
  if (args.size() != 2 || !args[1].is_string()) {
    ResolveJavascriptCallback(args[0], base::Value::Dict());
    return;
  }
  const base::Value& callback_id = args[0];
  int64_t node_id = 0;
  if (!base::StringToInt64(args[1].GetString(), &node_id)) {
    ResolveJavascriptCallback(callback_id, base::Value::Dict());
    return;
  }
  Profile* profile = Profile::FromWebUI(web_ui());
  bookmarks::BookmarkModel* model =
      BookmarkModelFactory::GetForBrowserContext(profile);
  if (!model || !model->loaded()) {
    ResolveJavascriptCallback(callback_id, base::Value::Dict());
    return;
  }
  const bookmarks::BookmarkNode* node =
      bookmarks::GetBookmarkNodeByID(model, node_id);
  if (!node || model->is_permanent_node(node)) {
    ResolveJavascriptCallback(callback_id, base::Value::Dict());
    return;
  }

  auto read_value = [node](const char* key) {
    std::string value;
    node->GetMetaInfo(key, &value);
    return value;
  };
  base::Value::Dict result;
  result.Set("id", base::NumberToString(node->id()));
  result.Set("title", base::UTF16ToUTF8(node->GetTitle()));
  result.Set("url", node->is_url() ? node->url().spec() : std::string());
  result.Set("showIcon", read_value("portable.appearance.show_icon") != "0");
  result.Set("showText", read_value("portable.appearance.show_text") != "0");
  result.Set("bold", read_value("portable.appearance.bold") == "1");
  result.Set("italic", read_value("portable.appearance.italic") == "1");
  result.Set("shadow", read_value("portable.appearance.shadow") == "1");
  result.Set("textColor", read_value("portable.appearance.text_color"));
  result.Set("backgroundColor", read_value("portable.appearance.background_color"));
  result.Set("fontSize", read_value("portable.appearance.font_size"));
  result.Set("cornerRadius", read_value("portable.appearance.corner_radius"));
  result.Set("borderColor", read_value("portable.appearance.border_color"));
  result.Set("borderWidth", read_value("portable.appearance.border_width"));
  result.Set("padding", read_value("portable.appearance.padding"));

  const std::string icon_name = read_value("portable.appearance.icon_file");
  const std::string expected_icon_name = base::NumberToString(node->id()) + ".png";
  if (icon_name == expected_icon_name) {
    const base::FilePath icon_path = profile->GetPath().DirName()
        .AppendASCII("BookmarkIcons").AppendASCII(expected_icon_name);
    const auto icon_size = base::GetFileSize(icon_path);
    std::string png_data;
    if (icon_size && *icon_size >= 24 && *icon_size <= 2 * 1024 * 1024 &&
        base::ReadFileToString(icon_path, &png_data) && png_data.size() >= 24 &&
        static_cast<unsigned char>(png_data[0]) == 0x89 &&
        png_data.substr(1, 3) == "PNG" && png_data.substr(12, 4) == "IHDR") {
      result.Set("iconData", base::Base64Encode(png_data));
    }
  }
  ResolveJavascriptCallback(callback_id, std::move(result));
}

void BookmarksMessageHandler::HandleSetPortableBookmarkAppearance(
    const base::Value::List& args) {
  AllowJavascript();
  if (args.empty()) {
    return;
  }
  if (args.size() != 2 || !args[1].is_dict() || !CanEditBookmarks()) {
    ResolveJavascriptCallback(args[0], base::Value(false));
    return;
  }
  const base::Value& callback_id = args[0];
  const base::Value::Dict& data = args[1].GetDict();
  const std::string* id_text = data.FindString("id");
  int64_t node_id = 0;
  if (!id_text || !base::StringToInt64(*id_text, &node_id)) {
    ResolveJavascriptCallback(callback_id, base::Value(false));
    return;
  }
  Profile* profile = Profile::FromWebUI(web_ui());
  bookmarks::BookmarkModel* model =
      BookmarkModelFactory::GetForBrowserContext(profile);
  if (!model || !model->loaded()) {
    ResolveJavascriptCallback(callback_id, base::Value(false));
    return;
  }
  const bookmarks::BookmarkNode* node =
      bookmarks::GetBookmarkNodeByID(model, node_id);
  if (!node || model->is_permanent_node(node)) {
    ResolveJavascriptCallback(callback_id, base::Value(false));
    return;
  }

  const bool show_icon = data.FindBool("showIcon").value_or(true);
  const bool show_text = data.FindBool("showText").value_or(true);
  if (!show_icon && !show_text) {
    ResolveJavascriptCallback(callback_id, base::Value(false));
    return;
  }
  auto get_string = [&data](const char* key) {
    const std::string* value = data.FindString(key);
    return value ? *value : std::string();
  };
  auto valid_color = [](std::string value) {
    if (value.empty()) return true;
    if (value.front() == '#') value.erase(value.begin());
    uint32_t rgb = 0;
    return value.size() == 6 && base::HexStringToUInt(value, &rgb);
  };
  auto valid_number = [&get_string](const char* key, int minimum, int maximum) {
    const std::string value = get_string(key);
    if (value.empty()) return true;
    int parsed = 0;
    return base::StringToInt(value, &parsed) &&
           parsed >= minimum && parsed <= maximum;
  };
  if (!valid_color(get_string("textColor")) ||
      !valid_color(get_string("backgroundColor")) ||
      !valid_color(get_string("borderColor")) ||
      !valid_number("fontSize", 8, 24) ||
      !valid_number("cornerRadius", 0, 12) ||
      !valid_number("borderWidth", 0, 4) ||
      !valid_number("padding", 0, 12)) {
    ResolveJavascriptCallback(callback_id, base::Value(false));
    return;
  }
  int border_width = 0;
  base::StringToInt(get_string("borderWidth"), &border_width);
  if (border_width > 0 && get_string("borderColor").empty()) {
    ResolveJavascriptCallback(callback_id, base::Value(false));
    return;
  }

  bookmarks::BookmarkNode::MetaInfoMap updated;
  if (const auto* existing = node->GetMetaInfoMap()) updated = *existing;
  auto set_value = [&updated](const char* key, const std::string& value) {
    if (value.empty()) updated.erase(key);
    else updated[key] = value;
  };
  set_value("portable.appearance.show_icon", show_icon ? "1" : "0");
  set_value("portable.appearance.show_text", show_text ? "1" : "0");
  set_value("portable.appearance.bold", data.FindBool("bold").value_or(false) ? "1" : "0");
  set_value("portable.appearance.italic", data.FindBool("italic").value_or(false) ? "1" : "0");
  set_value("portable.appearance.shadow", data.FindBool("shadow").value_or(false) ? "1" : "0");
  set_value("portable.appearance.text_color", get_string("textColor"));
  set_value("portable.appearance.background_color", get_string("backgroundColor"));
  set_value("portable.appearance.font_size", get_string("fontSize"));
  set_value("portable.appearance.corner_radius", get_string("cornerRadius"));
  set_value("portable.appearance.border_color", get_string("borderColor"));
  set_value("portable.appearance.border_width", get_string("borderWidth"));
  set_value("portable.appearance.padding", get_string("padding"));

  const base::FilePath icon_directory =
      profile->GetPath().DirName().AppendASCII("BookmarkIcons");
  const base::FilePath icon_path =
      icon_directory.AppendASCII(base::NumberToString(node->id()) + ".png");
  const std::string* icon_data = data.FindString("iconData");
  const bool remove_icon = data.FindBool("removeIcon").value_or(false);
  std::string previous_icon;
  node->GetMetaInfo("portable.appearance.icon_file", &previous_icon);
  if (remove_icon) {
    updated.erase("portable.appearance.icon_file");
  } else if (icon_data && !icon_data->empty()) {
    std::string png_data;
    if (!base::Base64Decode(*icon_data, &png_data) || png_data.size() < 24 ||
        png_data.size() > 2 * 1024 * 1024 ||
        static_cast<unsigned char>(png_data[0]) != 0x89 ||
        png_data.substr(1, 3) != "PNG" || png_data.substr(12, 4) != "IHDR") {
      ResolveJavascriptCallback(callback_id, base::Value(false));
      return;
    }
    auto read_dimension = [&png_data](size_t offset) {
      return (static_cast<uint32_t>(static_cast<unsigned char>(png_data[offset])) << 24) |
             (static_cast<uint32_t>(static_cast<unsigned char>(png_data[offset + 1])) << 16) |
             (static_cast<uint32_t>(static_cast<unsigned char>(png_data[offset + 2])) << 8) |
             static_cast<uint32_t>(static_cast<unsigned char>(png_data[offset + 3]));
    };
    const uint32_t width = read_dimension(16);
    const uint32_t height = read_dimension(20);
    if (!width || !height || width > 24 || height > 24 ||
        !base::CreateDirectory(icon_directory) ||
        !base::WriteFile(icon_path, png_data)) {
      ResolveJavascriptCallback(callback_id, base::Value(false));
      return;
    }
    set_value("portable.appearance.icon_file",
              base::NumberToString(node->id()) + ".png");
  }

  model->SetNodeMetaInfoMap(node, updated);
  if (remove_icon && previous_icon == base::NumberToString(node->id()) + ".png") {
    base::DeleteFile(icon_path);
  }
  ResolveJavascriptCallback(callback_id, base::Value(true));
}
'''
        # Insert before the first observer override near the end of the file.
        anchor = "void BookmarksMessageHandler::OnRefreshTokensLoaded() {"
        source = replace_once(source, anchor, implementation + "\n" + anchor,
                              f"{rel}: handler implementation")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def patch_bookmark_editor(root: Path) -> None:
    rel = "chrome/browser/ui/views/bookmarks/bookmark_editor_view.cc"
    path, source = read_source(root, rel)
    anchor = '#include "base/functional/bind.h"\n'
    includes = (
        '#include "base/strings/string_number_conversions.h"\n',
        '#include "chrome/browser/ui/browser.h"\n',
        '#include "chrome/browser/ui/browser_finder.h"\n',
        '#include "chrome/browser/ui/browser_navigator.h"\n',
        '#include "chrome/browser/ui/browser_navigator_params.h"\n',
        '#include "ui/base/page_transition_types.h"\n',
        '#include "ui/base/window_open_disposition.h"\n',
        '#include "url/gurl.h"\n',
    )
    for include in includes:
        source = ensure_include(source, include, anchor, f"{rel}: {include.strip()}")

    init_sig = "void BookmarkEditorView::InitPortableBookmarkAppearance() {"
    toggle_sig = "void BookmarkEditorView::TogglePortableBookmarkAppearancePanel() {"
    init_marker = "PORTABLE_BOOKMARK_APPEARANCE_TAB_BUTTON_ONLY"
    toggle_marker = "PORTABLE_BOOKMARK_APPEARANCE_OPEN_TAB"
    if init_marker not in source:
        start, end = function_bounds(source, init_sig, f"{rel}: InitPortableBookmarkAppearance")
        replacement = r'''// PORTABLE_BOOKMARK_APPEARANCE_TAB_BUTTON_ONLY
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
}'''
        source = source[:start] + replacement + source[end:]
    if toggle_marker not in source:
        start, end = function_bounds(source, toggle_sig, f"{rel}: TogglePortableBookmarkAppearancePanel")
        replacement = r'''// PORTABLE_BOOKMARK_APPEARANCE_OPEN_TAB
void BookmarkEditorView::TogglePortableBookmarkAppearancePanel() {
  if (!details_.existing_node || !GetWidget()) {
    return;
  }
  // The dialog has its own native window. Find the owning browser by profile
  // instead of trying to match the dialog window itself.
  Browser* browser = chrome::FindLastActiveWithProfile(profile_);
  if (!browser) {
    const std::vector<Browser*> browsers =
        chrome::FindAllTabbedBrowsersWithProfile(profile_);
    if (!browsers.empty()) {
      browser = browsers.front();
    }
  }
  if (!browser) {
    return;
  }
  const int64_t bookmark_id = details_.existing_node->id();
  const GURL editor_url(
      "chrome://bookmarks/?portable-appearance=" +
      base::NumberToString(bookmark_id));
  NavigateParams params(browser, editor_url, ui::PAGE_TRANSITION_LINK);
  params.disposition = WindowOpenDisposition::NEW_FOREGROUND_TAB;

  // Copy every value needed above the close boundary. Closing this dialog may
  // destroy BookmarkEditorView synchronously, so do not access `this` after it.
  views::Widget* editor_widget = GetWidget();
  editor_widget->Close();
  Navigate(&params);
}'''
        source = source[:start] + replacement + source[end:]

    for required in (init_marker, toggle_marker, "NEW_FOREGROUND_TAB",
                     "chrome://bookmarks/?portable-appearance="):
        if required not in source:
            raise RuntimeError(f"{rel}: tab editor integration incomplete: {required}")
    if "PORTABLE_BOOKMARK_APPEARANCE_MODAL_DIALOG" in source or "CreateDialogWidget(" in source:
        raise RuntimeError(f"{rel}: old modal editor code remains")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def patch_bookmarks_webui(root: Path) -> None:
    rel = "chrome/browser/resources/bookmarks/app.ts"
    path, source = read_source(root, rel)
    if "sendWithPromise" not in source:
        anchor = "import {assert} from 'chrome://resources/js/assert.js';\n"
        source = replace_once(source, anchor,
                              anchor + "import {sendWithPromise} from 'chrome://resources/js/cr.js';\n",
                              f"{rel}: sendWithPromise import")
    connected_marker = "PORTABLE_BOOKMARK_APPEARANCE_TAB_INIT_CALL"
    if connected_marker not in source:
        anchor = "    this.dndManager_ = new DndManager();\n    this.dndManager_.init();\n"
        addition = anchor + "    // PORTABLE_BOOKMARK_APPEARANCE_TAB_INIT_CALL\n    void this.initializePortableAppearanceEditor_();\n"
        source = replace_once(source, anchor, addition, f"{rel}: editor init call")

    method_marker = "PORTABLE_BOOKMARK_APPEARANCE_TAB_EDITOR_METHOD"
    if method_marker not in source:
        method = r'''  // PORTABLE_BOOKMARK_APPEARANCE_TAB_EDITOR_METHOD
  private async initializePortableAppearanceEditor_(): Promise<void> {
    const bookmarkId = new URLSearchParams(location.search).get('portable-appearance');
    if (!bookmarkId) {
      return;
    }
    if (!document.body) {
      return;
    }
    try {
      const data = await sendWithPromise<PortableBookmarkAppearanceData>(
          'getPortableBookmarkAppearance', bookmarkId);
      if (!data || !data.id) {
        throw new Error('Закладка не найдена или недоступна для изменения');
      }
      const page = document.createElement('div');
      page.style.cssText = 'position:fixed;inset:0;z-index:10000;display:flex;flex-direction:column;background:var(--cr-card-background-color,#fff);color:var(--cr-primary-text-color,#202124);font:13px Arial,sans-serif;';

      const header = document.createElement('header');
      header.style.cssText = 'flex:none;padding:22px 28px 14px;border-bottom:1px solid var(--cr-separator-color,#dadce0);';
      const heading = document.createElement('div');
      heading.textContent = 'Оформление закладки';
      heading.style.cssText = 'font-size:20px;font-weight:600;margin-bottom:5px;';
      const subtitle = document.createElement('div');
      subtitle.textContent = data.title || 'Без названия';
      subtitle.style.cssText = 'font-size:13px;color:var(--cr-secondary-text-color,#5f6368);overflow-wrap:anywhere;';
      header.append(heading, subtitle);

      const content = document.createElement('main');
      content.style.cssText = 'flex:1;min-height:0;overflow:auto;padding:20px 28px 28px;display:grid;grid-template-columns:minmax(260px,620px);align-content:start;gap:14px;';
      const fieldStyle = 'box-sizing:border-box;width:100%;min-height:32px;padding:6px 9px;border:1px solid color-mix(in srgb,currentColor 32%,transparent);border-radius:6px;background-color:color-mix(in srgb,currentColor 8%,transparent);color:inherit;caret-color:currentColor;font:inherit;color-scheme:inherit;';
      const makeTextInput = (value: string, placeholder = ''): HTMLInputElement => {
        const input = document.createElement('input');
        input.type = 'text';
        input.value = value || '';
        input.placeholder = placeholder;
        input.style.cssText = fieldStyle;
        return input;
      };
      const addRow = (labelText: string, control: HTMLElement): HTMLDivElement => {
        const row = document.createElement('label');
        row.style.cssText = 'display:grid;grid-template-columns:minmax(130px,190px) minmax(0,1fr);align-items:center;gap:14px;';
        const label = document.createElement('span');
        label.textContent = labelText;
        row.append(label, control);
        content.append(row);
        return row;
      };
      const makeCheckbox = (labelText: string, checked: boolean): HTMLInputElement => {
        const input = document.createElement('input');
        input.type = 'checkbox';
        input.checked = checked;
        const row = document.createElement('label');
        row.style.cssText = 'display:flex;align-items:center;gap:9px;min-height:28px;';
        row.append(input, document.createTextNode(labelText));
        content.append(row);
        return input;
      };

      const showIcon = makeCheckbox('Показывать иконку', data.showIcon);
      const showText = makeCheckbox('Показывать текст', data.showText);
      const bold = makeCheckbox('Полужирный текст', data.bold);
      const italic = makeCheckbox('Курсив', data.italic);
      const shadow = makeCheckbox('Тень текста', data.shadow);
      const textColor = makeTextInput(data.textColor, '#RRGGBB');
      const backgroundColor = makeTextInput(data.backgroundColor, '#RRGGBB');
      const fontSize = makeTextInput(data.fontSize, '8–24');
      const cornerRadius = makeTextInput(data.cornerRadius, '0–12');
      const borderColor = makeTextInput(data.borderColor, '#RRGGBB');
      const borderWidth = makeTextInput(data.borderWidth, '0–4');
      const padding = makeTextInput(data.padding, '0–12');
      addRow('Цвет текста', textColor);
      addRow('Цвет фона при наведении', backgroundColor);
      addRow('Размер шрифта', fontSize);
      addRow('Скругление рамки', cornerRadius);
      addRow('Цвет рамки', borderColor);
      addRow('Толщина рамки', borderWidth);
      addRow('Внутренний отступ', padding);

      const status = document.createElement('div');
      status.setAttribute('role', 'status');
      status.style.cssText = 'min-height:18px;color:var(--cr-google-red-600,#d93025);';
      content.append(status);

      const iconRow = document.createElement('div');
      iconRow.style.cssText = 'display:grid;grid-template-columns:minmax(130px,190px) minmax(0,1fr);align-items:center;gap:14px;';
      const iconLabel = document.createElement('span');
      iconLabel.textContent = 'Иконка PNG';
      const iconControls = document.createElement('div');
      iconControls.style.cssText = 'display:flex;align-items:center;gap:12px;flex-wrap:wrap;';
      const preview = document.createElement('img');
      preview.alt = 'Предпросмотр иконки';
      preview.style.cssText = 'width:24px;height:24px;object-fit:contain;image-rendering:auto;display:none;';
      const fallbackPreview = document.createElement('span');
      fallbackPreview.style.cssText = 'width:24px;height:24px;display:inline-flex;align-items:center;justify-content:center;border-radius:5px;font:600 10px Arial,sans-serif;color:var(--cr-primary-text-color,#e8eaed);background:var(--cr-hover-background-color,#5f6368);';
      const showFallbackIcon = (text: string, color = 'var(--cr-primary-text-color,#e8eaed)'): void => {
        preview.style.display = 'none';
        fallbackPreview.textContent = text;
        fallbackPreview.style.color = color;
        fallbackPreview.style.display = 'inline-flex';
      };
      const showDefaultIcon = (): void => {
        if (data.url.startsWith('javascript:')) {
          showFallbackIcon('JS', '#64b5f6');
          return;
        }
        if (data.url.startsWith('data:')) {
          showFallbackIcon('DB', '#ffb74d');
          return;
        }
        if (!data.url) {
          showFallbackIcon('DIR', 'var(--cr-secondary-text-color,#9aa0a6)');
          return;
        }
        fallbackPreview.style.display = 'none';
        preview.style.display = 'block';
        preview.onerror = () => showFallbackIcon('WEB');
        preview.src = `chrome://favicon2/?size=32&scaleFactor=1x&pageUrl=${encodeURIComponent(data.url)}`;
      };
      preview.onload = () => {
        fallbackPreview.style.display = 'none';
        preview.style.display = 'block';
      };
      let iconData = data.iconData || '';
      let removeIcon = false;
      if (iconData) {
        preview.onerror = () => showDefaultIcon();
        preview.src = `data:image/png;base64,${iconData}`;
        preview.style.display = 'block';
        fallbackPreview.style.display = 'none';
      } else {
        showDefaultIcon();
      }
      const fileInput = document.createElement('input');
      fileInput.type = 'file';
      fileInput.accept = 'image/png,.png';
      fileInput.style.display = 'none';
      const chooseButton = document.createElement('button');
      chooseButton.type = 'button';
      chooseButton.textContent = 'Выбрать PNG…';
      chooseButton.style.cssText = 'min-height:32px;padding:0 12px;border:1px solid var(--cr-separator-color,#c7c7c7);border-radius:6px;background:transparent;color:inherit;cursor:pointer;';
      chooseButton.addEventListener('click', () => fileInput.click());
      const removeButton = document.createElement('button');
      removeButton.type = 'button';
      removeButton.textContent = 'Убрать';
      removeButton.style.cssText = chooseButton.style.cssText;
      removeButton.addEventListener('click', () => {
        iconData = '';
        removeIcon = true;
        preview.removeAttribute('src');
        showDefaultIcon();
        fileInput.value = '';
      });
      fileInput.addEventListener('change', async () => {
        const file = fileInput.files?.[0];
        if (!file) return;
        try {
          if (file.size < 24 || file.size > 2 * 1024 * 1024 ||
              !file.name.toLowerCase().endsWith('.png')) {
            throw new Error('Нужен PNG-файл размером до 2 МБ');
          }
          const bytes = new Uint8Array(await file.arrayBuffer());
          const signature = [137, 80, 78, 71, 13, 10, 26, 10];
          if (signature.some((value, index) => bytes[index] !== value) ||
              String.fromCharCode(...bytes.slice(12, 16)) !== 'IHDR') {
            throw new Error('Файл не является корректным PNG');
          }
          const read32 = (offset: number) =>
              (bytes[offset]! * 0x1000000) + (bytes[offset + 1]! << 16) +
              (bytes[offset + 2]! << 8) + bytes[offset + 3]!;
          const width = read32(16);
          const height = read32(20);
          if (width < 1 || height < 1 || width > 24 || height > 24) {
            throw new Error('Размер изображения должен быть не больше 24×24');
          }
          const dataUrl = await new Promise<string>((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result || ''));
            reader.onerror = () => reject(new Error('Не удалось прочитать файл'));
            reader.readAsDataURL(file);
          });
          iconData = dataUrl.substring(dataUrl.indexOf(',') + 1);
          removeIcon = false;
          preview.onerror = () => showDefaultIcon();
          preview.src = dataUrl;
          preview.style.display = 'block';
          fallbackPreview.style.display = 'none';
          status.textContent = '';
        } catch (error) {
          status.textContent = error instanceof Error ? error.message : String(error);
        }
      });
      iconControls.append(preview, fallbackPreview, chooseButton, removeButton, fileInput);
      iconRow.append(iconLabel, iconControls);
      content.append(iconRow);

      const footer = document.createElement('footer');
      footer.style.cssText = 'flex:none;display:flex;justify-content:flex-end;gap:10px;padding:14px 28px;border-top:1px solid var(--cr-separator-color,#dadce0);background:var(--cr-card-background-color,#fff);';
      const makeAction = (text: string, primary: boolean): HTMLButtonElement => {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = text;
        button.style.cssText = primary
            ? 'min-height:36px;padding:0 20px;border:1px solid var(--cr-focus-outline-color,#1a73e8);border-radius:18px;background:var(--cr-button-background-color,#1a73e8);color:white;font:500 13px Arial,sans-serif;cursor:pointer;'
            : 'min-height:36px;padding:0 20px;border:1px solid var(--cr-separator-color,#c7c7c7);border-radius:18px;background:transparent;color:inherit;font:500 13px Arial,sans-serif;cursor:pointer;';
        return button;
      };
      const cancel = makeAction('Отмена', false);
      const save = makeAction('Сохранить', true);
      cancel.addEventListener('click', () => window.location.assign('chrome://bookmarks/'));
      save.addEventListener('click', async () => {
        if (!showIcon.checked && !showText.checked) {
          status.textContent = 'Оставьте включённым отображение иконки или текста';
          return;
        }
        save.disabled = true;
        status.textContent = 'Сохранение…';
        try {
          const saved = await sendWithPromise<boolean>(
              'setPortableBookmarkAppearance', {
                id: data.id,
                showIcon: showIcon.checked,
                showText: showText.checked,
                bold: bold.checked,
                italic: italic.checked,
                shadow: shadow.checked,
                textColor: textColor.value.trim(),
                backgroundColor: backgroundColor.value.trim(),
                fontSize: fontSize.value.trim(),
                cornerRadius: cornerRadius.value.trim(),
                borderColor: borderColor.value.trim(),
                borderWidth: borderWidth.value.trim(),
                padding: padding.value.trim(),
                iconData,
                removeIcon,
              });
          if (!saved) throw new Error('Не удалось сохранить оформление. Проверьте значения полей.');
          status.style.color = 'var(--cr-success-color,#188038)';
          status.textContent = 'Оформление сохранено';
          save.disabled = false;
          removeIcon = false;
        } catch (error) {
          status.textContent = error instanceof Error ? error.message : String(error);
          save.disabled = false;
        }
      });
      footer.append(cancel, save);
      page.append(header, content, footer);
      document.body.append(page);
    } catch (error) {
      const message = document.createElement('div');
      message.style.cssText = 'position:fixed;inset:0;z-index:10000;padding:32px;background:var(--cr-card-background-color,#fff);color:var(--cr-primary-text-color,#202124);font:14px Arial,sans-serif;';
      message.textContent = error instanceof Error ? error.message : String(error);
      document.body.append(message);
    }
  }

'''
        # Insert type and method before the test-only accessor, remaining within the element class.
        interface = r'''interface PortableBookmarkAppearanceData {
  id: string;
  title: string;
  url: string;
  showIcon: boolean;
  showText: boolean;
  bold: boolean;
  italic: boolean;
  shadow: boolean;
  textColor: string;
  backgroundColor: string;
  fontSize: string;
  cornerRadius: string;
  borderColor: string;
  borderWidth: string;
  padding: string;
  iconData?: string;
}

'''
        if "interface PortableBookmarkAppearanceData" not in source:
            source = replace_once(source, "export const HIDE_FOCUS_RING_ATTRIBUTE = 'hide-focus-ring';\n",
                                  interface + "export const HIDE_FOCUS_RING_ATTRIBUTE = 'hide-focus-ring';\n",
                                  f"{rel}: editor data interface")
        source = replace_once(source, "  getDndManagerForTesting(): DndManager|null {\n",
                              method + "  getDndManagerForTesting(): DndManager|null {\n",
                              f"{rel}: editor method insertion")
    # The method marker may predate this processor revision. Do not assume that
    # an existing marked method already has the corrected Chromium 141 types:
    # normalize its body on every run, without duplicating the method.
    method_signature = "private async initializePortableAppearanceEditor_(): Promise<void> {"
    method_start, method_end = function_bounds(
        source, method_signature, f"{rel}: existing tab editor method"
    )
    method_source = source[method_start:method_end]

    data_call = re.compile(
        r"(const data = await sendWithPromise)\s*<\s*PortableBookmarkAppearanceData\s*>\s*\(\s*"
        r"('getPortableBookmarkAppearance'\s*,\s*bookmarkId)\s*\);"
    )
    method_source, data_count = data_call.subn(
        r"\1(\2) as PortableBookmarkAppearanceData;", method_source
    )
    if data_count > 1:
        raise RuntimeError(f"{rel}: duplicate typed bookmark appearance load calls")

    method_source, save_count = re.subn(
        r"\bsendWithPromise\s*<\s*boolean\s*>\s*\(",
        "sendWithPromise(",
        method_source,
    )
    if save_count > 1:
        raise RuntimeError(f"{rel}: duplicate typed bookmark appearance save calls")

    method_source, row_count = re.subn(
        r"(const addRow = \(labelText: string, control: HTMLElement\): )HTMLDivElement(\s*=>)",
        r"\1HTMLLabelElement\2",
        method_source,
    )
    if row_count > 1:
        raise RuntimeError(f"{rel}: duplicate addRow declarations")

    if "sendWithPromise<" in method_source:
        raise RuntimeError(f"{rel}: generic sendWithPromise call remains in tab editor")
    if "const addRow = (labelText: string, control: HTMLElement): HTMLDivElement" in method_source:
        raise RuntimeError(f"{rel}: addRow still declares the wrong DOM return type")
    if "const data = await sendWithPromise(" in method_source and \
            "as PortableBookmarkAppearanceData" not in method_source:
        raise RuntimeError(f"{rel}: bookmark appearance load result is not explicitly typed")

    source = source[:method_start] + method_source + source[method_end:]
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def patch_javascript_bookmark_icon(root: Path) -> None:
    rel = "chrome/browser/ui/views/bookmarks/bookmark_bar_view.cc"
    path, source = read_source(root, rel)
    marker = "PORTABLE_UI_BOOKMARK_SCHEME_COLORS"
    if marker not in source:
        raise RuntimeError(f"{rel}: JavaScript bookmark icon marker is missing")
    signature = "static constexpr gfx::PathElement kPortableJavascriptBookmarkPath[] = {"
    matches = list(re.finditer(re.escape(signature), source))
    if len(matches) != 1:
        raise RuntimeError(f"{rel}: expected one JavaScript lettermark path, found {len(matches)}")
    start = matches[0].start()
    end = source.find("    };", matches[0].end())
    if end < 0:
        raise RuntimeError(f"{rel}: JavaScript lettermark path terminator is missing")
    end += len("    };")
    replacement = r'''static constexpr gfx::PathElement kPortableJavascriptBookmarkPath[] = {
        gfx::CANVAS_DIMENSIONS, 24,
        gfx::NEW_PATH, gfx::STROKE, 3.0f,
        gfx::MOVE_TO, 2.8f, 5.0f,
        gfx::LINE_TO, 10.2f, 5.0f,
        gfx::MOVE_TO, 8.0f, 5.0f,
        gfx::LINE_TO, 8.0f, 15.0f,
        gfx::CUBIC_TO, 8.0f, 17.8f, 6.4f, 19.4f, 4.6f, 19.4f,
        gfx::CUBIC_TO, 3.2f, 19.4f, 2.4f, 18.8f, 2.0f, 17.6f,
        gfx::NEW_PATH, gfx::STROKE, 3.0f,
        gfx::MOVE_TO, 21.0f, 7.0f,
        gfx::CUBIC_TO, 19.5f, 5.1f, 17.7f, 4.5f, 15.8f, 4.5f,
        gfx::CUBIC_TO, 13.3f, 4.5f, 12.0f, 5.9f, 12.0f, 8.0f,
        gfx::CUBIC_TO, 12.0f, 9.9f, 13.5f, 11.0f, 16.0f, 11.9f,
        gfx::LINE_TO, 17.6f, 12.5f,
        gfx::CUBIC_TO, 20.0f, 13.3f, 21.2f, 14.5f, 21.2f, 16.5f,
        gfx::CUBIC_TO, 21.2f, 19.0f, 19.2f, 20.5f, 16.3f, 20.5f,
        gfx::CUBIC_TO, 14.1f, 20.5f, 12.5f, 19.5f, 11.5f, 17.7f,
    };'''
    if replacement not in source:
        source = source[:start] + replacement + source[end:]
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def patch_background_and_autohide(root: Path) -> None:
    rel = "chrome/browser/ui/views/bookmarks/bookmark_bar_view.cc"
    path, source = read_source(root, rel)
    anchor = '#include "chrome/browser/ui/views/bookmarks/bookmark_bar_view.h"\n'
    for include in (
        '#include "base/functional/bind.h"\n',
        '#include "ui/gfx/geometry/size_f.h"\n',
        '#include "ui/views/animation/ink_drop.h"\n',
        '#include "ui/views/animation/ink_drop_host.h"\n',
        '#include "ui/views/animation/ink_drop_highlight.h"\n',
    ):
        source = ensure_include(source, include, anchor, f"{rel}: {include.strip()}")
    marker = "PORTABLE_BOOKMARK_APPEARANCE_HOVER_PILL_COLOR"
    replacement = (
        "// PORTABLE_BOOKMARK_APPEARANCE_HOVER_PILL_COLOR\n"
        "    if (auto* ink_drop = views::InkDrop::Get(button)) {\n"
        "      ink_drop->SetCreateHighlightCallback(base::BindRepeating(\n"
        "          [](views::View* host, SkColor hover_color) {\n"
        "            auto highlight = std::make_unique<views::InkDropHighlight>(\n"
        "                gfx::SizeF(host->size()),\n"
        "                SkColorSetA(hover_color, SK_AlphaOPAQUE));\n"
        "            highlight->set_visible_opacity(1.0f);\n"
        "            return highlight;\n"
        "          },\n"
        "          button, custom_background));\n"
        "    }"
    )
    if marker not in source:
        pattern = re.compile(
            r'const int radius = read_appearance_int\(\s*'
            r'"portable\.appearance\.corner_radius",\s*3,\s*0,\s*12\);\s*'
            r'button->SetBackground\(views::CreateRoundedRectBackground\(custom_background, radius\)\);'
        )
        source, count = pattern.subn(replacement, source, count=1)
        if count != 1:
            raise RuntimeError(f"{rel}: could not replace rectangular background with hover-pill color")
    else:
        marker_start = source.find(marker)
        marker_end = source.find("    }", source.find("if (auto* ink_drop", marker_start))
        if marker_end < 0:
            raise RuntimeError(f"{rel}: hover-pill marker block is incomplete")
        current_block = source[marker_start:marker_end + 5]
        if "SetCreateHighlightCallback" not in current_block:
            if "SetBaseColor(custom_background)" not in current_block:
                raise RuntimeError(f"{rel}: existing hover-pill block is unrecognized")
            old_block = (
                "// PORTABLE_BOOKMARK_APPEARANCE_HOVER_PILL_COLOR\n"
                "    if (auto* ink_drop = views::InkDrop::Get(button)) {\n"
                "      ink_drop->SetBaseColor(custom_background);\n"
                "    }"
            )
            if old_block not in source:
                raise RuntimeError(f"{rel}: legacy SetBaseColor hover block changed")
            source = source.replace(old_block, replacement, 1)
    marker_start = source.find(marker)
    if "SetCreateHighlightCallback" not in source[marker_start:marker_start + 700]:
        raise RuntimeError(f"{rel}: hover pill callback was not installed")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)

    restore_event_monitor_bookmark_bar_autohide(root)


def patch_menu_item_view(root: Path) -> None:
    rel_h = "ui/views/controls/menu/menu_item_view.h"
    path_h, header = read_source(root, rel_h)
    marker = "PORTABLE_MENU_ITEM_BOOKMARK_APPEARANCE_DECLS"
    if marker not in header:
        anchor = "  void SetIcon(const ui::ImageModel& icon);\n"
        addition = anchor + '''  // PORTABLE_MENU_ITEM_BOOKMARK_APPEARANCE_DECLS
  void SetPortableBookmarkLabelColor(SkColor color);
  void SetPortableBookmarkFont(int requested_size, bool bold, bool italic);
'''
        header = replace_once(header, anchor, addition, f"{rel_h}: public appearance setters")
        # Insert state next to the standard title fields in the private data section.
        private_anchor = "  std::u16string title_;\n"
        members = private_anchor + '''  // PORTABLE_MENU_ITEM_BOOKMARK_APPEARANCE_STATE
  std::optional<SkColor> portable_bookmark_label_color_;
  int portable_bookmark_font_size_ = 0;
  bool portable_bookmark_bold_ = false;
  bool portable_bookmark_italic_ = false;
'''
        header = replace_once(header, private_anchor, members,
                              f"{rel_h}: appearance state members")
    write_if_changed(path_h, path_h.read_text(encoding="utf-8"), header)

    rel = "ui/views/controls/menu/menu_item_view.cc"
    path, source = read_source(root, rel)
    if '#include "ui/gfx/font.h"\n' not in source:
        anchor = '#include "ui/gfx/color_utils.h"\n'
        source = replace_once(source, anchor, anchor + '#include "ui/gfx/font.h"\n',
                              f"{rel}: font include")
    if "PORTABLE_MENU_ITEM_BOOKMARK_APPEARANCE_IMPL" not in source:
        methods = r'''// PORTABLE_MENU_ITEM_BOOKMARK_APPEARANCE_IMPL
void MenuItemView::SetPortableBookmarkLabelColor(SkColor color) {
  portable_bookmark_label_color_ = color;
  SchedulePaint();
}
void MenuItemView::SetPortableBookmarkFont(int requested_size,
                                           bool bold,
                                           bool italic) {
  portable_bookmark_font_size_ = requested_size;
  portable_bookmark_bold_ = bold;
  portable_bookmark_italic_ = italic;
  invalidate_dimensions();
  InvalidateLayout();
  SchedulePaint();
}
'''
        anchor = "void MenuItemView::UpdateTooltipText(std::optional<std::u16string> new_text) {"
        source = replace_once(source, anchor, methods + "\n" + anchor,
                              f"{rel}: appearance setter implementations")

    font_sig = "const gfx::FontList MenuItemView::GetFontList() const {"
    font_start, font_end = function_bounds(source, font_sig, f"{rel}: GetFontList")
    font_method = r'''const gfx::FontList MenuItemView::GetFontList() const {
  const gfx::FontList font_list = [this]() {
    if (const MenuDelegate* delegate = GetDelegate()) {
      if (const gfx::FontList* delegated_font =
              delegate->GetLabelFontList(GetCommand())) {
        return *delegated_font;
      }
    }
    const MenuController* menu_controller = GetMenuController();
    if (menu_controller && menu_controller->use_ash_system_ui_layout()) {
      return TypographyProvider::Get().GetFont(style::CONTEXT_TOUCH_MENU,
                                               style::STYLE_PRIMARY);
    }
    return menu_controller && menu_controller->IsContextMenu()
               ? MenuConfig::instance().context_menu_font_list
               : MenuConfig::instance().font_list;
  }();
  if (portable_bookmark_font_size_ > 0 || portable_bookmark_bold_ ||
      portable_bookmark_italic_) {
    const int size = portable_bookmark_font_size_ >= 8 &&
                             portable_bookmark_font_size_ <= 24
                         ? portable_bookmark_font_size_
                         : font_list.GetFontSize();
    const int style = portable_bookmark_italic_ ? gfx::Font::ITALIC
                                                : gfx::Font::NORMAL;
    const gfx::Font::Weight weight =
        portable_bookmark_bold_ ? gfx::Font::Weight::BOLD
                                : font_list.GetFontWeight();
    return font_list.Derive(size - font_list.GetFontSize(), style, weight);
  }
  return font_list;
}'''
    source = source[:font_start] + font_method + source[font_end:]

    color_sig = "const std::optional<SkColor> MenuItemView::GetMenuLabelColor() const {"
    color_start, color_end = function_bounds(source, color_sig, f"{rel}: GetMenuLabelColor")
    color_method = r'''const std::optional<SkColor> MenuItemView::GetMenuLabelColor() const {
  if (portable_bookmark_label_color_) {
    return portable_bookmark_label_color_;
  }
  if (const MenuDelegate* delegate = GetDelegate()) {
    if (const auto& label_color = delegate->GetLabelColor(GetCommand())) {
      return label_color;
    }
  }
  return std::nullopt;
}'''
    source = source[:color_start] + color_method + source[color_end:]
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def patch_bookmark_folder_menu(root: Path) -> None:
    rel = "chrome/browser/ui/views/bookmarks/bookmark_menu_delegate.cc"
    path, source = read_source(root, rel)
    main_include = '#include "chrome/browser/ui/views/bookmarks/bookmark_menu_delegate.h"\n'
    for include in (
        '#include <stdint.h>\n',
        '#include <string>\n',
        '#include "base/containers/span.h"\n',
        '#include "base/files/file_path.h"\n',
        '#include "base/files/file_util.h"\n',
        '#include "base/strings/string_number_conversions.h"\n',
        '#include "ui/gfx/image/image.h"\n',
        '#include "ui/gfx/vector_icon_types.h"\n',
        '#include "third_party/skia/include/core/SkColor.h"\n',
    ):
        source = ensure_include(source, include, main_include,
                                f"{rel}: {include.strip()}")

    helper_marker = "PORTABLE_BOOKMARK_MENU_JS_ICON_HELPER"
    if helper_marker not in source:
        helper = r'''// PORTABLE_BOOKMARK_MENU_JS_ICON_HELPER
ui::ImageModel GetPortableJavascriptBookmarkIcon() {
  static constexpr gfx::PathElement kPortableJavascriptBookmarkPath[] = {
      gfx::CANVAS_DIMENSIONS, 24,
      gfx::NEW_PATH, gfx::STROKE, 3.0f,
      gfx::MOVE_TO, 2.8f, 5.0f,
      gfx::LINE_TO, 10.2f, 5.0f,
      gfx::MOVE_TO, 8.0f, 5.0f,
      gfx::LINE_TO, 8.0f, 15.0f,
      gfx::CUBIC_TO, 8.0f, 17.8f, 6.4f, 19.4f, 4.6f, 19.4f,
      gfx::CUBIC_TO, 3.2f, 19.4f, 2.4f, 18.8f, 2.0f, 17.6f,
      gfx::NEW_PATH, gfx::STROKE, 3.0f,
      gfx::MOVE_TO, 21.0f, 7.0f,
      gfx::CUBIC_TO, 19.5f, 5.1f, 17.7f, 4.5f, 15.8f, 4.5f,
      gfx::CUBIC_TO, 13.3f, 4.5f, 12.0f, 5.9f, 12.0f, 8.0f,
      gfx::CUBIC_TO, 12.0f, 9.9f, 13.5f, 11.0f, 16.0f, 11.9f,
      gfx::LINE_TO, 17.6f, 12.5f,
      gfx::CUBIC_TO, 20.0f, 13.3f, 21.2f, 14.5f, 21.2f, 16.5f,
      gfx::CUBIC_TO, 21.2f, 19.0f, 19.2f, 20.5f, 16.3f, 20.5f,
      gfx::CUBIC_TO, 14.1f, 20.5f, 12.5f, 19.5f, 11.5f, 17.7f,
  };
  static const gfx::VectorIconRep kPortableJavascriptBookmarkReps[] = {
      {kPortableJavascriptBookmarkPath},
  };
  static constexpr gfx::VectorIcon kPortableJavascriptBookmarkIcon(
      kPortableJavascriptBookmarkReps, 1, "portable_javascript_bookmark_menu");
  return ui::ImageModel::FromVectorIcon(
      kPortableJavascriptBookmarkIcon, SkColorSetRGB(80, 180, 255), 16);
}
'''
        anchor = 'namespace {\n'
        source = replace_once(source, anchor, anchor + helper + "\n",
                              f"{rel}: JavaScript bookmark icon helper")

    style_marker = "PORTABLE_BOOKMARK_APPEARANCE_FOLDER_MENU_STYLE"
    if style_marker not in source:
        anchor = '''  child_menu_item->GetViewAccessibility().SetDescription(
      url_formatter::FormatUrl(
          node->url(), url_formatter::kFormatUrlOmitDefaults,
          base::UnescapeRule::SPACES, nullptr, nullptr, nullptr));
'''
        style_code = r'''  // PORTABLE_BOOKMARK_APPEARANCE_FOLDER_MENU_STYLE
  auto read_meta = [node](const char* key) {
    std::string value;
    node->GetMetaInfo(key, &value);
    return value;
  };
  const bool show_icon = read_meta("portable.appearance.show_icon") != "0";
  const bool show_text = read_meta("portable.appearance.show_text") != "0";
  if (!show_text) {
    child_menu_item->SetTitle(std::u16string());
  }
  if (!show_icon) {
    child_menu_item->SetIcon(ui::ImageModel());
  } else {
    const std::string icon_name = read_meta("portable.appearance.icon_file");
    const std::string expected_name = base::NumberToString(node->id()) + ".png";
    bool custom_icon_set = false;
    if (icon_name == expected_name) {
      const base::FilePath icon_path = profile_->GetPath().DirName()
          .AppendASCII("BookmarkIcons").AppendASCII(expected_name);
      const auto icon_size = base::GetFileSize(icon_path);
      std::string png_data;
      if (icon_size && *icon_size >= 24 && *icon_size <= 2 * 1024 * 1024 &&
          base::ReadFileToString(icon_path, &png_data) && png_data.size() >= 24 &&
          static_cast<unsigned char>(png_data[0]) == 0x89 &&
          png_data.substr(1, 3) == "PNG" && png_data.substr(12, 4) == "IHDR") {
        gfx::Image custom_icon = gfx::Image::CreateFrom1xPNGBytes(
            base::span<const uint8_t>(
                reinterpret_cast<const uint8_t*>(png_data.data()), png_data.size()));
        if (!custom_icon.IsEmpty()) {
          child_menu_item->SetIcon(ui::ImageModel::FromImage(custom_icon));
          custom_icon_set = true;
        }
      }
    }
    if (!custom_icon_set && node->url().SchemeIs("javascript")) {
      child_menu_item->SetIcon(GetPortableJavascriptBookmarkIcon());
    }
  }
  const std::string color_value = read_meta("portable.appearance.text_color");
  if (!color_value.empty()) {
    std::string color_text = color_value;
    if (color_text.front() == '#') color_text.erase(color_text.begin());
    uint32_t rgb = 0;
    if (color_text.size() == 6 && base::HexStringToUInt(color_text, &rgb)) {
      child_menu_item->SetPortableBookmarkLabelColor(
          SkColorSetRGB((rgb >> 16) & 0xff, (rgb >> 8) & 0xff, rgb & 0xff));
    }
  } else if (node->url().SchemeIs("javascript")) {
    child_menu_item->SetPortableBookmarkLabelColor(SkColorSetRGB(80, 180, 255));
  }
  const bool bold = read_meta("portable.appearance.bold") == "1";
  const bool italic = read_meta("portable.appearance.italic") == "1";
  int font_size = 0;
  base::StringToInt(read_meta("portable.appearance.font_size"), &font_size);
  if (bold || italic || (font_size >= 8 && font_size <= 24)) {
    child_menu_item->SetPortableBookmarkFont(font_size, bold, italic);
  }
'''
        source = replace_once(source, anchor, anchor + style_code,
                              f"{rel}: per-bookmark folder menu styling")

    # Favicon resolution is asynchronous. Preserve the JS/custom icon when that
    # callback arrives instead of replacing it with Chromium's standard favicon.
    favicon_sig = 'void BookmarkMenuDelegate::BookmarkNodeFaviconChanged(\n    const BookmarkNode* node) {'
    fs, fe = function_bounds(source, favicon_sig, f"{rel}: BookmarkNodeFaviconChanged")
    favicon_body = r'''void BookmarkMenuDelegate::BookmarkNodeFaviconChanged(
    const BookmarkNode* node) {
  auto menu_pair = node_to_menu_map_.find(BookmarkFolderOrURL(node));
  if (menu_pair == node_to_menu_map_.end()) {
    return;
  }
  if (!node->is_url()) {
    return;
  }
  std::string show_icon;
  node->GetMetaInfo("portable.appearance.show_icon", &show_icon);
  if (show_icon == "0") {
    menu_pair->second->SetIcon(ui::ImageModel());
    return;
  }
  std::string icon_name;
  node->GetMetaInfo("portable.appearance.icon_file", &icon_name);
  const std::string expected_name = base::NumberToString(node->id()) + ".png";
  if (icon_name == expected_name) {
    const base::FilePath icon_path = profile_->GetPath().DirName()
        .AppendASCII("BookmarkIcons").AppendASCII(expected_name);
    const auto icon_size = base::GetFileSize(icon_path);
    std::string png_data;
    if (icon_size && *icon_size >= 24 && *icon_size <= 2 * 1024 * 1024 &&
        base::ReadFileToString(icon_path, &png_data) && png_data.size() >= 24 &&
        static_cast<unsigned char>(png_data[0]) == 0x89 &&
        png_data.substr(1, 3) == "PNG" && png_data.substr(12, 4) == "IHDR") {
      gfx::Image custom_icon = gfx::Image::CreateFrom1xPNGBytes(
          base::span<const uint8_t>(
              reinterpret_cast<const uint8_t*>(png_data.data()), png_data.size()));
      if (!custom_icon.IsEmpty()) {
        menu_pair->second->SetIcon(ui::ImageModel::FromImage(custom_icon));
        return;
      }
    }
  }
  if (node->url().SchemeIs("javascript")) {
    menu_pair->second->SetIcon(GetPortableJavascriptBookmarkIcon());
    return;
  }
  menu_pair->second->SetIcon(GetFaviconForNode(
      GetBookmarkMergedSurfaceService()->bookmark_model(), node));
}'''
    source = source[:fs] + favicon_body + source[fe:]
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def restore_event_monitor_bookmark_bar_autohide(root: Path) -> None:
    # Keep the window-wide EventMonitor and let it reveal an already-hidden bar.
    rel_h = "chrome/browser/ui/views/frame/browser_view.h"
    path_h, header = read_source(root, rel_h)
    required_header = (
        '#include "ui/events/event_observer.h"',
        '#include "ui/views/event_monitor.h"',
        "public ui::EventObserver,",
        "void OnEvent(const ui::Event& event) override;",
        "std::unique_ptr<views::EventMonitor> portable_bookmark_bar_event_monitor_",
    )
    missing = [item for item in required_header if item not in header]
    if missing:
        raise RuntimeError(
            f"{rel_h}: runtime EventMonitor declarations are missing: {', '.join(missing)}"
        )
    if "portable_bookmark_bar_event_target_" in header:
        raise RuntimeError(f"{rel_h}: obsolete native EventTarget member remains")
    write_if_changed(path_h, path_h.read_text(encoding="utf-8"), header)

    rel = "chrome/browser/ui/views/frame/browser_view.cc"
    path, source = read_source(root, rel)
    for include in (
        '#include "components/bookmarks/common/bookmark_pref_names.h"\n',
        '#include "components/prefs/pref_service.h"\n',
        '#include "ui/events/event.h"\n',
        '#include "ui/views/event_monitor.h"\n',
    ):
        if include not in source:
            anchor = '#include "chrome/browser/profiles/profile.h"\n'
            if source.count(anchor) != 1:
                raise RuntimeError(f"{rel}: profile include anchor missing")
            source = source.replace(anchor, anchor + include, 1)

    # Keep the setting's callback independent from the current visual state.
    # The user preference, rather than bookmark_bar_state(), is authoritative.
    pref_sig = 'void BrowserView::OnPortableBookmarkBarAutoHidePrefChanged() {'
    if pref_sig not in source:
        raise RuntimeError(f"{rel}: auto-hide preference callback is missing")
    ps, pe = function_bounds(source, pref_sig, f"{rel}: auto-hide preference callback")
    pref_body = r'''void BrowserView::OnPortableBookmarkBarAutoHidePrefChanged() {
  if (!browser_ || !bookmark_bar_view_) {
    return;
  }
  PrefService* prefs = browser_->GetProfile()->GetPrefs();
  const bool auto_hide =
      prefs->GetBoolean(bookmarks::prefs::kPortableBookmarkBarAutoHide);
  const bool show_bookmarks_bar =
      prefs->GetBoolean(bookmarks::prefs::kShowBookmarkBar);
  portable_bookmark_bar_revealed_ = false;
  const BookmarkBar::State next_state =
      show_bookmarks_bar && auto_hide ? BookmarkBar::HIDDEN
      : show_bookmarks_bar       ? BookmarkBar::SHOW
                                 : BookmarkBar::HIDDEN;
  bookmark_bar_view_->SetBookmarkBarState(
      next_state, BookmarkBar::DONT_ANIMATE_STATE_CHANGE);
  PreferredSizeChanged();
  InvalidateLayout();
}'''
    source = source[:ps] + pref_body + source[pe:]

    event_sig = 'void BrowserView::OnEvent(const ui::Event& event) {'
    if event_sig not in source:
        raise RuntimeError(f"{rel}: EventMonitor OnEvent callback is missing")
    es, ee = function_bounds(source, event_sig, f"{rel}: EventMonitor callback")
    event_body = r'''void BrowserView::OnEvent(const ui::Event& event) {
  // PORTABLE_BOOKMARK_BAR_AUTOHIDE_EVENT_MONITOR
  if (!event.IsMouseEvent() ||
      (event.type() != ui::EventType::kMouseMoved &&
       event.type() != ui::EventType::kMouseEntered &&
       event.type() != ui::EventType::kMouseExited)) {
    return;
  }
  if (!browser_ || !bookmark_bar_view_ ||
      !portable_bookmark_bar_event_monitor_) {
    return;
  }
  PrefService* prefs = browser_->GetProfile()->GetPrefs();
  const bool show_bookmarks_bar =
      prefs->GetBoolean(bookmarks::prefs::kShowBookmarkBar);
  const bool auto_hide =
      prefs->GetBoolean(bookmarks::prefs::kPortableBookmarkBarAutoHide);
  if (!show_bookmarks_bar) {
    portable_bookmark_bar_revealed_ = false;
    bookmark_bar_view_->SetBookmarkBarState(
        BookmarkBar::HIDDEN, BookmarkBar::DONT_ANIMATE_STATE_CHANGE);
    InvalidateLayout();
    return;
  }
  if (!auto_hide) {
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
}'''
    source = source[:es] + event_body + source[ee:]

    added_sig = 'void BrowserView::AddedToWidget() {'
    as_, ae = function_bounds(source, added_sig, f"{rel}: AddedToWidget")
    added = source[as_:ae]
    if added.count('views::EventMonitor::CreateWindowMonitor(') != 1:
        raise RuntimeError(f"{rel}: expected one window-wide EventMonitor registration")
    if 'ui::EventType::kMouseExited' not in added:
        raise RuntimeError(f"{rel}: EventMonitor does not subscribe to mouse-exit events")
    removed_sig = 'void BrowserView::RemovedFromWidget() {'
    rs, re_ = function_bounds(source, removed_sig, f"{rel}: RemovedFromWidget")
    removed = source[rs:re_]
    if 'portable_bookmark_bar_event_monitor_.reset();' not in removed:
        raise RuntimeError(f"{rel}: EventMonitor is not reset when BrowserView is removed")
    if 'portable_bookmark_bar_event_target_' in source or 'AddPreTargetHandler(this)' in source:
        raise RuntimeError(f"{rel}: obsolete native EventTarget handler remains")
    if 'bookmark_bar_state() != BookmarkBar::SHOW' in event_body:
        raise RuntimeError(f"{rel}: hidden-state guard remains in EventMonitor callback")
    if event_body.count('bookmarks::prefs::kShowBookmarkBar') != 1:
        raise RuntimeError(f"{rel}: EventMonitor does not check the show-bookmarks preference")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)

def patch_browser_compact_refresh(root: Path) -> None:
    rel = 'chrome/browser/ui/views/frame/browser_view.cc'
    path, source = read_source(root, rel)
    include = '#include "chrome/browser/ui/views/tabs/tab.h"\n'
    if include not in source:
        anchor = '#include "chrome/browser/ui/views/tabs/tab_strip.h"\n'
        source = ensure_include(source, include, anchor, f'{rel}: Tab include')
    sig = 'void BrowserView::OnPortableCompactUiPrefChanged() {'
    st, en = function_bounds(source, sig, f'{rel}: compact UI callback')
    body = source[st:en]
    marker = 'PORTABLE_COMPACT_REFRESH_EXISTING_TABS'
    if marker not in body:
        pattern = re.compile(r'(?m)^(?P<indent>[ \t]*)portable_tab_strip->InvalidateLayout\(\);[ \t]*$')
        matches = list(pattern.finditer(body))
        if len(matches) != 1:
            raise RuntimeError(f'{rel}: tab strip InvalidateLayout anchor not found once')
        match = matches[0]
        indent = match.group('indent')
        child = indent + '  '
        refresh_lines = [
            f"{indent}// PORTABLE_COMPACT_REFRESH_EXISTING_TABS",
            f"{indent}for (int i = 0; i < portable_tab_strip->GetTabCount(); ++i) {{",
            f"{child}if (Tab* tab = portable_tab_strip->tab_at(i)) {{",
            f"{child}  tab->InvalidateLayout();",
            f"{child}}}",
            f"{indent}}}",
        ]
        addition = match.group(0) + "\n" + "\n".join(refresh_lines)
        body = body[:match.start()] + addition + body[match.end():]
        source = source[:st] + body + source[en:]
    write_if_changed(path, path.read_text(encoding='utf-8'), source)


def patch_compact_location_bar_alignment(root: Path) -> None:
    rel = 'chrome/browser/ui/views/location_bar/location_bar_view.cc'
    path, source = read_source(root, rel)
    for include in (
        '#include "chrome/browser/ui/layout_constants.h"\n',
        '#include "ui/base/pointer/touch_ui_controller.h"\n',
    ):
        if include not in source:
            anchor = '#include "chrome/browser/ui/views/location_bar/location_bar_view.h"\n'
            if source.count(anchor) != 1:
                raise RuntimeError(f'{rel}: LocationBarView include anchor missing')
            source = source.replace(anchor, include + anchor, 1)
    sig = 'void LocationBarView::Layout(PassKey) {'
    st, en = function_bounds(source, sig, f'{rel}: Layout')
    body = source[st:en]
    marker = 'PORTABLE_COMPACT_LOCATION_DECORATIONS_UPSHIFT'
    if marker not in body:
        anchor = '''  const int vertical_padding =
      GetLayoutConstant(LOCATION_BAR_PAGE_INFO_ICON_VERTICAL_PADDING);
'''
        addition = anchor + '''  // PORTABLE_COMPACT_LOCATION_DECORATIONS_UPSHIFT
  // Shift only the inner controls upward by one DIP in desktop compact mode.
  // Keep the original height calculation so touch UI and vertical extents remain unchanged.
  const int decoration_y =
      vertical_padding -
      (!ui::TouchUiController::Get()->touch_ui() &&
               IsPortableCompactUiEnabled()
           ? 1
           : 0);
'''
        if body.count(anchor) != 1:
            raise RuntimeError(f'{rel}: vertical padding declaration anchor mismatch')
        body = body.replace(anchor, addition, 1)
        body, decoration_count = re.subn(
            r'AddDecoration\(\s*vertical_padding\s*,',
            'AddDecoration(decoration_y,',
            body,
        )
        if decoration_count < 2:
            raise RuntimeError(f'{rel}: expected multiple decoration positions, found {decoration_count}')
        source = source[:st] + body + source[en:]
    elif 'const int decoration_y' not in body:
        raise RuntimeError(f'{rel}: compact location alignment marker is incomplete')
    if re.search(r'AddDecoration\(\s*vertical_padding\s*,', body):
        raise RuntimeError(f'{rel}: old decoration vertical positioning remains')
    if 'gfx::Rect location_bounds(0, vertical_padding,' not in body:
        raise RuntimeError(f'{rel}: omnibox text bounds were unexpectedly changed')
    write_if_changed(path, path.read_text(encoding='utf-8'), source)


def patch_bookmark_duplicate_drop(root: Path) -> None:
    rel = 'chrome/browser/ui/bookmarks/bookmark_ui_operations_helper.cc'
    path, source = read_source(root, rel)

    # The native clipboard path already calls MakeTitleUnique(), but its old
    # guard additionally depends on IsBookmarked(). Calling the helper for any
    # single URL is safe: MakeTitleUnique() changes the title only when the
    # destination folder already contains the same URL/title combination.
    paste_sig = 'void BookmarkUIOperationsHelper::PasteFromClipboard(size_t index) {'
    paste_start, paste_end = function_bounds(source, paste_sig, f'{rel}: PasteFromClipboard')
    paste_body = source[paste_start:paste_end]
    paste_marker = 'PORTABLE_BOOKMARK_PASTE_UNIQUE_TITLE'
    if paste_marker not in paste_body:
        old_guard = """  if (bookmark_data.size() == 1 &&
      model()->IsBookmarked(bookmark_data.elements[0].url)) {
    MakeTitleUnique(bookmark_data.elements[0].url,
                    &bookmark_data.elements[0].title);
  }"""
        new_guard = """  // PORTABLE_BOOKMARK_PASTE_UNIQUE_TITLE
  if (bookmark_data.has_single_url()) {
    MakeTitleUnique(bookmark_data.elements[0].url,
                    &bookmark_data.elements[0].title);
  }"""
        if paste_body.count(old_guard) != 1:
            raise RuntimeError(f'{rel}: original clipboard unique-title guard not found once')
        paste_body = paste_body.replace(old_guard, new_guard, 1)
        source = source[:paste_start] + paste_body + source[paste_end:]

    sig = 'ui::mojom::DragOperation BookmarkUIOperationsHelper::DropBookmarks('
    st, en = function_bounds(source, sig, f'{rel}: DropBookmarks')
    body = source[st:en]
    marker = 'PORTABLE_BOOKMARK_COPY_UNIQUE_TITLE'
    if marker not in body:
        anchor = '  CHECK(!target_parent()->IsManaged());\n'
        if body.count(anchor) != 1:
            raise RuntimeError(f'{rel}: DropBookmarks managed-parent check missing')
        helper = r'''  // PORTABLE_BOOKMARK_COPY_UNIQUE_TITLE
  auto add_copy_with_unique_title = [this, index](const BookmarkNodeData& original_data) {
    BookmarkNodeData copy_data(original_data);
    if (copy_data.has_single_url()) {
      MakeTitleUnique(copy_data.elements[0].url, &copy_data.elements[0].title);
    }
    AddNodesAsCopiesOfNodeData(copy_data, index);
  };
'''
        body = body.replace(anchor, anchor + helper, 1)
        body, count = re.subn(r'AddNodesAsCopiesOfNodeData\(data, index\);',
                              'add_copy_with_unique_title(data);', body)
        if count != 2:
            raise RuntimeError(f'{rel}: expected two copy call sites inside DropBookmarks, found {count}')
        source = source[:st] + body + source[en:]
    elif body.count('add_copy_with_unique_title(data);') != 2:
        raise RuntimeError(f'{rel}: duplicate-title drop migration is incomplete')
    write_if_changed(path, path.read_text(encoding='utf-8'), source)


def patch_tab_search_button(root: Path) -> None:
    """Legacy experiment; deliberately not called from main()."""
    pref = 'kPortableTabSearchButtonVisible'
    rel = 'chrome/common/pref_names.h'
    path, source = read_source(root, rel)
    if pref not in source:
        match = re.search(r'(?m)^inline constexpr char kTabSearchRightAligned\[\] = [^\n]+;\n', source)
        if not match:
            raise RuntimeError(f'{rel}: kTabSearchRightAligned declaration not found')
        declaration = match.group(0) + '\n// Whether to display the leading tab-search button in the tab strip.\ninline constexpr char kPortableTabSearchButtonVisible[] = "tab_search.portable_button_visible";\n'
        source = source[:match.start()] + declaration + source[match.end():]
    write_if_changed(path, path.read_text(encoding='utf-8'), source)

    rel = 'chrome/browser/ui/tabs/tab_strip_prefs.cc'
    path, source = read_source(root, rel)
    if pref not in source:
        anchor = '  registry->RegisterBooleanPref(prefs::kTabSearchRightAligned,\n                                GetDefaultTabSearchRightAligned());\n'
        if source.count(anchor) != 1:
            raise RuntimeError(f'{rel}: RegisterProfilePrefs tab search pref anchor missing')
        source = source.replace(anchor, anchor + '  registry->RegisterBooleanPref(prefs::kPortableTabSearchButtonVisible, true);\n', 1)
    write_if_changed(path, path.read_text(encoding='utf-8'), source)

    rel_h = 'chrome/browser/ui/views/frame/tab_strip_region_view.h'
    path_h, header = read_source(root, rel_h)
    if '#include "components/prefs/pref_change_registrar.h"\n' not in header:
        anchor = '#include "base/memory/raw_ptr.h"\n'
        if header.count(anchor) != 1:
            raise RuntimeError(f'{rel_h}: raw_ptr include anchor missing')
        header = header.replace(anchor, anchor + '#include "components/prefs/pref_change_registrar.h"\n', 1)
    if 'bool HasActiveTabSearchContent();' not in header:
        anchor = '  void UpdateTabStripMargin();\n'
        if header.count(anchor) != 1:
            raise RuntimeError(f'{rel_h}: UpdateTabStripMargin declaration missing')
        header = header.replace(anchor, anchor + '  bool HasActiveTabSearchContent();\n', 1)
    if 'void UpdatePortableTabSearchVisibility();' not in header:
        anchor = '  bool HasActiveTabSearchContent();\n'
        if header.count(anchor) != 1:
            raise RuntimeError(f'{rel_h}: tab search content helper declaration missing')
        header = header.replace(anchor, anchor + '  void UpdatePortableTabSearchVisibility();\n', 1)
    if 'PrefChangeRegistrar portable_tab_search_pref_change_registrar_' not in header:
        anchor = '  raw_ptr<const Profile> profile_ = nullptr;\n'
        if header.count(anchor) != 1:
            raise RuntimeError(f'{rel_h}: profile_ member anchor missing')
        header = header.replace(anchor, anchor + '  PrefChangeRegistrar portable_tab_search_pref_change_registrar_;\n', 1)
    write_if_changed(path_h, path_h.read_text(encoding='utf-8'), header)

    rel = 'chrome/browser/ui/views/frame/tab_strip_region_view.cc'
    path, source = read_source(root, rel)
    for include in (
        '#include "chrome/browser/profiles/profile.h"\n',
        '#include "chrome/common/pref_names.h"\n',
        '#include "chrome/browser/ui/views/tabs/tab_strip_nudge_button.h"\n',
    ):
        if include not in source:
            anchor = '#include "chrome/browser/ui/views/frame/tab_strip_region_view.h"\n'
            if source.count(anchor) != 1:
                raise RuntimeError(f'{rel}: main header include anchor missing')
            source = source.replace(anchor, anchor + include, 1)
    ctor_sig = 'TabStripRegionView::TabStripRegionView(std::unique_ptr<TabStrip> tab_strip)'
    cs, ce = function_bounds(source, ctor_sig, f'{rel}: primary constructor')
    ctor_body = source[cs:ce]
    ctor_anchor = '  UpdateTabStripMargin();\n'
    observer_marker = 'PORTABLE_TAB_SEARCH_VISIBILITY_OBSERVER'
    # `profile_` is intentionally `raw_ptr<const Profile>` in Chromium.
    # PrefChangeRegistrar::Init() requires a mutable PrefService*, so obtain
    # the service from the non-const BrowserWindowInterface already available
    # in this constructor instead of casting away constness from `profile_`.
    if not re.search(
        r'\bBrowserWindowInterface\s*\*\s*browser\s*=\s*'
        r'tab_strip->GetBrowserWindowInterface\(\)\s*;', ctor_body
    ):
        raise RuntimeError(
            f'{rel}: mutable BrowserWindowInterface* browser constructor local not found; '
            'cannot safely register the tab-search preference observer'
        )
    ctor_add = '''  // PORTABLE_TAB_SEARCH_VISIBILITY_OBSERVER
  if (browser) {
    portable_tab_search_pref_change_registrar_.Init(
        browser->GetProfile()->GetPrefs());
    portable_tab_search_pref_change_registrar_.Add(
        prefs::kPortableTabSearchButtonVisible,
        base::BindRepeating(
            &TabStripRegionView::UpdatePortableTabSearchVisibility,
            base::Unretained(this)));
  }
  UpdatePortableTabSearchVisibility();
'''
    if observer_marker in ctor_body:
        observer_pattern = re.compile(
            r'(?m)^  // PORTABLE_TAB_SEARCH_VISIBILITY_OBSERVER\n'
            r'.*?(?=^  UpdateTabStripMargin\(\);\n)',
            re.DOTALL,
        )
        matches = list(observer_pattern.finditer(ctor_body))
        if len(matches) != 1:
            raise RuntimeError(
                f'{rel}: expected one complete tab-search observer block before '
                f'UpdateTabStripMargin(), found {len(matches)}'
            )
        match = matches[0]
        ctor_body = (
            ctor_body[:match.start()] + ctor_add + ctor_body[match.end():]
        )
    else:
        if ctor_body.count(ctor_anchor) != 1:
            raise RuntimeError(f'{rel}: primary-constructor UpdateTabStripMargin anchor missing')
        ctor_body = ctor_body.replace(ctor_anchor, ctor_add + ctor_anchor, 1)
    source = source[:cs] + ctor_body + source[ce:]

    caption_anchor = 'if (render_tab_search_before_tab_strip_ && tab_search_container_ &&\n      tab_search_container_->GetLocalBounds().Intersects('
    caption_replacement = 'if (render_tab_search_before_tab_strip_ && tab_search_container_ &&\n      HasActiveTabSearchContent() &&\n      tab_search_container_->GetLocalBounds().Intersects('
    if caption_anchor in source:
        source = source.replace(caption_anchor, caption_replacement, 1)
    elif caption_replacement not in source:
        raise RuntimeError(f'{rel}: tab-search caption hit-test anchor missing')
    layout_signature = 'void TabStripRegionView::Layout(PassKey)'
    layout_start, layout_end = function_bounds(
        source, layout_signature, f'{rel}: Layout')
    layout_body = source[layout_start:layout_end]
    layout_marker = 'PORTABLE_TAB_SEARCH_LAYOUT_VISIBILITY'
    if layout_marker not in layout_body:
        # Recognize the complete manual-positioning sequence in Layout(), but
        # do not depend on Chromium's exact whitespace/line wrapping. The
        # function scope prevents matching similarly named code elsewhere.
        manual_layout_pattern = re.compile(
            r'(?m)^(?P<indent>[ \t]*)if[ \t]*\([ \t]*product_specifications_button_[ \t]*\)[ \t]*\{'
            r'\s*AdjustViewBoundsRect[ \t]*\([ \t]*product_specifications_button_[ \t]*,[ \t]*0[ \t]*\)[ \t]*;'
            r'\s*\}\s*'
            r'(?:const\s+)?int\s+product_specifications_button_width\s*=\s*'
            r'product_specifications_button_\s*\?\s*'
            r'product_specifications_button_->GetPreferredSize\s*\(\s*\)\s*'
            r'\.\s*width\s*\(\s*\)\s*'
            r':\s*0[ \t]*;\s*'
            r'AdjustViewBoundsRect\s*\(\s*tab_search_container_\s*,\s*'
            r'product_specifications_button_width[ \t]*\)[ \t]*;',
            re.DOTALL,
        )
        manual_matches = list(manual_layout_pattern.finditer(layout_body))
        if len(manual_matches) == 1:
            match = manual_matches[0]
            indent = match.group('indent')
            manual_replacement = f'''{indent}// {layout_marker}
{indent}if (product_specifications_button_ &&
{indent}    product_specifications_button_->GetVisible()) {{
{indent}  AdjustViewBoundsRect(product_specifications_button_, 0);
{indent}}}
{indent}int product_specifications_button_width =
{indent}    product_specifications_button_ &&
{indent}            product_specifications_button_->GetVisible()
{indent}        ? product_specifications_button_->GetPreferredSize().width()
{indent}        : 0;
{indent}if (HasActiveTabSearchContent()) {{
{indent}  AdjustViewBoundsRect(tab_search_container_,
{indent}                       product_specifications_button_width);
{indent}}} else {{
{indent}  tab_search_container_->SetBoundsRect(gfx::Rect());
{indent}}}'''
            layout_body = (
                layout_body[:match.start()] + manual_replacement +
                layout_body[match.end():]
            )
        elif (
            'if (HasActiveTabSearchContent())' in layout_body and
            'tab_search_container_->SetBoundsRect(gfx::Rect());' in layout_body and
            'product_specifications_button_->GetVisible()' in layout_body
        ):
            # Accept the previous unmarked replacement so reruns remain safe.
            marker_pos = layout_body.index('if (HasActiveTabSearchContent())')
            line_start = layout_body.rfind('\n', 0, marker_pos) + 1
            indent = layout_body[line_start:marker_pos]
            layout_body = (
                layout_body[:line_start] + indent + '// ' + layout_marker + '\n' +
                layout_body[line_start:]
            )
        else:
            relevant_lines = [
                f'{index}: {line}'
                for index, line in enumerate(layout_body.splitlines(), 1)
                if any(token in line for token in (
                    'tab_search_container_', 'product_specifications_button_',
                    'AdjustViewBoundsRect', 'product_specifications_button_width',
                ))
            ]
            details = '\n'.join(relevant_lines[:40]) or '<no matching layout statements>'
            raise RuntimeError(
                f'{rel}: could not identify the tab-search manual-layout block in Layout(); '
                f'found {len(manual_matches)} candidate blocks. Relevant lines:\n{details}'
            )
    source = source[:layout_start] + layout_body + source[layout_end:]

    loop_anchor = '''    if (child != tab_strip_container_ && child != reserved_grab_handle_space_ &&
        child->GetVisible() &&'''
    loop_replacement = '''    if (child != tab_strip_container_ && child != reserved_grab_handle_space_ &&
        (child != tab_search_container_ || HasActiveTabSearchContent()) &&
        child->GetVisible() &&'''
    if loop_anchor in source:
        source = source.replace(loop_anchor, loop_replacement, 1)
    elif loop_replacement not in source:
        raise RuntimeError(f'{rel}: generic tab-search hit-test loop anchor missing')

    cb_marker = 'PORTABLE_TAB_SEARCH_VISIBILITY_CALLBACK'
    if cb_marker not in source:
        anchor = 'void TabStripRegionView::UpdateTabStripMargin() {\n'
        callback = r'''bool TabStripRegionView::HasActiveTabSearchContent() {
  if (!tab_search_container_) {
    return false;
  }
  auto* search_button = tab_search_container_->tab_search_button();
  auto* auto_tab_group_button = tab_search_container_->auto_tab_group_button();
  auto* tab_declutter_button = tab_search_container_->tab_declutter_button();
  return (search_button && search_button->GetVisible()) ||
         (auto_tab_group_button && auto_tab_group_button->GetWidthFactor() > 0) ||
         (tab_declutter_button && tab_declutter_button->GetWidthFactor() > 0);
}

void TabStripRegionView::UpdatePortableTabSearchVisibility() {
  if (!tab_search_container_) {
    return;
  }
  auto* search_button = tab_search_container_->tab_search_button();
  if (!search_button) {
    return;
  }

  const bool should_show =
      !profile_ || profile_->GetPrefs()->GetBoolean(
                       prefs::kPortableTabSearchButtonVisible);
  if (search_button->GetVisible() == should_show) {
    return;
  }

  // Keep the container alive: transient tab-organization buttons share it.
  search_button->SetVisible(should_show);
  UpdateTabStripMargin();
  PreferredSizeChanged();
  InvalidateLayout();
}

'''
        if source.count(anchor) != 1:
            raise RuntimeError(f'{rel}: UpdateTabStripMargin definition anchor missing')
        source = source.replace(anchor, '// ' + cb_marker + '\n' + callback + anchor, 1)

    old_formula = '''    tab_strip_left_margin = tab_strip_left_margin.value() +
                            GetLayoutConstant(TAB_STRIP_PADDING) +
                            GetLayoutConstant(TAB_STRIP_PADDING) -
                            TabStyle::Get()->GetBottomCornerRadius();'''
    new_formula = '''    tab_strip_left_margin = tab_strip_left_margin.value() +
                            GetLayoutConstant(TAB_STRIP_PADDING) -
                            TabStyle::Get()->GetBottomCornerRadius();'''
    if old_formula in source:
        source = source.replace(old_formula, new_formula, 1)
    elif new_formula not in source:
        raise RuntimeError(f'{rel}: tab search left-margin formula not recognized')

    margin_anchor = 'if (tab_search_container_ && render_tab_search_before_tab_strip_) {'
    margin_replacement = '''const bool search_container_has_content = HasActiveTabSearchContent();
  const bool product_button_visible =
      product_specifications_button_ && product_specifications_button_->GetVisible();
  if (render_tab_search_before_tab_strip_ &&
      (search_container_has_content || product_button_visible)) {'''
    if margin_anchor in source:
        source = source.replace(margin_anchor, margin_replacement, 1)
    elif margin_replacement not in source:
        raise RuntimeError(f'{rel}: tab-search margin visibility anchor missing')
    old_search_check = '    CHECK(tab_search_container_->GetProperty(views::kViewIgnoredByLayoutKey));'
    new_search_check = '''    if (search_container_has_content) {
      CHECK(tab_search_container_->GetProperty(views::kViewIgnoredByLayoutKey));
    }'''
    if new_search_check in source:
        pass
    elif old_search_check in source:
        source = source.replace(old_search_check, new_search_check, 1)
    else:
        raise RuntimeError(f'{rel}: tab-search ignored-by-layout check not recognized')

    old_width = '''    int product_specifications_button_width =
        product_specifications_button_
            ? product_specifications_button_->GetPreferredSize().width()
            : 0;
    tab_strip_left_margin = tab_search_container_->GetPreferredSize().width() +
                            product_specifications_button_width;'''
    new_width = '''    const int product_specifications_button_width =
        product_button_visible
            ? product_specifications_button_->GetPreferredSize().width()
            : 0;
    const int search_container_width =
        search_container_has_content ? tab_search_container_->GetPreferredSize().width()
                                    : 0;
    tab_strip_left_margin = search_container_width +
                            product_specifications_button_width;'''
    if old_width in source:
        source = source.replace(old_width, new_width, 1)
    elif new_width not in source:
        raise RuntimeError(f'{rel}: tab-search visible-width calculation not recognized')

    old_margin_setter = '''  if (tab_strip_left_margin.has_value() || tab_strip_right_margin.has_value()) {
    tab_strip_container_->SetProperty(
        views::kMarginsKey,
        gfx::Insets::TLBR(0, tab_strip_left_margin.value_or(0), 0,
                          tab_strip_right_margin.value_or(0)));
  }'''
    new_margin_setter = '''  tab_strip_container_->SetProperty(
      views::kMarginsKey,
      gfx::Insets::TLBR(0, tab_strip_left_margin.value_or(0), 0,
                        tab_strip_right_margin.value_or(0)));'''
    if old_margin_setter in source:
        source = source.replace(old_margin_setter, new_margin_setter, 1)
    elif new_margin_setter not in source:
        raise RuntimeError(f'{rel}: tab-strip margin setter not recognized')
    for required in ('PORTABLE_TAB_SEARCH_VISIBILITY_CALLBACK',
                     'PORTABLE_TAB_SEARCH_LAYOUT_VISIBILITY',
                     'kPortableTabSearchButtonVisible',
                     'HasActiveTabSearchContent()',
                     '(child != tab_search_container_ || HasActiveTabSearchContent())',
                     'tab_search_container_->tab_search_button()',
                     'GetWidthFactor() > 0',
                     'product_specifications_button_ && product_specifications_button_->GetVisible()'):
        if required not in source:
            raise RuntimeError(f'{rel}: tab-search visibility patch incomplete: {required}')
    write_if_changed(path, path.read_text(encoding='utf-8'), source)

    rel = 'chrome/browser/resources/settings/appearance_page/appearance_page.html'
    path, source = read_source(root, rel)
    html_marker = 'PORTABLE_TAB_SEARCH_BUTTON_VISIBILITY_TOGGLE'
    if html_marker not in source:
        anchor = '        <settings-toggle-button class="hr" id="showSavedTabGroups"\n'
        toggle = '''        <!-- PORTABLE_TAB_SEARCH_BUTTON_VISIBILITY_TOGGLE -->
        <settings-toggle-button class="hr" id="portableTabSearchButton"
            pref="{{prefs.tab_search.portable_button_visible}}"
            label="$i18n{portableShowTabSearchButton}">
        </settings-toggle-button>
'''
        if source.count(anchor) != 1:
            raise RuntimeError(f'{rel}: Show Saved Tab Groups anchor missing')
        source = source.replace(anchor, toggle + anchor, 1)
    write_if_changed(path, path.read_text(encoding='utf-8'), source)

    rel = 'chrome/app/settings_strings.grdp'
    path, source = read_source(root, rel)
    string_id = 'IDS_SETTINGS_PORTABLE_SHOW_TAB_SEARCH_BUTTON'
    if string_id not in source:
        closing = '</grit-part>'
        message = '''  <message name="IDS_SETTINGS_PORTABLE_SHOW_TAB_SEARCH_BUTTON" desc="Label for showing the tab search button">
    Показывать кнопку поиска вкладок
  </message>
'''
        if source.count(closing) != 1:
            raise RuntimeError(f'{rel}: grit-part closing tag missing or ambiguous')
        source = source.replace(closing, message + closing, 1)
    write_if_changed(path, path.read_text(encoding='utf-8'), source)

    rel = 'chrome/browser/ui/webui/settings/settings_localized_strings_provider.cc'
    path, source = read_source(root, rel)
    mapping_key = 'portableShowTabSearchButton'
    if mapping_key not in source:
        anchor = '      {"showBookmarksBar", IDS_SETTINGS_SHOW_BOOKMARKS_BAR},\n'
        if source.count(anchor) != 1:
            raise RuntimeError(f'{rel}: showBookmarksBar localized mapping missing')
        source = source.replace(anchor, anchor +
            '      {"portableShowTabSearchButton", IDS_SETTINGS_PORTABLE_SHOW_TAB_SEARCH_BUTTON},\n', 1)
    write_if_changed(path, path.read_text(encoding='utf-8'), source)

    rel = 'chrome/browser/extensions/api/settings_private/prefs_util.cc'
    path, source = read_source(root, rel)
    include = '#include "chrome/common/pref_names.h"\n'
    if include not in source:
        anchor = '#include "chrome/browser/extensions/api/settings_private/prefs_util.h"\n'
        if source.count(anchor) != 1:
            match = re.search(r'(?m)^#include [^\n]+\n', source)
            if not match: raise RuntimeError(f'{rel}: no include anchor')
            source = source[:match.end()] + include + source[match.end():]
        else:
            source = source.replace(anchor, anchor + include, 1)
    key_ref = '::prefs::kPortableTabSearchButtonVisible'
    if key_ref not in source:
        pattern = re.compile(
            r'(?m)^(?P<indent>[ \t]*)\(\*s_allowlist\)\[::prefs::kTabSearchRightAligned\]\s*=\s*\n'
            r'(?P=indent)[ \t]*settings_api::PrefType::kBoolean;'
        )
        matches = list(pattern.finditer(source))
        if len(matches) != 1:
            raise RuntimeError(f'{rel}: tab-search right-aligned boolean allowlist missing ({len(matches)})')
        match = matches[0]
        insertion = match.group(0) + (
            '\n' + match.group('indent') + '(*s_allowlist)[::prefs::kPortableTabSearchButtonVisible] =\n' +
            match.group('indent') + '    settings_api::PrefType::kBoolean;'
        )
        source = source[:match.start()] + insertion + source[match.end():]
    write_if_changed(path, path.read_text(encoding='utf-8'), source)
def main() -> int:
    try:
        if len(sys.argv) != 2:
            raise RuntimeError("Usage: apply_portable_bookmark_editor_window.py <chromium-source-tree>")
        root = Path(sys.argv[1]).resolve()
        if not (root / "chrome/VERSION").is_file():
            raise RuntimeError(f"Not a Chromium source tree: {root}")
        # The input source must already have been processed by the appearance
        # and runtime processors from the repository's existing build hook.
        patch_bookmark_editor(root)
        add_message_handler(root)
        patch_bookmarks_webui(root)
        patch_background_and_autohide(root)
        patch_javascript_bookmark_icon(root)
        patch_menu_item_view(root)
        patch_bookmark_folder_menu(root)
        patch_browser_compact_refresh(root)
        patch_compact_location_bar_alignment(root)
        patch_bookmark_duplicate_drop(root)
        print(
            "Applied portable bookmark appearance editor tab, WebUI save/load, "
            "working hover-pill color, window-wide bookmark-bar auto-hide, "
            "improved JS bookmark icons and folder-menu favicon updates. "
            "The experimental Tab Search layout override is disabled; Chromium defaults remain."
        )
        return 0
    except Exception as exc:
        print(f"ERROR applying portable bookmark appearance tab editor: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
