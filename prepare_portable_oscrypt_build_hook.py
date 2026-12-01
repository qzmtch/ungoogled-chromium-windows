#!/usr/bin/env python3
"""Install portable OSCrypt, device-ID and UI post-processors."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

HOOK_MARKER = "# PORTABLE_OSCRYPT_POST_PATCH_HOOK"
SUBSTITUTE_MARKER = "        # Substitute domains\n"

HOOK_BLOCK = '''        # PORTABLE_OSCRYPT_POST_PATCH_HOOK
        subprocess.run([sys.executable, str(_ROOT_DIR / 'apply_portable_oscrypt.py'), str(source_tree)], check=True)
        subprocess.run([sys.executable, str(_ROOT_DIR / 'apply_portable_device_id.py'), str(source_tree)], check=True)
        subprocess.run([sys.executable, str(_ROOT_DIR / 'normalize_portable_layout_constants.py'), str(source_tree)], check=True)
        subprocess.run([sys.executable, str(_ROOT_DIR / 'normalize_portable_ui_postprocessor.py'), str(_ROOT_DIR)], check=True)
        subprocess.run([sys.executable, str(_ROOT_DIR / 'apply_portable_ui_features.py'), str(source_tree)], check=True)
        subprocess.run([sys.executable, str(_ROOT_DIR / 'apply_portable_ui_followups.py'), str(source_tree)], check=True)
        subprocess.run([sys.executable, str(_ROOT_DIR / 'apply_portable_ui_runtime_fixes.py'), str(source_tree)], check=True)
        subprocess.run([sys.executable, str(_ROOT_DIR / 'apply_portable_bookmark_appearance.py'), str(source_tree)], check=True)
        subprocess.run([sys.executable, str(_ROOT_DIR / 'apply_portable_bookmark_editor_window.py'), str(source_tree)], check=True)
        subprocess.run([sys.executable, str(_ROOT_DIR / 'fix_portable_ui_compiler.py'), str(source_tree)], check=True)
'''

# These processors originally used \s* immediately before a multiline ^return
# anchor. In Python, \s includes newlines, so it consumes the indentation after
# the line break and prevents ^ from matching that same return statement. The
# TAB_HEIGHT rewrite then spills into the next switch case. Use horizontal
# whitespace for indentation and stop at the next case label.
REGEX_REPLACEMENTS = {
    "apply_portable_ui_features.py": (
        (
            r'r"(?ms)^(\s*case\s+TAB_HEIGHT:\s*\{?\s*.*?^\s*return\s+)([^;]+)(;)"',
            r'r"(?ms)^([ \t]*case[ \t]+TAB_HEIGHT:[ \t]*(?:\{[ \t]*)?\n(?:(?!^[ \t]*case[ \t]+).)*?^[ \t]*return[ \t]+)([^;]+)(;)"',
            "TAB_HEIGHT transform",
        ),
        (
            r'r"(?m)^(\s*case\s+TAB_STRIP_PADDING:\s*\n\s*return\s+)([^;]+)(;)"',
            r'r"(?m)^([ \t]*case[ \t]+TAB_STRIP_PADDING:[ \t]*\n[ \t]*return[ \t]+)([^;]+)(;)"',
            "TAB_STRIP_PADDING transform",
        ),
    ),
    "apply_portable_ui_runtime_fixes.py": (
        (
            r'r"(?ms)^\s*case\s+TAB_HEIGHT:\s*\{?(?:(?!^\s*case\s+).)*?^\s*return\s+([^;]+);"',
            r'r"(?ms)^[ \t]*case[ \t]+TAB_HEIGHT:[ \t]*(?:\{[ \t]*)?(?:(?!^[ \t]*case[ \t]+).)*?^[ \t]*return[ \t]+([^;]+);"',
            "TAB_HEIGHT validator",
        ),
        (
            r'r"(?ms)^\s*case\s+TAB_STRIP_PADDING:\s*\n\s*return\s+([^;]+);"',
            r'r"(?ms)^[ \t]*case[ \t]+TAB_STRIP_PADDING:[ \t]*\n[ \t]*return[ \t]+([^;]+);"',
            "TAB_STRIP_PADDING validator",
        ),
    ),
}

def normalize_ui_processor_regexes(root: Path) -> None:
    for filename, replacements in REGEX_REPLACEMENTS.items():
        path = root / filename
        if not path.is_file():
            raise RuntimeError(f"Required post-processor is missing: {filename}")

        source = path.read_text(encoding="utf-8")
        original = source

        for old, new, label in replacements:
            if new in source:
                continue
            count = source.count(old)
            if count != 1:
                raise RuntimeError(
                    f"Could not safely normalize {filename} ({label}): "
                    f"expected one old regex or an existing fixed regex, found {count}."
                )
            source = source.replace(old, new, 1)

        if source != original:
            path.write_text(source, encoding="utf-8", newline="\n")
            print(f"Normalized {filename}: {', '.join(item[2] for item in replacements)}.")
        else:
            print(f"{filename} regexes already normalized.")

def validate_secret() -> None:
    value = os.environ.get("PORTABLE_OSCRYPT_KEY", "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise RuntimeError(
            "PORTABLE_OSCRYPT_KEY must be configured as a 64-character hexadecimal GitHub Actions secret."
        )

def main() -> int:
    try:
        validate_secret()
        root = Path(__file__).resolve().parent
        build_py = root / "build.py"
        required = [
            root / "apply_portable_oscrypt.py",
            root / "apply_portable_device_id.py",
            root / "normalize_portable_layout_constants.py",
            root / "normalize_portable_ui_postprocessor.py",
            root / "apply_portable_ui_features.py",
            root / "apply_portable_ui_followups.py",
            root / "apply_portable_ui_runtime_fixes.py",
            root / "apply_portable_bookmark_appearance.py",
            root / "apply_portable_bookmark_editor_window.py",
            root / "fix_portable_ui_compiler.py",
        ]
        for path in required:
            if not path.is_file():
                raise RuntimeError(f"Required post-processor is missing: {path.name}")

        # Fix the Python source-transform validators before build.py executes them.
        normalize_ui_processor_regexes(root)

        if not build_py.is_file():
            raise RuntimeError(f"build.py not found in working copy: {build_py}")
        source = build_py.read_text(encoding="utf-8")
        if HOOK_MARKER in source:
            start = source.index(HOOK_MARKER)
            line_start = source.rfind("\n", 0, start) + 1
            next_marker = source.find(SUBSTITUTE_MARKER, start)
            if next_marker < 0:
                raise RuntimeError(
                    "Existing portable post-patch hook has no following Substitute domains marker."
                )
            source = source[:line_start] + HOOK_BLOCK + source[next_marker:]
            build_py.write_text(source, encoding="utf-8", newline="\n")
            print(
                "Updated post-patch hook: OSCrypt, device ID, source-anchor normalizers, "
                "portable UI, layout/runtime fixes, bookmark appearance and modal editor, "
                "and final compiler preflight."
            )
            return 0
        if source.count(SUBSTITUTE_MARKER) != 1:
            raise RuntimeError(
                "Could not find exactly one build.py marker '        # Substitute domains'. "
                "The build.py layout may have changed."
            )
        source = source.replace(SUBSTITUTE_MARKER, HOOK_BLOCK + SUBSTITUTE_MARKER, 1)
        build_py.write_text(source, encoding="utf-8", newline="\n")
        print(
            "Installed post-patch hook: OSCrypt, device ID, source-anchor normalizers, "
            "portable UI, layout/runtime fixes, bookmark appearance and modal editor, "
            "and final compiler preflight."
        )
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
