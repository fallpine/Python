#!/usr/bin/env python3
"""Cleanup script for regenerable iOS, Android, and Flutter development caches on macOS."""

from __future__ import annotations

import argparse
import fnmatch
import shutil
from dataclasses import dataclass
from pathlib import Path


HOME = Path.home()


@dataclass(frozen=True)
class CleanupItem:
    category: str
    label: str
    path: Path
    description: str
    pattern: str | None = None


@dataclass
class CleanupResult:
    label: str
    path: Path
    size: int
    status: str
    message: str = ""


REGENERABLE_ITEMS = [
    CleanupItem(
        "iOS development",
        "Xcode DerivedData",
        HOME / "Library/Developer/Xcode/DerivedData",
        "Xcode build intermediates and indexes. Xcode will regenerate these files.",
    ),
    CleanupItem(
        "iOS development",
        "Xcode build products",
        HOME / "Library/Developer/Xcode/Products",
        "Local Xcode build products. Safe to regenerate from source.",
    ),
    CleanupItem(
        "iOS development",
        "iOS DeviceSupport",
        HOME / "Library/Developer/Xcode/iOS DeviceSupport",
        "Device support symbols copied from connected devices. Xcode can fetch them again when needed.",
    ),
    CleanupItem(
        "Android development",
        "Gradle caches",
        HOME / ".gradle/caches",
        "Gradle dependency and transform caches. Builds may be slower after cleanup.",
    ),
    CleanupItem(
        "Android development",
        "Gradle daemon state",
        HOME / ".gradle/daemon",
        "Gradle daemon logs and state files.",
    ),
    CleanupItem(
        "Android development",
        "Android build cache",
        HOME / ".android/build-cache",
        "Legacy Android build cache.",
    ),
    CleanupItem(
        "Android development",
        "Android Studio caches",
        HOME / "Library/Caches",
        "Android Studio IDE caches under ~/Library/Caches.",
        pattern="Google/AndroidStudio*",
    ),
    CleanupItem(
        "Android development",
        "JetBrains Android Studio caches",
        HOME / "Library/Caches",
        "JetBrains Android Studio IDE caches under ~/Library/Caches.",
        pattern="AndroidStudio*",
    ),
    CleanupItem(
        "Flutter development",
        "Dart pub hosted package cache",
        HOME / ".pub-cache/hosted",
        "Downloaded Dart and Flutter hosted packages. Flutter pub get will download packages again.",
    ),
    CleanupItem(
        "Flutter development",
        "Dart pub Git package cache",
        HOME / ".pub-cache/git",
        "Downloaded Dart and Flutter Git packages. Flutter pub get will clone them again.",
    ),
    CleanupItem(
        "Flutter development",
        "Flutter tool cache",
        HOME / "Library/Caches/flutter",
        "Flutter tool cache stored in user caches.",
    ),
    CleanupItem(
        "iOS development",
        "CocoaPods cache",
        HOME / "Library/Caches/CocoaPods",
        "Downloaded CocoaPods specs and pod archives.",
    ),
    CleanupItem(
        "iOS development",
        "CocoaPods repos",
        HOME / ".cocoapods/repos",
        "Local CocoaPods specs repositories. Pod install may need to update again.",
    ),
    CleanupItem(
        "iOS development",
        "Swift Package Manager cache",
        HOME / "Library/Caches/org.swift.swiftpm",
        "Swift Package Manager cache.",
    ),
    CleanupItem(
        "iOS development",
        "CoreSimulator caches only",
        HOME / "Library/Developer/CoreSimulator/Caches",
        "CoreSimulator cache files only. This does not delete simulator devices or app data.",
    ),
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Clean regenerable caches created by iOS, Android, and Flutter development on macOS."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only show cleanup candidates and estimated sizes; delete nothing.",
    )
    return parser.parse_args()


def human_size(size: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.2f} {unit}"
        value /= 1024
    return f"{size} B"


def path_size(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_symlink() or path.is_file():
        try:
            return path.lstat().st_size
        except OSError:
            return 0

    total = 0
    for child in path.rglob("*"):
        try:
            if child.is_symlink() or child.is_file():
                total += child.lstat().st_size
        except OSError:
            continue
    return total


def expand_item(item: CleanupItem) -> list[CleanupItem]:
    if item.pattern is None:
        return [item]
    if not item.path.exists():
        return []

    matches = []
    for child in item.path.iterdir():
        relative = child.relative_to(item.path).as_posix()
        if fnmatch.fnmatch(relative, item.pattern):
            matches.append(
                CleanupItem(
                    category=item.category,
                    label=f"{item.label}: {child.name}",
                    path=child,
                    description=item.description,
                )
            )
    return sorted(matches, key=lambda entry: entry.path.as_posix())


def existing_items() -> list[CleanupItem]:
    items: list[CleanupItem] = []
    for item in REGENERABLE_ITEMS:
        items.extend(candidate for candidate in expand_item(item) if candidate.path.exists())
    return items


def delete_path(path: Path) -> tuple[bool, str]:
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
        else:
            return False, "path is not a regular file or directory"
    except OSError as exc:
        return False, str(exc)
    return True, ""


def print_item(item: CleanupItem, size: int) -> None:
    print(f"\n[{item.category}] {item.label}")
    print(f"Path: {item.path}")
    print(f"Estimated size: {human_size(size)}")
    print(f"Note: {item.description}")


def run_cleanup(args: argparse.Namespace) -> int:
    items = existing_items()
    if not items:
        print("No cleanup candidates found.")
        return 0

    results: list[CleanupResult] = []
    total_seen = 0

    print("Developer cleanup candidates:")
    print("Only built-in regenerable data paths are considered. Project directories are not scanned.")
    if args.dry_run:
        print("Dry run mode: no files will be deleted.")
    else:
        print("Deleting all listed candidates without per-item prompts.")

    for item in items:
        size = path_size(item.path)
        total_seen += size
        print_item(item, size)

        if args.dry_run:
            results.append(CleanupResult(item.label, item.path, size, "dry-run"))
            continue

        ok, message = delete_path(item.path)
        if ok:
            results.append(CleanupResult(item.label, item.path, size, "deleted"))
            print("Deleted.")
        else:
            results.append(CleanupResult(item.label, item.path, size, "failed", message))
            print(f"Failed: {message}")

    print_summary(results, total_seen, args.dry_run)
    return 1 if any(result.status == "failed" for result in results) else 0


def print_summary(results: list[CleanupResult], total_seen: int, dry_run: bool) -> None:
    deleted_size = sum(result.size for result in results if result.status == "deleted")
    failed = [result for result in results if result.status == "failed"]

    print("\nSummary")
    print(f"Candidates: {len(results)}")
    print(f"Estimated candidate size: {human_size(total_seen)}")
    if dry_run:
        print("Deleted: 0 items (dry run)")
    else:
        deleted_count = sum(1 for result in results if result.status == "deleted")
        print(f"Deleted: {deleted_count} items, estimated {human_size(deleted_size)} released")
    print(f"Failed: {len(failed)}")

    if failed:
        print("\nFailures:")
        for result in failed:
            print(f"- {result.label}: {result.path} ({result.message})")


def main() -> int:
    args = parse_args()
    return run_cleanup(args)


if __name__ == "__main__":
    raise SystemExit(main())
