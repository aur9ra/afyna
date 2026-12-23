# SPDX-License-Identifier: MPL-2.0

"""Progress notifications during file discovery."""

import errno
import os
from pathlib import Path

import pytest

from afyna import FileDiscoveryProgress, discover_files
from afyna import discovery


def test_progress_interleaves_with_traversal_and_counts_file_aliases(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    (source / "child").mkdir(parents=True)
    (source / "a-file").touch()
    (source / "z-alias").symlink_to("a-file")
    (source / "dangling").symlink_to("missing")
    (source / "cycle").symlink_to(".", target_is_directory=True)
    os.mkfifo(source / "fifo")
    link = tmp_path / "link"
    link.symlink_to("source/child", target_is_directory=True)
    root = link / ".."
    expected_files = [root / "a-file", root / "z-alias"]
    progress: list[FileDiscoveryProgress] = []
    observed_file_count = 0
    original_stat = discovery.os.stat
    original_scandir = discovery.os.scandir

    def check_progress():
        assert progress and progress[-1].discovered_occurrences == observed_file_count

    def check_then_stat(path):
        nonlocal observed_file_count
        check_progress()
        result = original_stat(path)
        if path in expected_files:
            observed_file_count += 1
        return result

    class OrderedRootEntries:
        def __enter__(self):
            # feed the stack in lexical order so final sorting must reorder it
            with original_scandir(root) as entries:
                return sorted(entries, key=lambda entry: entry.name)

        def __exit__(self, *exception):
            return False

    def check_then_scandir(path):
        check_progress()
        if path == root:
            return OrderedRootEntries()
        return original_scandir(path)

    def report(update: FileDiscoveryProgress, /) -> None:
        progress.append(update)

    with monkeypatch.context() as patch:
        patch.setattr(discovery.os, "stat", check_then_stat)
        patch.setattr(discovery.os, "scandir", check_then_scandir)
        inventory = discover_files(root, on_progress=report)

    # compare the delivered records after all later notifications and return
    assert progress == [
        FileDiscoveryProgress(0),
        FileDiscoveryProgress(1),
        FileDiscoveryProgress(2),
    ]
    assert inventory.files == expected_files
    assert len(inventory.errors) == 1
    assert inventory.errors[0].path == root / "dangling"
    assert inventory.errors[0].error.errno == errno.ENOENT


@pytest.mark.parametrize(
    ("kind", "expected_errno"),
    [("empty", None), ("missing", errno.ENOENT), ("file", errno.ENOTDIR)],
)
def test_roots_without_retained_files_report_only_zero(tmp_path, kind, expected_errno):
    root = tmp_path / "root"
    if kind == "empty":
        root.mkdir()
    elif kind == "file":
        root.touch()
    progress = []

    inventory = discover_files(root, on_progress=progress.append)

    assert progress == [FileDiscoveryProgress(0)]
    assert inventory.files == []
    assert [(item.path, item.error.errno) for item in inventory.errors] == (
        [] if expected_errno is None else [(root, expected_errno)]
    )


def test_relative_root_rejected_without_notification_or_access(monkeypatch):
    progress = []

    def unexpected_access(*args, **kwargs):
        raise AssertionError("relative root touched the filesystem")

    with monkeypatch.context() as patch:
        patch.setattr(discovery.os, "stat", unexpected_access)
        patch.setattr(discovery.os, "scandir", unexpected_access)
        patch.setattr(discovery.os, "getcwd", unexpected_access)
        with pytest.raises(ValueError):
            discover_files(Path("relative"), on_progress=progress.append)

    assert progress == []


@pytest.mark.parametrize(
    ("stop_at", "exception_type"),
    [(0, KeyboardInterrupt), (1, OSError)],
    ids=["initial-interruption", "occurrence-oserror"],
)
def test_callback_failure_propagates_and_stops_traversal(
    tmp_path, monkeypatch, stop_at, exception_type
):
    children = [tmp_path / "first", tmp_path / "second"]
    for path in children:
        path.touch()
    stat_calls = []
    scandir_calls = []
    progress = []
    failure = exception_type("injected callback failure")
    original_stat = discovery.os.stat
    original_scandir = discovery.os.scandir

    def record_stat(path):
        stat_calls.append(path)
        return original_stat(path)

    def record_scandir(path):
        scandir_calls.append(path)
        return original_scandir(path)

    def report(update: FileDiscoveryProgress) -> None:
        progress.append(update)
        if update.discovered_occurrences == stop_at:
            raise failure

    with monkeypatch.context() as patch:
        patch.setattr(discovery.os, "stat", record_stat)
        patch.setattr(discovery.os, "scandir", record_scandir)
        with pytest.raises(exception_type) as caught:
            discover_files(tmp_path, on_progress=report)

    assert caught.value is failure
    assert progress == [FileDiscoveryProgress(count) for count in range(stop_at + 1)]
    if stop_at == 0:
        assert stat_calls == []
        assert scandir_calls == []
    else:
        assert len(stat_calls) == 2
        assert stat_calls[0] == tmp_path
        assert stat_calls[1] in children
        assert scandir_calls == [tmp_path]
