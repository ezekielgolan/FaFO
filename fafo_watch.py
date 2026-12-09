"""On macOS, ask for a local note when a file arrives in the FaFO tree."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time


DIALOG = '''ObjC.import('AppKit');

function run(argv) {
    const app = $.NSApplication.sharedApplication;
    app.setActivationPolicy($.NSApplicationActivationPolicyRegular);

    // Route standard editing shortcuts to the focused text view.
    const menu = $.NSMenu.alloc.init;
    const appItem = $.NSMenuItem.alloc.init;
    appItem.submenu = $.NSMenu.alloc.initWithTitle('FaFO');
    menu.addItem(appItem);
    const editItem = $.NSMenuItem.alloc.init;
    const edit = $.NSMenu.alloc.initWithTitle('Edit');
    for (const [title, selector, key] of [
        ['Cut', 'cut:', 'x'], ['Copy', 'copy:', 'c'],
        ['Paste', 'paste:', 'v'], ['Select All', 'selectAll:', 'a']
    ]) {
        edit.addItemWithTitleActionKeyEquivalent(title, $.NSSelectorFromString(selector), key);
    }
    editItem.submenu = edit;
    menu.addItem(editItem);
    app.mainMenu = menu;

    const alert = $.NSAlert.alloc.init;
    alert.messageText = 'FaFO: Why here?';
    alert.informativeText = argv[0];
    alert.addButtonWithTitle('Save');
    alert.addButtonWithTitle('Skip');

    const scroll = $.NSScrollView.alloc.initWithFrame($.NSMakeRect(0, 0, 440, 180));
    scroll.hasVerticalScroller = true;
    scroll.borderType = $.NSBezelBorder;
    const editor = $.NSTextView.alloc.initWithFrame(scroll.contentView.bounds);
    editor.richText = false;
    editor.font = $.NSFont.systemFontOfSize(14);
    editor.textContainerInset = $.NSMakeSize(8, 8);
    editor.verticallyResizable = true;
    editor.autoresizingMask = $.NSViewWidthSizable;
    editor.textContainer.widthTracksTextView = true;
    editor.setAccessibilityLabel('Why here?');
    scroll.documentView = editor;
    alert.accessoryView = scroll;
    alert.layout;
    // Return inserts a newline instead of activating Save.
    // Set shortcuts on actual buttons; JXA bridges JS null to NSNull, not nil.
    alert.buttons.objectAtIndex(0).keyEquivalent = '';
    alert.buttons.objectAtIndex(1).keyEquivalent = '\\u001b';
    alert.window.initialFirstResponder = editor;

    app.activateIgnoringOtherApps(true);
    return alert.runModal === $.NSAlertFirstButtonReturn ? ObjC.unwrap(editor.string) : '';
}'''


def snapshot(root):
    def on_error(exc):
        if not isinstance(exc, FileNotFoundError) or exc.filename == str(root):
            raise exc

    files, folders = {}, set()
    for parent, dirs, names in os.walk(root, onerror=on_error):
        directory = Path(parent)
        folders.add(directory.relative_to(root))
        dirs[:] = [name for name in dirs if not name.startswith('.')]
        for name in names:
            if name.startswith('.') or name.endswith(('.download', '.crdownload', '.part')):
                continue
            path = directory / name
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                files[path.relative_to(root)] = (info.st_size, info.st_mtime_ns)
    return files, folders


def watch(root, ask, save, wait):
    initial, previous_folders = snapshot(root)
    seen = set(initial)
    pending_folders = set()
    previous_batches = {}
    while True:
        wait()
        current, folders = snapshot(root)
        seen.intersection_update(current)
        pending_folders.intersection_update(folders)
        # Keep only the outermost new folder, even if nested folders arrive later.
        for folder in sorted(folders - previous_folders):
            if pending_folders.isdisjoint(folder.parents):
                pending_folders.add(folder)
        batches = {folder: {} for folder in pending_folders}
        for path in current.keys() - seen:
            group = next((p for p in path.parents if p in pending_folders), path)
            batches.setdefault(group, {})[path] = current[path]
        for group, members in sorted(batches.items()):
            if members != previous_batches.get(group):
                continue  # Wait until both membership and file signatures settle.
            paths = [p for p in sorted(members) if (root / p).is_file() and not (root / p).is_symlink()]
            if paths:
                count = len(paths)
                label = f"{group}/ ({count} file{'s' if count != 1 else ''})" if group in pending_folders else group
                reason = ask(label).strip()
                if reason:
                    for path in paths:
                        save(root, path, reason)
                seen.update(paths)
            pending_folders.discard(group)
        previous_batches, previous_folders = batches, folders


def ask_macos(path):
    result = subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', '-', str(path)],
                            input=DIALOG, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or 'Could not show the macOS dialog.')
    return result.stdout


def save_note(root, path, reason):
    fd = os.open(root / '.fafo-arrivals.jsonl',
                 os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'a', encoding='utf-8') as notes:
        notes.write(json.dumps({'file': str(path), 'reason': reason,
                                'time': datetime.now(timezone.utc).isoformat()}) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.home() / 'Desktop' / 'FaFO')
    args = parser.parse_args()
    if sys.platform != 'darwin':
        parser.error('Run this on your Mac, not in the web preview.')
    root = args.root.expanduser().resolve()
    if not root.is_dir():
        parser.error(f'Folder does not exist or cannot be accessed: {root}')
    try:
        print(f'Watching {root}', flush=True)
        watch(root, ask_macos, save_note, lambda: time.sleep(2))
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError) as exc:
        parser.exit(1, f'FaFO watcher stopped: {exc}\n')


if __name__ == '__main__':
    main()
