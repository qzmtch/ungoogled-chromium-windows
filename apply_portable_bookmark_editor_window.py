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
      const fieldStyle = 'box-sizing:border-box;width:100%;min-height:32px;padding:6px 9px;border:1px solid var(--cr-separator-color,#c7c7c7);border-radius:6px;background:var(--cr-input-background-color,#fff);color:inherit;font:inherit;';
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
      preview.style.cssText = 'width:24px;height:24px;object-fit:contain;image-rendering:auto;';
      let iconData = data.iconData || '';
      let removeIcon = false;
      if (iconData) preview.src = `data:image/png;base64,${iconData}`;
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
          preview.src = dataUrl;
          status.textContent = '';
        } catch (error) {
          status.textContent = error instanceof Error ? error.message : String(error);
        }
      });
      iconControls.append(preview, chooseButton, removeButton, fileInput);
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
          window.location.assign('chrome://bookmarks/');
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


def patch_background_and_autohide(root: Path) -> None:
    rel = "chrome/browser/ui/views/bookmarks/bookmark_bar_view.cc"
    path, source = read_source(root, rel)
    anchor = '#include "chrome/browser/ui/views/bookmarks/bookmark_bar_view.h"\n'
    for include in (
        '#include "ui/views/animation/ink_drop.h"\n',
        '#include "ui/views/animation/ink_drop_host.h"\n',
    ):
        source = ensure_include(source, include, anchor, f"{rel}: {include.strip()}")
    marker = "PORTABLE_BOOKMARK_APPEARANCE_HOVER_PILL_COLOR"
    if marker not in source:
        pattern = re.compile(
            r'const int radius = read_appearance_int\(\s*'
            r'"portable\.appearance\.corner_radius",\s*3,\s*0,\s*12\);\s*'
            r'button->SetBackground\(views::CreateRoundedRectBackground\(custom_background, radius\)\);'
        )
        replacement = (
            "// PORTABLE_BOOKMARK_APPEARANCE_HOVER_PILL_COLOR\n"
            "    if (auto* ink_drop = views::InkDrop::Get(button)) {\n"
            "      ink_drop->SetBaseColor(custom_background);\n"
            "    }"
        )
        source, count = pattern.subn(replacement, source, count=1)
        if count != 1:
            raise RuntimeError(f"{rel}: could not replace rectangular background with hover-pill color")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)

    rel = "chrome/browser/ui/views/frame/browser_view.cc"
    path, source = read_source(root, rel)
    source = ensure_include(
        source,
        '#include "components/bookmarks/common/bookmark_pref_names.h"\n',
        '#include "chrome/browser/profiles/profile.h"\n',
        f"{rel}: bookmark-bar preference include")
    # The reveal observer must also see events crossing Chromium's child/native
    # targets. The application monitor is the same pattern used by Views' own
    # MouseWatcher. The OnEvent guard below checks the user's visibility pref,
    # not the transient HIDDEN state imposed by auto-hide itself.
    old_monitor = "views::EventMonitor::CreateWindowMonitor("
    new_monitor = "views::EventMonitor::CreateApplicationMonitor("
    if old_monitor in source:
        if source.count(old_monitor) != 1:
            raise RuntimeError(f"{rel}: ambiguous bookmark-bar EventMonitor factory")
        source = source.replace(old_monitor, new_monitor, 1)
    elif new_monitor not in source:
        raise RuntimeError(f"{rel}: bookmark-bar EventMonitor factory not found")
    # The runtime processor inserts the state guard with Chromium-style
    # continuation indentation. Match it inside OnEvent() only, rather than
    # relying on an exact number of spaces or searching the whole translation unit.
    event_signature = "void BrowserView::OnEvent(const ui::Event& event) {"
    event_start, event_end = function_bounds(
        source, event_signature, f"{rel}: bookmark-bar auto-hide OnEvent"
    )
    event_body = source[event_start:event_end]
    state_guard = re.compile(
        r"(?m)^(?P<indent>[ \t]*)bookmark_bar_state\(\) != BookmarkBar::SHOW\) \{[ \t]*$"
    )
    matches = list(state_guard.finditer(event_body))
    preference_guard = re.compile(
        r"(?m)^[ \t]*!browser_->GetProfile\(\)->GetPrefs\(\)->GetBoolean\(\n"
        r"[ \t]*bookmarks::prefs::kShowBookmarkBar\)\) \{$"
    )
    if len(matches) == 1:
        indent = matches[0].group("indent")
        replacement = (
            f"{indent}!browser_->GetProfile()->GetPrefs()->GetBoolean(\n"
            f"{indent}    bookmarks::prefs::kShowBookmarkBar)) {{"
        )
        event_body = state_guard.sub(replacement, event_body, count=1)
        source = source[:event_start] + event_body + source[event_end:]
    elif len(matches) == 0 and len(list(preference_guard.finditer(event_body))) == 1:
        # Already migrated by a previous run.
        pass
    else:
        raise RuntimeError(
            f"{rel}: expected one old bookmark_bar_state guard or one migrated "
            f"kShowBookmarkBar guard inside OnEvent(); found {len(matches)} old guards"
        )
    if state_guard.search(event_body):
        raise RuntimeError(f"{rel}: obsolete hidden-state guard remains inside OnEvent()")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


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
    marker = "PORTABLE_BOOKMARK_APPEARANCE_FOLDER_MENU_STYLE"
    if marker not in source:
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
      static constexpr gfx::PathElement kPortableJavascriptBookmarkPath[] = {
          gfx::CANVAS_DIMENSIONS, 24,
          gfx::NEW_PATH, gfx::STROKE, 2.0f,
          gfx::MOVE_TO, 3.0f, 4.0f,
          gfx::LINE_TO, 10.5f, 4.0f,
          gfx::MOVE_TO, 8.5f, 4.0f,
          gfx::LINE_TO, 8.5f, 16.0f,
          gfx::CUBIC_TO, 8.5f, 19.0f, 6.6f, 21.0f, 4.4f, 21.0f,
          gfx::CUBIC_TO, 2.7f, 21.0f, 1.6f, 20.0f, 1.0f, 18.2f,
          gfx::NEW_PATH, gfx::STROKE, 2.0f,
          gfx::MOVE_TO, 22.5f, 7.0f,
          gfx::CUBIC_TO, 21.5f, 5.0f, 19.5f, 4.0f, 16.8f, 4.0f,
          gfx::CUBIC_TO, 14.0f, 4.0f, 12.2f, 5.5f, 12.2f, 8.0f,
          gfx::CUBIC_TO, 12.2f, 10.5f, 14.3f, 11.7f, 17.1f, 12.7f,
          gfx::CUBIC_TO, 19.9f, 13.7f, 22.0f, 15.0f, 22.0f, 17.5f,
          gfx::CUBIC_TO, 22.0f, 20.0f, 19.8f, 21.5f, 16.7f, 21.5f,
          gfx::CUBIC_TO, 14.2f, 21.5f, 12.0f, 20.5f, 10.8f, 18.7f,
      };
      static const gfx::VectorIconRep kPortableJavascriptBookmarkReps[] = {
          {kPortableJavascriptBookmarkPath},
      };
      static constexpr gfx::VectorIcon kPortableJavascriptBookmarkIcon(
          kPortableJavascriptBookmarkReps, 1, "portable_javascript_bookmark_menu");
      child_menu_item->SetIcon(ui::ImageModel::FromVectorIcon(
          kPortableJavascriptBookmarkIcon, SkColorSetRGB(80, 180, 255), 16));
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
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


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
        patch_menu_item_view(root)
        patch_bookmark_folder_menu(root)
        print(
            "Applied portable bookmark appearance editor tab, WebUI save/load, "
            "hover-pill color, bookmark-bar reveal fix and folder-menu styling."
        )
        return 0
    except Exception as exc:
        print(f"ERROR applying portable bookmark appearance tab editor: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
