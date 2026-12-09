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


DIALOG = '''on run argv
    with timeout of 150 seconds
        try
            set response to display dialog ("Why here?" & return & return & (item 1 of argv)) with title "FaFO" default answer "" buttons {"Skip", "Save"} default button "Save" cancel button "Skip" giving up after 120
            if gave up of response then return ""
            return text returned of response
        on error messageText number errorNumber
            if errorNumber is -128 then return ""
            error messageText number errorNumber
        end try
    end timeout
end run'''


def snapshot(root):
    def on_error(exc):
        if not isinstance(exc, FileNotFoundError) or exc.filename == str(root):
            raise exc

    files = {}
    for parent, dirs, names in os.walk(root, onerror=on_error):
        directory = Path(parent)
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
    return files


def watch(root, ask, save, wait):
    previous = snapshot(root)
    seen = set(previous)
    while True:
        wait()
        current = snapshot(root)
        seen.intersection_update(current)
        for path, signature in sorted(current.items()):
            if path not in seen and previous.get(path) == signature:
                if (root / path).is_file() and not (root / path).is_symlink():
                    reason = ask(path).strip()
                    if reason:
                        save(root, path, reason)
                seen.add(path)
        previous = current


def ask_macos(path):
    result = subprocess.run(['/usr/bin/osascript', '-', str(path)], input=DIALOG,
                            text=True, capture_output=True)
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
