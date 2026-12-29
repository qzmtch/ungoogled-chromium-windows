#!/usr/bin/env python3
"""Build the Bookmark Appearance Manager page and its native WebUI bridge.

This is a dedicated temporary source processor for the Bookmark Appearance Manager feature.
It reuses the established BookmarkNode MetaInfo and BookmarkIcons storage contract.
It is invoked by the legacy UI processor; no portableization/build-hook logic is changed.
"""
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
        "  void HandleGetPortableBookmarkTree(const base::Value::List& args);\n"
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
        '#include "base/strings/string_number_conversions.h"\n',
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
  // PORTABLE_BOOKMARK_APPEARANCE_TREE_MESSAGE
  web_ui()->RegisterMessageCallback(
      "getPortableBookmarkTree",
      base::BindRepeating(
          &BookmarksMessageHandler::HandleGetPortableBookmarkTree,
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
    if (!width || !height || width > 20 || height > 20 ||
        !base::CreateDirectory(icon_directory) ||
        !base::WriteFile(icon_path, png_data)) {
      ResolveJavascriptCallback(callback_id, base::Value(false));
      return;
    }
    set_value("portable.appearance.icon_file",
              base::NumberToString(node->id()) + ".png");

    // The icon path stays the same when a user replaces a PNG. Without a
    // metadata change BookmarkModel may not notify BookmarkBarView, leaving
    // the old ImageModel on the existing button until a later favicon refresh.
    std::string previous_revision;
    node->GetMetaInfo("portable.appearance.icon_revision", &previous_revision);
    int icon_revision = 0;
    base::StringToInt(previous_revision, &icon_revision);
    if (icon_revision < 0 || icon_revision >= 2000000000) {
      icon_revision = 0;
    }
    updated["portable.appearance.icon_revision"] =
        base::NumberToString(icon_revision + 1);
  }

  model->SetNodeMetaInfoMap(node, updated);
  if (remove_icon && previous_icon == base::NumberToString(node->id()) + ".png") {
    base::DeleteFile(icon_path);
  }
  ResolveJavascriptCallback(callback_id, base::Value(true));
}

// PORTABLE_BOOKMARK_APPEARANCE_TREE_HANDLER_IMPL
void BookmarksMessageHandler::HandleGetPortableBookmarkTree(
    const base::Value::List& args) {
  AllowJavascript();
  if (args.empty()) {
    return;
  }
  const base::Value& callback_id = args[0];
  Profile* profile = Profile::FromWebUI(web_ui());
  bookmarks::BookmarkModel* model =
      BookmarkModelFactory::GetForBrowserContext(profile);
  if (!model || !model->loaded() || !model->bookmark_bar_node()) {
    ResolveJavascriptCallback(callback_id, base::Value::Dict());
    return;
  }

  auto serialize_node = [](auto&& self,
                           const bookmarks::BookmarkNode* node)
      -> base::Value::Dict {
    base::Value::Dict result;
    result.Set("id", base::NumberToString(node->id()));
    result.Set("title", base::UTF16ToUTF8(node->GetTitle()));
    result.Set("url", node->is_url() ? node->url().spec() : std::string());
    result.Set("isFolder", node->is_folder());
    base::Value::List children;
    for (const auto& child : node->children()) {
      children.Append(self(self, child.get()));
    }
    result.Set("children", std::move(children));
    return result;
  };

  auto serialize_root = [&serialize_node](const bookmarks::BookmarkNode* root) {
    base::Value::List children;
    if (root) {
      for (const auto& child : root->children()) {
        children.Append(serialize_node(serialize_node, child.get()));
      }
    }
    return children;
  };

  base::Value::Dict result;
  result.Set("local", serialize_root(model->bookmark_bar_node()));
  result.Set("account", serialize_root(model->account_bookmark_bar_node()));
  ResolveJavascriptCallback(callback_id, std::move(result));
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
        '#include "chrome/browser/ui/singleton_tabs.h"\n',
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
  const GURL editor_url(
      "chrome://bookmarks/?portable-appearance=manager#" +
      base::NumberToString(details_.existing_node->id()));
  // Match the manager tab without its fragment, but navigate the existing tab
  // to the new fragment so the WebUI hashchange handler selects this bookmark.
  views::Widget* editor_widget = GetWidget();
  ShowSingletonTabOverwritingNTP(
      browser, editor_url, NavigateParams::IGNORE_AND_NAVIGATE);
  editor_widget->Close();
}'''
        source = source[:start] + replacement + source[end:]

    for required in (init_marker, toggle_marker, "ShowSingletonTabOverwritingNTP",
                     "NavigateParams::IGNORE_AND_NAVIGATE",
                     "chrome://bookmarks/?portable-appearance=manager#"):
        if required not in source:
            raise RuntimeError(f"{rel}: tab editor integration incomplete: {required}")
    if "PORTABLE_BOOKMARK_APPEARANCE_MODAL_DIALOG" in source or "CreateDialogWidget(" in source:
        raise RuntimeError(f"{rel}: old modal editor code remains")
    write_if_changed(path, path.read_text(encoding="utf-8"), source)


def patch_bookmarks_webui(root: Path) -> None:
    # The native Bookmark Manager router normally rewrites the query string
    # to only its own q/id parameters. Preserve our appearance-mode flag while
    # the overlay is active so normal startup routing does not close it.
    router_rel = "chrome/browser/resources/bookmarks/router.ts"
    router_path, router_source = read_source(root, router_rel)
    router_marker = "PORTABLE_BOOKMARK_APPEARANCE_PRESERVE_QUERY_FLAG"
    if router_marker not in router_source:
        router_anchor = "    const queryParams = new URLSearchParams();\n"
        router_addition = (
            router_anchor
            + "    // PORTABLE_BOOKMARK_APPEARANCE_PRESERVE_QUERY_FLAG\n"
            + "    if (new URLSearchParams(location.search).get('portable-appearance') === 'manager') {\n"
            + "      queryParams.set('portable-appearance', 'manager');\n"
            + "    }\n"
        )
        router_source = replace_once(
            router_source, router_anchor, router_addition,
            f"{router_rel}: preserve appearance route query")
    write_if_changed(router_path, router_path.read_text(encoding="utf-8"), router_source)

    rel = "chrome/browser/resources/bookmarks/app.ts"
    path, source = read_source(root, rel)
    if "sendWithPromise" not in source:
        anchor = "import {assert} from 'chrome://resources/js/assert.js';\n"
        source = replace_once(source, anchor,
                              anchor + "import {sendWithPromise} from 'chrome://resources/js/cr.js';\n",
                              f"{rel}: sendWithPromise import")
    if "import {CrRouter} from 'chrome://resources/js/cr_router.js';\n" not in source:
        anchor = "import {assert} from 'chrome://resources/js/assert.js';\n"
        source = replace_once(
            source, anchor,
            anchor + "import {CrRouter} from 'chrome://resources/js/cr_router.js';\n",
            f"{rel}: Bookmark Manager router import")
    connected_marker = "PORTABLE_BOOKMARK_APPEARANCE_TAB_INIT_CALL"
    if connected_marker not in source:
        anchor = "    this.dndManager_ = new DndManager();\n    this.dndManager_.init();\n"
        addition = anchor + "    // PORTABLE_BOOKMARK_APPEARANCE_TAB_INIT_CALL\n    void this.initializePortableAppearanceEditor_();\n"
        source = replace_once(source, anchor, addition, f"{rel}: editor init call")

    method_marker = "PORTABLE_BOOKMARK_APPEARANCE_TAB_EDITOR_METHOD"
    if method_marker not in source:
        method = r'''
  // PORTABLE_BOOKMARK_APPEARANCE_TAB_EDITOR_METHOD
  private async initializePortableAppearanceEditor_(): Promise<void> {
    const params = new URLSearchParams(location.search);
    if (params.get('portable-appearance') !== 'manager' || !document.body) {
      return;
    }
    if (document.getElementById('portable-bookmark-appearance-manager') ||
        document.body.dataset['portableAppearanceManagerOpening'] === '1') {
      return;
    }
    document.body.dataset['portableAppearanceManagerOpening'] = '1';

    try {
      const tree = await sendWithPromise('getPortableBookmarkTree') as PortableBookmarkTreeData | null;
      if (new URLSearchParams(location.search).get('portable-appearance') !== 'manager') {
        delete document.body.dataset['portableAppearanceManagerOpening'];
        return;
      }
      const localNodes = tree?.local || [];
      const accountNodes = tree?.account || [];
      const allNodes: PortableBookmarkTreeNode[] = [];
      const collect = (nodes: PortableBookmarkTreeNode[]): void => {
        for (const node of nodes) {
          allNodes.push(node);
          collect(node.children || []);
        }
      };
      collect(localNodes);
      collect(accountNodes);

      const page = document.createElement('section');
      page.id = 'portable-bookmark-appearance-manager';
      page.dataset['dirty'] = '0';
      page.dataset['selectedId'] = '';
      page.style.cssText = 'position:fixed;inset:0;z-index:10000;display:flex;flex-direction:column;overflow:hidden;background:var(--cr-card-background-color,#fff);color:var(--cr-primary-text-color,#202124);font:13px Arial,sans-serif;';
      const interactionStyle = document.createElement('style');
      interactionStyle.textContent = [
        '#portable-bookmark-appearance-manager button { transition:background-color 120ms ease,border-color 120ms ease,filter 120ms ease,box-shadow 120ms ease; }',
        '#portable-bookmark-appearance-manager button:not(.portable-manager-primary):hover:not(:disabled) { background-color:color-mix(in srgb,var(--cr-primary-text-color,#202124) 9%,transparent) !important; border-color:color-mix(in srgb,var(--cr-primary-text-color,#202124) 28%,transparent); }',
        '#portable-bookmark-appearance-manager button.portable-manager-primary:hover:not(:disabled) { filter:brightness(.92); box-shadow:0 1px 3px rgba(0,0,0,.18); }',
        '#portable-bookmark-appearance-manager button:active:not(:disabled) { filter:brightness(.88); }',
        '#portable-bookmark-appearance-manager button:focus-visible, #portable-bookmark-appearance-manager input:focus-visible, #portable-bookmark-appearance-manager select:focus-visible, #portable-bookmark-appearance-manager summary:focus-visible { outline:2px solid var(--cr-focus-outline-color,#1a73e8); outline-offset:2px; }',
        '#portable-bookmark-appearance-manager input:not([type=checkbox]), #portable-bookmark-appearance-manager select, #portable-bookmark-appearance-manager textarea { transition:border-color 120ms ease,background-color 120ms ease,box-shadow 120ms ease; }',
        '#portable-bookmark-appearance-manager input:not([type=checkbox]):hover, #portable-bookmark-appearance-manager select:hover, #portable-bookmark-appearance-manager textarea:hover { border-color:var(--cr-focus-outline-color,#1a73e8) !important; background-color:color-mix(in srgb,var(--cr-primary-text-color,#202124) 8%,transparent) !important; }',
        '#portable-bookmark-appearance-manager input:not([type=checkbox]):focus, #portable-bookmark-appearance-manager select:focus, #portable-bookmark-appearance-manager textarea:focus { border-color:var(--cr-focus-outline-color,#1a73e8) !important; box-shadow:0 0 0 1px var(--cr-focus-outline-color,#1a73e8); }',
        '#portable-bookmark-appearance-manager .portable-manager-field { border-radius:6px; transition:background-color 120ms ease; }',
        '#portable-bookmark-appearance-manager .portable-manager-field:hover { background-color:color-mix(in srgb,var(--cr-primary-text-color,#202124) 3%,transparent); }',
        '#portable-bookmark-appearance-manager input[type=checkbox] { accent-color:var(--cr-focus-outline-color,#1a73e8); cursor:pointer; }',
        '#portable-bookmark-appearance-manager .portable-manager-checkbox { border-radius:5px; transition:background-color 120ms ease; }',
        '#portable-bookmark-appearance-manager .portable-manager-checkbox:hover { background-color:color-mix(in srgb,var(--cr-primary-text-color,#202124) 7%,transparent); }',
        '#portable-bookmark-appearance-manager summary:hover { background-color:color-mix(in srgb,var(--cr-primary-text-color,#202124) 8%,transparent); text-decoration:underline; }',
        '#portable-bookmark-appearance-manager aside button { border-radius:5px; }',
        '#portable-bookmark-appearance-manager aside button:hover:not(:disabled) { background-color:color-mix(in srgb,var(--cr-primary-text-color,#202124) 10%,transparent) !important; }',
        '#portable-bookmark-appearance-manager button:disabled { opacity:.55; cursor:default; }',
      ].join('\n');
      page.append(interactionStyle);
      const header = document.createElement('header');
      header.style.cssText = 'height:54px;min-height:54px;box-sizing:border-box;display:flex;align-items:center;justify-content:space-between;gap:12px;padding:0 18px;border-bottom:1px solid var(--cr-separator-color,#dadce0);';
      const heading = document.createElement('div');
      heading.textContent = 'Оформление закладок';
      heading.style.cssText = 'font-size:17px;font-weight:600;';
      const closeButton = document.createElement('button');
      closeButton.type = 'button';
      closeButton.textContent = 'Закрыть';
      closeButton.style.cssText = 'min-height:30px;padding:0 12px;border:1px solid var(--cr-separator-color,#c7c7c7);border-radius:6px;background:transparent;color:inherit;cursor:pointer;';
      header.append(heading, closeButton);

      const workspace = document.createElement('main');
      workspace.style.cssText = 'display:flex;flex:1;min-height:0;min-width:0;';
      const sidebar = document.createElement('aside');
      sidebar.style.cssText = 'box-sizing:border-box;display:flex;flex-direction:column;flex:0 0 285px;min-width:220px;max-width:34vw;min-height:0;border-right:1px solid var(--cr-separator-color,#dadce0);background:color-mix(in srgb,var(--cr-card-background-color,#fff) 92%,var(--cr-primary-text-color,#202124) 8%);';
      const sidebarHeading = document.createElement('div');
      sidebarHeading.textContent = 'Панель закладок';
      sidebarHeading.style.cssText = 'flex:none;padding:13px 14px 9px;font-weight:600;';
      const treeContainer = document.createElement('div');
      treeContainer.style.cssText = 'flex:1;min-height:0;overflow:auto;padding:0 7px 12px;';
      sidebar.append(sidebarHeading, treeContainer);

      const editorPane = document.createElement('section');
      editorPane.style.cssText = 'display:flex;flex:1;flex-direction:column;min-width:0;min-height:0;';
      const editorContent = document.createElement('div');
      editorContent.style.cssText = 'flex:1;min-height:0;overflow:auto;padding:16px 20px 20px;';
      const footer = document.createElement('footer');
      footer.style.cssText = 'flex:none;display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 18px;border-top:1px solid var(--cr-separator-color,#dadce0);background:var(--cr-card-background-color,#fff);';
      editorPane.append(editorContent, footer);
      workspace.append(sidebar, editorPane);
      page.append(header, workspace);
      document.body.append(page);

      const buttonStyle = 'min-height:30px;padding:0 10px;border:1px solid var(--cr-separator-color,#c7c7c7);border-radius:6px;background:transparent;color:inherit;cursor:pointer;font:inherit;';
      const primaryButtonStyle = 'min-height:32px;padding:0 16px;border:1px solid var(--cr-focus-outline-color,#1a73e8);border-radius:6px;background:var(--cr-button-background-color,#1a73e8);color:white;cursor:pointer;font:500 13px Arial,sans-serif;';
      const fieldStyle = 'box-sizing:border-box;width:100%;min-width:0;min-height:30px;padding:4px 7px;border:1px solid color-mix(in srgb,currentColor 30%,transparent);border-radius:5px;background:color-mix(in srgb,currentColor 5%,transparent);color:inherit;font:inherit;color-scheme:inherit;';
      const expandedFolders = new Set<string>();
      const expandAll = (nodes: PortableBookmarkTreeNode[]): void => {
        for (const node of nodes) {
          if (node.isFolder) expandedFolders.add(node.id);
          expandAll(node.children || []);
        }
      };
      expandAll(localNodes);
      expandAll(accountNodes);

      let selectedId = '';
      let dirty = false;
      let renderGeneration = 0;
      let onHashChange: () => void = () => {};
      let selectNode: (id: string, updateLocation: boolean) => Promise<void> = async () => {};
      const markDirty = (): void => { dirty = true; page.dataset['dirty'] = '1'; };
      const findNode = (nodes: PortableBookmarkTreeNode[], id: string): PortableBookmarkTreeNode|null => {
        for (const node of nodes) {
          if (node.id === id) return node;
          const nested = findNode(node.children || [], id);
          if (nested) return nested;
        }
        return null;
      };
      const findAnyNode = (id: string): PortableBookmarkTreeNode|null =>
          findNode(localNodes, id) || findNode(accountNodes, id);
      const createTreeButton = (text: string): HTMLButtonElement => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'portable-manager-button';
        button.textContent = text;
        button.style.cssText = 'border:0;background:transparent;color:inherit;font:inherit;cursor:pointer;';
        return button;
      };
      const renderTreeItems = (nodes: PortableBookmarkTreeNode[], depth: number): void => {
        for (const node of nodes) {
          const row = document.createElement('div');
          row.style.cssText = 'display:flex;align-items:center;gap:3px;min-width:0;min-height:29px;padding-left:' + (depth * 15) + 'px;';
          if (node.isFolder && node.children && node.children.length) {
            const expanded = expandedFolders.has(node.id);
            const expander = createTreeButton(expanded ? '▾' : '▸');
            expander.style.cssText += 'flex:0 0 19px;width:19px;height:25px;padding:0;color:var(--cr-secondary-text-color,#5f6368);';
            expander.title = expanded ? 'Свернуть папку' : 'Раскрыть папку';
            expander.addEventListener('click', () => {
              if (expandedFolders.has(node.id)) expandedFolders.delete(node.id);
              else expandedFolders.add(node.id);
              renderTree();
            });
            row.append(expander);
          } else {
            const spacer = document.createElement('span');
            spacer.style.cssText = 'flex:0 0 19px;width:19px;';
            row.append(spacer);
          }
          const selectButton = createTreeButton((node.isFolder ? '📁  ' : '🔖  ') + (node.title || 'Без названия'));
          selectButton.style.cssText += 'flex:1;min-width:0;overflow:hidden;text-align:left;text-overflow:ellipsis;white-space:nowrap;height:27px;padding:0 7px;border-radius:5px;';
          selectButton.title = node.url || node.title || '';
          if (node.id === selectedId) {
            selectButton.style.background = 'var(--cr-hover-background-color,rgba(26,115,232,.12))';
            selectButton.style.fontWeight = '600';
          }
          selectButton.addEventListener('click', () => { void selectNode(node.id, true); });
          row.append(selectButton);
          treeContainer.append(row);
          if (node.isFolder && node.children && node.children.length && expandedFolders.has(node.id)) {
            renderTreeItems(node.children, depth + 1);
          }
        }
      };
      const renderTree = (): void => {
        treeContainer.replaceChildren();
        if (localNodes.length) {
          const localHeading = document.createElement('div');
          localHeading.textContent = 'Локальные';
          localHeading.style.cssText = 'padding:7px 7px 5px;color:var(--cr-secondary-text-color,#5f6368);font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;';
          treeContainer.append(localHeading);
          renderTreeItems(localNodes, 0);
        }
        if (accountNodes.length) {
          const accountHeading = document.createElement('div');
          accountHeading.textContent = 'Аккаунт';
          accountHeading.style.cssText = 'padding:12px 7px 5px;color:var(--cr-secondary-text-color,#5f6368);font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;';
          treeContainer.append(accountHeading);
          renderTreeItems(accountNodes, 0);
        }
        if (!localNodes.length && !accountNodes.length) {
          const empty = document.createElement('div');
          empty.textContent = 'На панели закладок пока нет элементов';
          empty.style.cssText = 'padding:14px 8px;color:var(--cr-secondary-text-color,#5f6368);';
          treeContainer.append(empty);
        }
      };

      const refreshTree = async (): Promise<void> => {
        const latest = await sendWithPromise('getPortableBookmarkTree') as PortableBookmarkTreeData | null;
        localNodes.splice(0, localNodes.length, ...(latest?.local || []));
        accountNodes.splice(0, accountNodes.length, ...(latest?.account || []));
        allNodes.splice(0, allNodes.length);
        expandAll(localNodes);
        expandAll(accountNodes);
        collect(localNodes);
        collect(accountNodes);
        renderTree();
      };

      const closeManager = (): void => {
        if (dirty && !window.confirm('Есть несохранённые изменения. Закрыть редактор без сохранения?')) return;
        window.removeEventListener('hashchange', onHashChange);
        window.history.replaceState({}, '', location.pathname);
        page.remove();
      };
      closeButton.addEventListener('click', closeManager);
      const showEmptyEditor = (message: string): void => {
        editorContent.replaceChildren();
        footer.replaceChildren();
        const empty = document.createElement('div');
        empty.textContent = message;
        empty.style.cssText = 'padding:36px 12px;color:var(--cr-secondary-text-color,#5f6368);font-size:14px;';
        editorContent.append(empty);
      };

      const renderEditor = async (node: PortableBookmarkTreeNode): Promise<void> => {
        const thisRender = ++renderGeneration;
        editorContent.replaceChildren();
        footer.replaceChildren();
        const loading = document.createElement('div');
        loading.textContent = 'Загрузка оформления…';
        loading.style.cssText = 'padding:24px;color:var(--cr-secondary-text-color,#5f6368);';
        editorContent.append(loading);
        try {
          const data = await sendWithPromise('getPortableBookmarkAppearance', node.id) as PortableBookmarkAppearanceData;
          if (thisRender !== renderGeneration) return;
          if (!data || !data.id) throw new Error('Элемент закладок не найден');
          dirty = false;
          page.dataset['dirty'] = '0';
          editorContent.replaceChildren();
          const itemHeader = document.createElement('div');
          itemHeader.style.cssText = 'display:flex;flex-direction:column;gap:4px;min-width:0;margin:0 0 14px;padding:10px 12px;border:1px solid var(--cr-separator-color,#dadce0);border-radius:8px;background:color-mix(in srgb,var(--cr-card-background-color,#fff) 96%,var(--cr-primary-text-color,#202124) 4%);';
          const itemTitle = document.createElement('div');
          itemTitle.textContent = data.title || 'Без названия';
          itemTitle.style.cssText = 'min-width:0;font-size:15px;line-height:1.35;font-weight:600;overflow-wrap:anywhere;color:var(--cr-primary-text-color,#202124);';
          itemHeader.append(itemTitle);
          if (!node.isFolder && data.url) {
            const itemDescription = document.createElement('div');
            let displayUrl = data.url;
            try { displayUrl = decodeURI(data.url); } catch { /* Keep the canonical URL if decoding fails. */ }
            itemDescription.textContent = displayUrl;
            itemDescription.title = 'Нажмите, чтобы показать полный адрес';
            itemDescription.setAttribute('role', 'button');
            itemDescription.setAttribute('aria-label', 'Показать полный адрес закладки');
            itemDescription.setAttribute('aria-expanded', 'false');
            itemDescription.tabIndex = 0;
            itemDescription.style.cssText = 'display:block;width:100%;min-width:0;max-width:100%;box-sizing:border-box;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:12px;line-height:1.45;color:var(--cr-secondary-text-color,#5f6368);cursor:pointer;';
            let urlExpanded = false;
            const setUrlExpanded = (expanded: boolean): void => {
              urlExpanded = expanded;
              itemDescription.style.whiteSpace = expanded ? 'normal' : 'nowrap';
              itemDescription.style.textOverflow = expanded ? 'clip' : 'ellipsis';
              itemDescription.style.overflow = expanded ? 'visible' : 'hidden';
              itemDescription.style.overflowWrap = expanded ? 'anywhere' : 'normal';
              itemDescription.setAttribute('aria-expanded', String(expanded));
              itemDescription.setAttribute('aria-label', expanded
                  ? 'Свернуть полный адрес закладки'
                  : 'Показать полный адрес закладки');
              itemDescription.title = expanded
                  ? 'Нажмите, чтобы свернуть адрес'
                  : 'Нажмите, чтобы показать полный адрес';
            };
            const toggleUrl = (): void => setUrlExpanded(!urlExpanded);
            itemDescription.addEventListener('click', toggleUrl);
            itemDescription.addEventListener('keydown', (event: KeyboardEvent) => {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                toggleUrl();
              }
            });
            itemHeader.append(itemDescription);
          }
          editorContent.append(itemHeader);

          const previewSection = document.createElement('section');
          previewSection.style.cssText = 'display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:0 0 14px;padding:10px 12px;border:1px solid var(--cr-separator-color,#dadce0);border-radius:7px;';
          const previewCaption = document.createElement('span');
          previewCaption.textContent = 'Предпросмотр · наведите курсор';
          previewCaption.style.cssText = 'color:var(--cr-secondary-text-color,#5f6368);font-size:11px;';
          const previewItem = document.createElement('div');
          previewItem.style.cssText = 'display:inline-flex;box-sizing:border-box;align-items:center;gap:6px;min-height:28px;padding:2px 6px;border:1px solid transparent;border-radius:5px;background-origin:border-box;background-clip:border-box;cursor:default;transition:background-color 120ms ease;';
          let previewHovered = false;
          const previewIcon = document.createElement('span');
          previewIcon.style.cssText = 'width:20px;height:20px;display:inline-flex;align-items:center;justify-content:center;flex:none;';
          const previewText = document.createElement('span');
          previewText.textContent = data.title || 'Без названия';
          previewItem.append(previewIcon, previewText);
          previewSection.append(previewCaption, previewItem);
          editorContent.append(previewSection);

          const options = document.createElement('section');
          options.style.cssText = 'display:flex;flex-wrap:wrap;gap:5px 16px;margin:0 0 14px;padding:0 2px;';
          const makeCheck = (labelText: string, checked: boolean): HTMLInputElement => {
            const wrapper = document.createElement('label');
            wrapper.className = 'portable-manager-checkbox';
            wrapper.style.cssText = 'display:inline-flex;align-items:center;gap:6px;min-height:25px;padding:0 4px;cursor:pointer;';
            const input = document.createElement('input');
            input.type = 'checkbox';
            input.checked = checked;
            input.addEventListener('change', () => { markDirty(); updatePreview(); });
            wrapper.append(input, document.createTextNode(labelText));
            options.append(wrapper);
            return input;
          };
          const showIcon = makeCheck('Иконка', data.showIcon);
          const showText = makeCheck('Текст', data.showText);
          const bold = makeCheck('Жирный', data.bold);
          const italic = makeCheck('Курсив', data.italic);
          const shadow = makeCheck('Тень', data.shadow);
          editorContent.append(options);

          const fields = document.createElement('div');
          fields.style.cssText = 'display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:9px 16px;align-items:start;';
          editorContent.append(fields);
          const makeField = (labelText: string, control: HTMLElement): HTMLLabelElement => {
            const wrapper = document.createElement('label');
            wrapper.className = 'portable-manager-field';
            wrapper.style.cssText = 'display:flex;flex-direction:column;gap:4px;min-width:0;padding:3px;border-radius:6px;';
            const caption = document.createElement('span');
            caption.textContent = labelText;
            caption.style.cssText = 'font-size:11px;color:var(--cr-secondary-text-color,#5f6368);';
            wrapper.append(caption, control);
            fields.append(wrapper);
            return wrapper;
          };
          const makeColor = (labelText: string, initialValue: string): {element: HTMLElement, value: () => string} => {
            const group = document.createElement('div');
            group.style.cssText = 'display:flex;align-items:center;gap:6px;min-width:0;';
            const picker = document.createElement('input');
            picker.type = 'color';
            picker.value = initialValue && /^#?[0-9a-fA-F]{6}$/.test(initialValue)
                ? (initialValue.startsWith('#') ? initialValue : '#' + initialValue)
                : '#000000';
            picker.style.cssText = 'box-sizing:border-box;width:34px;height:30px;padding:2px;border:1px solid var(--cr-separator-color,#c7c7c7);border-radius:5px;background:transparent;flex:none;';
            const valueInput = document.createElement('input');
            valueInput.type = 'text';
            valueInput.value = initialValue || '';
            valueInput.placeholder = 'По умолчанию';
            valueInput.style.cssText = fieldStyle;
            const reset = createTreeButton('×');
            reset.title = 'Сбросить цвет';
            reset.style.cssText += 'width:28px;flex:none;font-size:17px;';
            picker.addEventListener('input', () => {
              valueInput.value = picker.value.toUpperCase();
              markDirty();
              updatePreview();
            });
            valueInput.addEventListener('input', () => {
              const value = valueInput.value.trim();
              if (/^#?[0-9a-fA-F]{6}$/.test(value)) picker.value = value.startsWith('#') ? value : '#' + value;
              markDirty();
              updatePreview();
            });
            reset.addEventListener('click', () => {
              valueInput.value = '';
              markDirty();
              updatePreview();
            });
            group.append(picker, valueInput, reset);
            return {element: makeField(labelText, group), value: () => valueInput.value.trim()};
          };
          const getDropdownTheme = (): {scheme: string, background: string, foreground: string} => {
            const rootStyle = window.getComputedStyle(document.documentElement);
            const pageStyle = window.getComputedStyle(page);
            const background = rootStyle.getPropertyValue('--cr-menu-background-color').trim() ||
                rootStyle.getPropertyValue('--cr-card-background-color').trim() ||
                pageStyle.backgroundColor || '#ffffff';
            const foreground = rootStyle.getPropertyValue('--cr-primary-text-color').trim() ||
                pageStyle.color || '#202124';
            const rgb = background.match(/rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/i);
            const inferredScheme = rgb
                ? (0.2126 * Number(rgb[1]) + 0.7152 * Number(rgb[2]) + 0.0722 * Number(rgb[3]) < 128 ? 'dark' : 'light')
                : (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
            const declaredScheme = rootStyle.colorScheme.trim().toLowerCase();
            const scheme = declaredScheme === 'dark' || declaredScheme === 'light'
                ? declaredScheme
                : inferredScheme;
            return {scheme, background, foreground};
          };
          const makeNumber = (labelText: string, initialValue: string, minimum: number, maximum: number): {element: HTMLElement, value: () => string} => {
            const select = document.createElement('select');
            select.style.cssText = fieldStyle;
            const dropdownTheme = getDropdownTheme();
            select.style.colorScheme = dropdownTheme.scheme;
            select.style.backgroundColor = dropdownTheme.background;
            select.style.color = dropdownTheme.foreground;
            const applyOptionTheme = (option: HTMLOptionElement): void => {
              option.style.backgroundColor = dropdownTheme.background;
              option.style.color = dropdownTheme.foreground;
            };
            const defaultOption = document.createElement('option');
            defaultOption.value = '';
            defaultOption.textContent = 'По умолчанию';
            applyOptionTheme(defaultOption);
            select.append(defaultOption);
            for (let value = minimum; value <= maximum; value++) {
              const option = document.createElement('option');
              option.value = String(value);
              option.textContent = String(value);
              applyOptionTheme(option);
              select.append(option);
            }
            select.value = initialValue || '';
            select.addEventListener('change', () => { markDirty(); updatePreview(); });
            return {element: makeField(labelText, select), value: () => select.value};
          };

          const textColor = makeColor('Цвет текста', data.textColor);
          const backgroundColor = makeColor('Цвет фона', data.backgroundColor);
          const fontSize = makeNumber('Размер шрифта', data.fontSize, 8, 24);
          const cornerRadius = makeNumber('Скругление', data.cornerRadius, 0, 12);
          const borderColor = makeColor('Цвет рамки', data.borderColor);
          const borderWidth = makeNumber('Толщина рамки', data.borderWidth, 0, 4);
          const padding = makeNumber('Внутренний отступ', data.padding, 0, 12);

          const iconField = document.createElement('div');
          iconField.style.cssText = 'display:flex;flex-direction:column;gap:7px;margin-top:12px;';
          const iconCaption = document.createElement('span');
          iconCaption.textContent = 'Своя PNG-иконка (до 20×20 px, максимум 2 МБ)';
          iconCaption.style.cssText = 'font-size:11px;color:var(--cr-secondary-text-color,#5f6368);';
          const iconControls = document.createElement('div');
          iconControls.style.cssText = 'display:flex;align-items:center;gap:8px;flex-wrap:wrap;';
          const iconPreview = document.createElement('img');
          iconPreview.alt = 'Предпросмотр PNG';
          iconPreview.style.cssText = 'width:20px;height:20px;object-fit:contain;';
          let iconData = data.iconData || '';
          let removeIcon = false;
          const fileInput = document.createElement('input');
          fileInput.type = 'file';
          fileInput.accept = 'image/png,.png';
          fileInput.style.display = 'none';
          const chooseIcon = createTreeButton('Выбрать PNG…');
          chooseIcon.style.cssText += buttonStyle;
          chooseIcon.addEventListener('click', () => fileInput.click());
          const removeIconButton = createTreeButton('Убрать');
          removeIconButton.style.cssText += buttonStyle;
          removeIconButton.addEventListener('click', () => {
            iconData = '';
            removeIcon = true;
            iconPreview.removeAttribute('src');
            iconPreview.style.display = 'none';
            markDirty();
            updatePreview();
          });
          if (iconData) {
            iconPreview.src = 'data:image/png;base64,' + iconData;
          } else {
            iconPreview.style.display = 'none';
          }
          fileInput.addEventListener('change', async () => {
            const file = fileInput.files && fileInput.files[0];
            if (!file) return;
            try {
              if (file.size < 24 || file.size > 2 * 1024 * 1024 || !file.name.toLowerCase().endsWith('.png')) {
                throw new Error('Нужен PNG-файл размером до 2 МБ');
              }
              const bytes = new Uint8Array(await file.arrayBuffer());
              const signature = [137, 80, 78, 71, 13, 10, 26, 10];
              if (signature.some((value, index) => bytes[index] !== value) ||
                  String.fromCharCode(...bytes.slice(12, 16)) !== 'IHDR') {
                throw new Error('Файл не является корректным PNG');
              }
              const read32 = (offset: number): number =>
                  bytes[offset]! * 0x1000000 + (bytes[offset + 1]! << 16) +
                  (bytes[offset + 2]! << 8) + bytes[offset + 3]!;
              const width = read32(16);
              const height = read32(20);
              if (!width || !height || width > 20 || height > 20) {
                throw new Error('Размер изображения должен быть не больше 20×20');
              }
              const dataUrl = await new Promise<string>((resolve, reject) => {
                const reader = new FileReader();
                reader.onload = () => resolve(String(reader.result || ''));
                reader.onerror = () => reject(new Error('Не удалось прочитать файл'));
                reader.readAsDataURL(file);
              });
              iconData = dataUrl.substring(dataUrl.indexOf(',') + 1);
              removeIcon = false;
              iconPreview.src = dataUrl;
              iconPreview.style.display = 'block';
              markDirty();
              updatePreview();
              status.textContent = '';
            } catch (error) {
              status.textContent = error instanceof Error ? error.message : String(error);
            }
          });
          iconControls.append(iconPreview, chooseIcon, removeIconButton, fileInput);
          iconField.append(iconCaption, iconControls);
          editorContent.append(iconField);

          const status = document.createElement('div');
          status.setAttribute('role', 'status');
          status.style.cssText = 'min-height:18px;margin-top:10px;color:var(--cr-google-red-600,#d93025);';
          editorContent.append(status);

          const updatePreview = (): void => {
            previewText.textContent = data.title || 'Без названия';
            previewText.style.display = showText.checked ? 'inline' : 'none';
            previewIcon.style.display = showIcon.checked ? 'inline-flex' : 'none';
            previewItem.style.color = textColor.value() || 'inherit';
            const selectedBackgroundColor = backgroundColor.value();
            previewItem.style.background = selectedBackgroundColor || 'transparent';
            if (previewHovered) {
              previewItem.style.background = selectedBackgroundColor
                  ? 'color-mix(in srgb,' + selectedBackgroundColor + ' 92%,black 8%)'
                  : 'color-mix(in srgb,var(--cr-primary-text-color,#202124) 8%,transparent)';
            }
            previewItem.style.borderRadius = (cornerRadius.value() || '3') + 'px';
            previewItem.style.padding = (padding.value() || '2') + 'px ' + (padding.value() || '6') + 'px';
            previewItem.style.border = Number(borderWidth.value() || '0') > 0 && borderColor.value()
                ? borderWidth.value() + 'px solid ' + borderColor.value()
                : '1px solid transparent';
            previewText.style.fontSize = (fontSize.value() || '13') + 'px';
            previewText.style.fontWeight = bold.checked ? '600' : '400';
            previewText.style.fontStyle = italic.checked ? 'italic' : 'normal';
            previewText.style.textShadow = shadow.checked ? '-2px 0 1px #000' : 'none';
            previewIcon.replaceChildren();
            if (iconData) {
              const image = document.createElement('img');
              image.src = 'data:image/png;base64,' + iconData;
              image.style.cssText = 'width:20px;height:20px;object-fit:contain;';
              previewIcon.append(image);
            } else if (node.isFolder) {
              previewIcon.textContent = '📁';
            } else if (data.url.startsWith('javascript:')) {
              previewIcon.textContent = 'JS';
              previewIcon.style.color = '#64b5f6';
              previewIcon.style.fontWeight = '700';
            } else if (data.url.startsWith('data:')) {
              previewIcon.textContent = 'DB';
              previewIcon.style.color = '#ffb74d';
              previewIcon.style.fontWeight = '700';
            } else if (data.url) {
              const image = document.createElement('img');
              image.src = 'chrome://favicon2/?size=32&scaleFactor=1x&pageUrl=' + encodeURIComponent(data.url);
              image.style.cssText = 'width:20px;height:20px;object-fit:contain;';
              previewIcon.append(image);
            } else {
              previewIcon.textContent = '🔖';
            }
          };
          previewItem.addEventListener('mouseenter', () => {
            previewHovered = true;
            updatePreview();
          });
          previewItem.addEventListener('mouseleave', () => {
            previewHovered = false;
            updatePreview();
          });
          updatePreview();

          const footerStatus = document.createElement('div');
          footerStatus.textContent = 'Выбран элемент: ' + (data.title || 'Без названия');
          footerStatus.style.cssText = 'min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--cr-secondary-text-color,#5f6368);font-size:11px;';
          const actions = document.createElement('div');
          actions.style.cssText = 'display:flex;align-items:center;gap:8px;flex:none;';
          const resetButton = createTreeButton('Отменить изменения');
          resetButton.style.cssText += buttonStyle;
          resetButton.addEventListener('click', () => { void renderEditor(node); });
          const saveButton = createTreeButton('Сохранить');
          saveButton.classList.add('portable-manager-primary');
          saveButton.style.cssText += primaryButtonStyle;
          saveButton.addEventListener('click', async () => {
            if (!showIcon.checked && !showText.checked) {
              status.textContent = 'Оставьте включённым отображение иконки или текста';
              return;
            }
            saveButton.disabled = true;
            status.textContent = 'Сохранение…';
            try {
              const saved = await sendWithPromise('setPortableBookmarkAppearance', {
                id: data.id,
                showIcon: showIcon.checked,
                showText: showText.checked,
                bold: bold.checked,
                italic: italic.checked,
                shadow: shadow.checked,
                textColor: textColor.value(),
                backgroundColor: backgroundColor.value(),
                fontSize: fontSize.value(),
                cornerRadius: cornerRadius.value(),
                borderColor: borderColor.value(),
                borderWidth: borderWidth.value(),
                padding: padding.value(),
                iconData: iconData,
                removeIcon: removeIcon,
              }) as boolean;
              if (!saved) throw new Error('Не удалось сохранить оформление. Проверьте значения полей.');
              dirty = false;
              page.dataset['dirty'] = '0';
              removeIcon = false;
              status.style.color = 'var(--cr-success-color,#188038)';
              status.textContent = 'Оформление сохранено';
              footerStatus.textContent = 'Сохранено: ' + (data.title || 'Без названия');
            } catch (error) {
              status.textContent = error instanceof Error ? error.message : String(error);
            } finally {
              saveButton.disabled = false;
            }
          });
          actions.append(resetButton, saveButton);
          footer.append(footerStatus, actions);
        } catch (error) {
          if (thisRender !== renderGeneration) return;
          showEmptyEditor(error instanceof Error ? error.message : String(error));
        }
      };

      selectNode = async (id: string, updateLocation: boolean): Promise<void> => {
        let node = findAnyNode(id);
        if (!node) {
          await refreshTree();
          node = findAnyNode(id);
        }
        if (!node) return;
        if (dirty && !window.confirm('Есть несохранённые изменения. Переключиться без сохранения?')) return;
        selectedId = id;
        page.dataset['selectedId'] = id;
        dirty = false;
        page.dataset['dirty'] = '0';
        if (updateLocation) {
          window.history.replaceState({}, '', location.pathname + location.search + '#' + encodeURIComponent(id));
        }
        renderTree();
        await renderEditor(node);
      };
      onHashChange = (): void => {
        // Bookmark Manager's own router also changes the URL fragment/query.
        // Only consume hash changes while our custom manager route is active.
        if (new URLSearchParams(location.search).get('portable-appearance') !== 'manager') {
          return;
        }
        const id = decodeURIComponent(location.hash.replace(/^#/, ''));
        if (!id || id === selectedId) return;
        const previousId = selectedId;
        void selectNode(id, false).then(() => {
          if (selectedId !== id && previousId) {
            window.history.replaceState(
                {}, '', location.pathname + location.search + '#' + encodeURIComponent(previousId));
          }
        });
      };
      (page as HTMLElement & {portableBookmarkHashChange?: () => void}).portableBookmarkHashChange = onHashChange;
      window.addEventListener('hashchange', onHashChange);

      // The manager UI is currently hosted over chrome://bookmarks. When the
      // native Bookmark Manager changes away from our query route, remove the
      // overlay instead of interpreting its folder URL as a bookmark ID. Keep
      // this one watcher alive so Back can restore the appearance page.
      if (document.documentElement.dataset['portableAppearanceRouteWatcher'] !== '1') {
        document.documentElement.dataset['portableAppearanceRouteWatcher'] = '1';
        const handleManagerRouteChange = (): void => {
          const isAppearanceRoute =
              new URLSearchParams(location.search).get('portable-appearance') === 'manager';
          const currentPage = document.getElementById('portable-bookmark-appearance-manager');
          if (!isAppearanceRoute && currentPage) {
            if (currentPage.dataset['dirty'] === '1' &&
                !window.confirm('Есть несохранённые изменения. Покинуть оформление без сохранения?')) {
              const restoreId = currentPage.dataset['selectedId'] || selectedId;
              window.history.replaceState(
                  {}, '', location.pathname + '?portable-appearance=manager#' + encodeURIComponent(restoreId));
              return;
            }
            const currentHashChange = (currentPage as HTMLElement & {portableBookmarkHashChange?: () => void}).portableBookmarkHashChange;
            if (currentHashChange) {
              window.removeEventListener('hashchange', currentHashChange);
            }
            currentPage.remove();
            delete document.body.dataset['portableAppearanceManagerOpening'];
            return;
          }
          if (isAppearanceRoute && !currentPage &&
              document.body.dataset['portableAppearanceManagerOpening'] !== '1') {
            void this.initializePortableAppearanceEditor_();
          }
        };
        window.addEventListener('hashchange', handleManagerRouteChange);
        window.addEventListener('popstate', handleManagerRouteChange);
        CrRouter.getInstance().addEventListener(
            'cr-router-query-params-changed', handleManagerRouteChange);
      }

      // The request may have completed just as the browser navigated to the
      // native manager; do not attach the overlay to the wrong route.
      if (new URLSearchParams(location.search).get('portable-appearance') !== 'manager') {
        delete document.body.dataset['portableAppearanceManagerOpening'];
        page.remove();
        window.removeEventListener('hashchange', onHashChange);
        return;
      }
      delete document.body.dataset['portableAppearanceManagerOpening'];
      renderTree();
      const requestedId = decodeURIComponent(location.hash.replace(/^#/, ''));
      const requestedNode = findAnyNode(requestedId);
      const initialNode = requestedNode || allNodes[0];
      if (initialNode) {
        await selectNode(initialNode.id, !requestedNode);
      } else {
        showEmptyEditor('Добавьте закладку или папку на панель закладок, чтобы настроить её оформление.');
      }
    } catch (error) {
      delete document.body.dataset['portableAppearanceManagerOpening'];
      if (new URLSearchParams(location.search).get('portable-appearance') !== 'manager') {
        return;
      }
      const message = document.createElement('div');
      message.id = 'portable-bookmark-appearance-manager-error';
      message.style.cssText = 'position:fixed;inset:0;z-index:10000;padding:24px;background:var(--cr-card-background-color,#fff);color:var(--cr-primary-text-color,#202124);font:14px Arial,sans-serif;';
      message.textContent = error instanceof Error ? error.message : String(error);
      document.body.append(message);
    }
  }
'''
        # Insert type and method before the test-only accessor, remaining within the element class.
        interface = r'''interface PortableBookmarkTreeNode {
  id: string;
  title: string;
  url: string;
  isFolder: boolean;
  children: PortableBookmarkTreeNode[];
}

interface PortableBookmarkTreeData {
  local: PortableBookmarkTreeNode[];
  account: PortableBookmarkTreeNode[];
}

interface PortableBookmarkAppearanceData {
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


def apply(root: Path) -> None:
    """Apply the Bookmark Appearance Manager feature to a Chromium source tree."""
    patch_bookmark_editor(root)
    add_message_handler(root)
    patch_bookmarks_webui(root)


def main() -> int:
    try:
        if len(sys.argv) != 2:
            raise RuntimeError(
                "Usage: apply_portable_bookmark_manager_page.py <chromium-source-tree>"
            )
        root = Path(sys.argv[1]).resolve()
        if not (root / "chrome/VERSION").is_file():
            raise RuntimeError(f"Not a Chromium source tree: {root}")
        apply(root)
        print(
            "Applied Bookmark Appearance Manager tree, selection, color controls, "
            "numeric selectors and singleton-tab navigation."
        )
        return 0
    except Exception as exc:
        print(f"ERROR applying Bookmark Appearance Manager: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
