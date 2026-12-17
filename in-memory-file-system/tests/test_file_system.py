"""Behavioral, invariant and concurrency tests for the in-memory file system."""
from __future__ import annotations

import random
import threading
import unittest
from datetime import datetime, timedelta, timezone

from file_system import (
    AlreadyExistsError, CurrentDirectoryError, DirectoryNotEmptyError,
    InMemoryFileSystem, InvalidPathError, IsDirectoryError, NodeNotFoundError,
    NotDirectoryError, RootOperationError, StorageCapacityError,
)


class DeterministicClock:
    def __init__(self) -> None:
        self.value = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        self.value += timedelta(seconds=1)
        return self.value


class FileSystemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fs = InMemoryFileSystem(clock=DeterministicClock())

    def test_root_initialization_empty_listing_and_root_metadata(self):
        self.assertEqual(self.fs.pwd(), "/")
        self.assertTrue(self.fs.is_directory("/"))
        self.assertEqual(self.fs.list_directory("/"), ())
        self.assertEqual(self.fs.resolve("/").metadata().absolute_path, "/")
        self.assertIsNone(self.fs.resolve("/").parent)
        self.assertTrue(self.fs.check_invariants())

    def test_nested_and_recursive_directory_creation_relationships(self):
        leaf = self.fs.mkdir("/home/sneha/projects", parents=True)
        self.assertEqual(leaf.absolute_path, "/home/sneha/projects")
        self.assertEqual(leaf.parent.absolute_path, "/home/sneha")
        self.assertTrue(self.fs.is_directory("/home"))
        self.assertTrue(self.fs.check_invariants())

    def test_mkdir_existing_and_missing_parent_behaviour(self):
        self.fs.mkdir("/one")
        with self.assertRaises(AlreadyExistsError):
            self.fs.mkdir("/one")
        with self.assertRaises(NodeNotFoundError):
            self.fs.mkdir("/one/two/three")
        self.assertFalse(self.fs.exists("/one/two"))

    def test_sequential_parent_resolution_and_atomic_recursive_mkdir(self):
        made = self.fs.mkdir("/created/../sibling/child", parents=True)
        self.assertEqual(made.absolute_path, "/sibling/child")
        self.assertTrue(self.fs.is_directory("/created"))
        self.assertTrue(self.fs.check_invariants())
        fresh = InMemoryFileSystem()
        with self.assertRaises(NodeNotFoundError):
            fresh.mkdir("/missing/../child", parents=False)
        self.assertFalse(fresh.exists("/missing"))

    def test_files_and_directory_name_collisions(self):
        self.fs.create_file("/same")
        with self.assertRaises(AlreadyExistsError):
            self.fs.mkdir("/same")
        with self.assertRaises(AlreadyExistsError):
            self.fs.create_file("/same")

    def test_absolute_relative_and_normalized_path_resolution(self):
        self.fs.mkdir("/home/sneha/projects", parents=True)
        self.fs.create_file("/home/sneha/doc.txt")
        self.fs.cd("/home/sneha")
        self.assertEqual(self.fs.resolve("./projects//../doc.txt").absolute_path,
                         "/home/sneha/doc.txt")
        self.assertEqual(self.fs.resolve("../../home/sneha").absolute_path,
                         "/home/sneha")
        self.assertEqual(self.fs.resolve("projects///").absolute_path,
                         "/home/sneha/projects")

    def test_empty_invalid_null_backslash_and_above_root_paths(self):
        for invalid in ("", "a\x00b", "a\\b"):
            with self.assertRaises(InvalidPathError):
                self.fs.resolve(invalid)
        self.assertEqual(self.fs.resolve("../../../../").absolute_path, "/")
        with self.assertRaises(InvalidPathError):
            self.fs.create_file("/bad/name/")
        with self.assertRaises(NodeNotFoundError):
            self.fs.mkdir("/bad//.././")

    def test_file_as_intermediate_and_trailing_slash_semantics(self):
        self.fs.create_file("/a")
        with self.assertRaises(NotDirectoryError):
            self.fs.resolve("/a/b")
        with self.assertRaises(NotDirectoryError):
            self.fs.resolve("/a/")
        with self.assertRaises(InvalidPathError):
            self.fs.create_file("/a/")
        with self.assertRaises(IsDirectoryError):
            self.fs.read_file("/")

    def test_case_sensitive_names(self):
        self.fs.mkdir("/Data")
        self.fs.mkdir("/data")
        self.assertNotEqual(self.fs.resolve("/Data"), self.fs.resolve("/data"))

    def test_working_directory_reference_survives_rename_and_move(self):
        self.fs.mkdir("/home/user/work", parents=True)
        self.fs.cd("/home/user/work")
        self.fs.rename("/home/user", "person")
        self.assertEqual(self.fs.pwd(), "/home/person/work")
        self.fs.mkdir("/archive")
        self.fs.move("/home/person", "/archive")
        self.assertEqual(self.fs.pwd(), "/archive/person/work")
        self.assertTrue(self.fs.check_invariants())

    def test_working_directory_and_ancestor_deletion_protection(self):
        self.fs.mkdir("/a/b/c", parents=True)
        self.fs.cd("/a/b/c")
        for path in ("/a", "/a/b", "/a/b/c"):
            with self.assertRaises(CurrentDirectoryError):
                self.fs.remove_directory(path, recursive=True)
        self.fs.cd("/")
        self.fs.remove_directory("/a", recursive=True)
        self.assertFalse(self.fs.exists("/a"))

    def test_root_rename_move_and_delete_protection(self):
        with self.assertRaises(RootOperationError):
            self.fs.rename("/", "root2")
        with self.assertRaises(RootOperationError):
            self.fs.move("/", "/")
        with self.assertRaises(RootOperationError):
            self.fs.remove_directory("/", recursive=True)

    def test_text_binary_empty_and_utf8_byte_sizes(self):
        empty = self.fs.create_file("/empty")
        ascii_file = self.fs.create_file("/ascii", "abc")
        unicode_file = self.fs.create_file("/unicode", "é🙂")
        binary_file = self.fs.create_file("/binary", b"\xff\x00\x10")
        self.assertEqual(empty.size_bytes, 0)
        self.assertEqual(ascii_file.size_bytes, 3)
        self.assertEqual(len("é🙂"), 2)
        self.assertEqual(unicode_file.size_bytes, len("é🙂".encode("utf-8")))
        self.assertEqual(self.fs.read_bytes("/binary"), b"\xff\x00\x10")
        with self.assertRaises(UnicodeDecodeError):
            self.fs.read_file("/binary")

    def test_write_overwrite_append_and_metadata_clock(self):
        node = self.fs.create_file("/notes", "old")
        created = node.created_at
        changed = node.modified_at
        self.fs.write_file("/notes", "newer")
        self.assertEqual(self.fs.read_file("/notes"), "newer")
        self.assertEqual(node.size_bytes, 5)
        self.assertEqual(node.created_at, created)
        self.assertGreater(node.modified_at, changed)
        before_append = node.modified_at
        self.fs.append_file("/notes", "!")
        self.assertEqual(self.fs.read_file("/notes"), "newer!")
        self.assertGreater(node.modified_at, before_append)

    def test_sorted_listing_metadata_and_directory_size(self):
        self.fs.mkdir("/d")
        self.fs.create_file("/d/z", "123")
        self.fs.mkdir("/d/sub")
        self.fs.create_file("/d/sub/a", "45")
        metadata = self.fs.list_directory("/d")
        self.assertEqual([entry.name for entry in metadata], ["sub", "z"])
        self.assertEqual(self.fs.resolve("/d").size_bytes, 5)
        self.assertEqual(self.fs.resolve("/d").metadata().node_type, "directory")
        self.assertEqual(self.fs.resolve("/d/z").metadata().size_bytes, 3)

    def test_file_and_directory_rename_updates_paths_and_parent_time(self):
        parent = self.fs.mkdir("/docs")
        file_node = self.fs.create_file("/docs/old.txt", "data")
        prior_parent_time = parent.modified_at
        self.fs.rename("/docs/old.txt", "new.txt")
        self.assertFalse(self.fs.exists("/docs/old.txt"))
        self.assertEqual(file_node.absolute_path, "/docs/new.txt")
        self.assertGreater(parent.modified_at, prior_parent_time)
        self.fs.rename("/docs", "manuals")
        self.assertEqual(file_node.absolute_path, "/manuals/new.txt")

    def test_rename_validation_and_collision_are_atomic(self):
        self.fs.mkdir("/d")
        self.fs.create_file("/d/a")
        self.fs.create_file("/d/b")
        before = self.fs.render_tree()
        with self.assertRaises(AlreadyExistsError):
            self.fs.rename("/d/a", "b")
        with self.assertRaises(InvalidPathError):
            self.fs.rename("/d/a", "../escape")
        self.assertEqual(self.fs.render_tree(), before)
        self.assertTrue(self.fs.check_invariants())

    def test_file_and_directory_moves_preserve_descendants_and_storage(self):
        self.fs.mkdir("/a/sub", parents=True)
        self.fs.mkdir("/b")
        self.fs.create_file("/a/sub/data", "payload")
        before_used = self.fs.used_bytes
        moved = self.fs.move("/a/sub", "/b")
        self.assertEqual(moved.absolute_path, "/b/sub")
        self.assertTrue(self.fs.exists("/b/sub/data"))
        self.assertEqual(self.fs.used_bytes, before_used)
        file_node = self.fs.move("/b/sub/data", "/a")
        self.assertEqual(file_node.absolute_path, "/a/data")
        self.assertTrue(self.fs.check_invariants())

    def test_move_prevents_cycles_collisions_and_root_move(self):
        self.fs.mkdir("/a/b", parents=True)
        self.fs.mkdir("/target")
        before = self.fs.render_tree()
        with self.assertRaises(InvalidPathError):
            self.fs.move("/a", "/a/b")
        self.fs.mkdir("/target/a")
        with self.assertRaises(AlreadyExistsError):
            self.fs.move("/a", "/target")
        with self.assertRaises(RootOperationError):
            self.fs.move("/", "/target")
        self.assertTrue(self.fs.exists("/a/b"))
        self.assertTrue(before.startswith("/"))
        self.assertTrue(self.fs.check_invariants())

    def test_move_destination_must_be_existing_directory_and_same_parent_noop(self):
        self.fs.mkdir("/d")
        item = self.fs.create_file("/d/f")
        self.assertIs(self.fs.move("/d/f", "/d"), item)
        with self.assertRaises(NodeNotFoundError):
            self.fs.move("/d/f", "/missing")

    def test_file_copy_is_independent_and_consumes_storage(self):
        self.fs.create_file("/source", b"abc")
        original_used = self.fs.used_bytes
        copied = self.fs.copy("/source", "/", "copy")
        self.assertEqual(self.fs.used_bytes, original_used + 3)
        self.fs.write_file("/copy", b"xyz123")
        self.assertEqual(self.fs.read_bytes("/source"), b"abc")
        self.assertEqual(copied.size_bytes, 6)
        self.assertTrue(self.fs.check_invariants())

    def test_recursive_copy_has_independent_node_identity(self):
        self.fs.mkdir("/tree/sub", parents=True)
        original_dir = self.fs.resolve("/tree/sub")
        original_file = self.fs.create_file("/tree/sub/item", "old")
        copied = self.fs.copy("/tree", "/", "tree-copy")
        copied_dir = self.fs.resolve("/tree-copy/sub")
        copied_file = self.fs.resolve("/tree-copy/sub/item")
        self.assertIsNot(copied, self.fs.resolve("/tree"))
        self.assertIsNot(copied_dir, original_dir)
        self.assertIsNot(copied_file, original_file)
        self.fs.write_file("/tree-copy/sub/item", "new")
        self.assertEqual(self.fs.read_file("/tree/sub/item"), "old")

    def test_copy_into_descendant_and_collision_are_atomic(self):
        self.fs.mkdir("/a/b", parents=True)
        before = self.fs.render_tree()
        with self.assertRaises(InvalidPathError):
            self.fs.copy("/a", "/a/b", "nested")
        self.fs.create_file("/a/copy", "x")
        before_collision = self.fs.render_tree()
        with self.assertRaises(AlreadyExistsError):
            self.fs.copy("/a/copy", "/a", "copy")
        self.assertEqual(self.fs.render_tree(), before_collision)
        self.assertTrue(before.startswith("/"))

    def test_nonempty_directory_requires_recursive_deletion(self):
        self.fs.mkdir("/d/sub", parents=True)
        self.fs.create_file("/d/f", "x")
        before = self.fs.render_tree()
        with self.assertRaises(DirectoryNotEmptyError):
            self.fs.remove_directory("/d")
        self.assertEqual(self.fs.render_tree(), before)

    def test_recursive_deletion_releases_all_file_bytes(self):
        self.fs.mkdir("/d/sub", parents=True)
        self.fs.create_file("/d/a", "abc")
        self.fs.create_file("/d/sub/b", b"12345")
        self.assertEqual(self.fs.used_bytes, 8)
        self.fs.remove_directory("/d", recursive=True)
        self.assertEqual(self.fs.used_bytes, 0)
        self.assertFalse(self.fs.exists("/d"))
        self.assertTrue(self.fs.check_invariants())

    def test_storage_capacity_write_append_copy_and_failed_state(self):
        fs = InMemoryFileSystem(capacity_bytes=5)
        fs.create_file("/f", "abc")
        fs.write_file("/f", "12345")
        snapshot = fs.read_bytes("/f")
        with self.assertRaises(StorageCapacityError):
            fs.append_file("/f", "!")
        self.assertEqual(fs.read_bytes("/f"), snapshot)
        self.assertEqual(fs.used_bytes, 5)
        with self.assertRaises(StorageCapacityError):
            fs.copy("/f", "/", "copy")
        self.assertFalse(fs.exists("/copy"))
        self.assertEqual(fs.used_bytes, 5)
        fs.write_file("/f", "x")
        self.assertEqual(fs.used_bytes, 1)

    def test_capacity_create_and_delete_accounting(self):
        fs = InMemoryFileSystem(capacity_bytes=3)
        fs.create_file("/empty")
        fs.create_file("/f", "abc")
        with self.assertRaises(StorageCapacityError):
            fs.create_file("/too", "x")
        fs.remove_file("/f")
        self.assertEqual(fs.used_bytes, 0)
        self.assertEqual(fs.remaining_bytes, 3)

    def test_search_exact_prefix_extension_and_traversal_order(self):
        self.fs.mkdir("/d/a", parents=True)
        self.fs.create_file("/d/b.txt")
        self.fs.create_file("/d/a/sub.txt")
        dfs = self.fs.search("/d", extension=".txt")
        bfs = self.fs.search("/d", extension=".txt", breadth_first=True)
        self.assertEqual([m.name for m in dfs], ["sub.txt", "b.txt"])
        self.assertEqual([m.name for m in bfs], ["b.txt", "sub.txt"])
        self.assertEqual([m.name for m in self.fs.search("/d", prefix="a")], ["a"])
        self.assertEqual(len(self.fs.search("/d", name="b.txt")), 1)
        with self.assertRaises(ValueError):
            self.fs.search("/d")

    def test_tree_render_is_deterministic(self):
        self.fs.mkdir("/z/sub", parents=True)
        self.fs.create_file("/a.txt", "a")
        self.fs.create_file("/z/sub/x", "x")
        expected = "/\n+-- a.txt\n\\-- z/\n    \\-- sub/\n        \\-- x"
        self.assertEqual(self.fs.render_tree(), expected)
        self.assertEqual(self.fs.render_tree(), self.fs.render_tree())

    def test_storage_capacity_configuration_validation(self):
        with self.assertRaises(ValueError):
            InMemoryFileSystem(capacity_bytes=-1)
        with self.assertRaises(ValueError):
            InMemoryFileSystem(capacity_bytes=1.5)

    def test_seeded_2000_operation_flat_reference_model(self):
        """Compare outcomes to a separately implemented canonical-path map."""
        rng = random.Random(20261219)
        fs = InMemoryFileSystem(capacity_bytes=10_000_000)
        # None denotes a directory, bytes denote a file. This model uses only
        # canonical strings and os-independent string prefix operations.
        model: dict[str, bytes | None] = {"/": None}
        successful = 0

        def parent_path(path: str) -> str:
            head = path.rsplit("/", 1)[0]
            return head or "/"

        for step in range(2000):
            operation = rng.choice(("mkdir", "create", "write", "append", "remove", "move", "copy"))
            directory_paths = [path for path, value in model.items() if value is None]
            file_paths = [path for path, value in model.items() if value is not None]
            chosen_dir = rng.choice(directory_paths)
            name = f"n{rng.randrange(16)}"
            candidate = (chosen_dir.rstrip("/") + "/" + name) if chosen_dir != "/" else "/" + name
            succeeded = False
            try:
                if operation == "mkdir":
                    expected = candidate not in model
                    try:
                        fs.mkdir(candidate)
                        actual = True
                    except Exception:
                        actual = False
                    if actual != expected:
                        self.fail(f"mkdir outcome mismatch at operation {step}: {candidate}")
                    if expected:
                        model[candidate] = None
                    succeeded = actual
                elif operation == "create":
                    data = bytes([rng.randrange(256)]) * rng.randrange(4)
                    expected = candidate not in model
                    try:
                        fs.create_file(candidate, data)
                        actual = True
                    except Exception:
                        actual = False
                    if actual != expected:
                        self.fail(f"create outcome mismatch at operation {step}: {candidate}")
                    if expected:
                        model[candidate] = data
                    succeeded = actual
                elif operation in ("write", "append") and file_paths:
                    target = rng.choice(file_paths)
                    data = bytes([rng.randrange(256)]) * rng.randrange(4)
                    if operation == "write":
                        fs.write_file(target, data)
                        model[target] = data
                    else:
                        fs.append_file(target, data)
                        model[target] = model[target] + data
                    succeeded = True
                elif operation == "remove" and file_paths:
                    target = rng.choice(file_paths)
                    fs.remove_file(target)
                    del model[target]
                    succeeded = True
                elif operation == "move" and file_paths:
                    target = rng.choice(file_paths)
                    destination = rng.choice(directory_paths)
                    target_name = target.rsplit("/", 1)[-1]
                    new_path = (destination.rstrip("/") + "/" + target_name) if destination != "/" else "/" + target_name
                    expected = new_path not in model or new_path == target
                    try:
                        fs.move(target, destination)
                        actual = True
                    except Exception:
                        actual = False
                    if actual != expected:
                        self.fail(f"move outcome mismatch at operation {step}: {target} to {destination}")
                    if expected:
                        if new_path != target:
                            model[new_path] = model.pop(target)
                        succeeded = True
                elif operation == "copy" and file_paths:
                    target = rng.choice(file_paths)
                    destination = rng.choice(directory_paths)
                    target_name = target.rsplit("/", 1)[-1] + "_c"
                    new_path = (destination.rstrip("/") + "/" + target_name) if destination != "/" else "/" + target_name
                    expected = new_path not in model
                    try:
                        fs.copy(target, destination, target_name)
                        actual = True
                    except Exception:
                        actual = False
                    if actual != expected:
                        self.fail(f"copy outcome mismatch at operation {step}: {target} to {destination}")
                    if expected:
                        model[new_path] = model[target]
                        succeeded = True
                else:
                    # A valid no-op path when selected operation lacks a file.
                    succeeded = False
            except Exception as error:
                self.fail(f"unexpected error at seeded operation {step} ({operation}): {error}")
            successful += int(succeeded)
            expected_used = sum(len(value) for value in model.values() if value is not None)
            self.assertEqual(fs.used_bytes, expected_used, f"storage after operation {step}")
            self.assertEqual(fs.render_tree(), self._render_reference(model),
                             f"tree after operation {step}")
            self.assertTrue(fs.check_invariants())
            for path, value in model.items():
                self.assertTrue(fs.exists(path), f"missing reference path {path} at {step}")
                if value is not None:
                    self.assertEqual(fs.read_bytes(path), value,
                                     f"content mismatch {path} at operation {step}")
        self.assertGreater(successful, 100)

    @staticmethod
    def _render_reference(model: dict[str, bytes | None]) -> str:
        """Render from flat canonical paths without using file-system code."""
        lines = ["/"]
        children: dict[str, list[str]] = {}
        for path in model:
            if path == "/":
                continue
            parent = path.rsplit("/", 1)[0] or "/"
            children.setdefault(parent, []).append(path)
        stack: list[tuple[str, str, bool]] = []
        for child in sorted(children.get("/", []), reverse=True):
            stack.append((child, "", child == sorted(children.get("/", []))[-1]))
        while stack:
            path, prefix, last = stack.pop()
            name = path.rsplit("/", 1)[-1]
            is_dir = model[path] is None
            lines.append(prefix + ("\\-- " if last else "+-- ") + name + ("/" if is_dir else ""))
            if is_dir:
                next_prefix = prefix + ("    " if last else "|   ")
                descendants = sorted(children.get(path, []))
                for child in reversed(descendants):
                    stack.append((child, next_prefix, child == descendants[-1]))
        return "\n".join(lines)

    def test_concurrent_duplicate_file_creation_is_atomic(self):
        barrier = threading.Barrier(8)
        successes, failures = [], []

        def worker():
            barrier.wait()
            try:
                successes.append(self.fs.create_file("/same"))
            except AlreadyExistsError as error:
                failures.append(error)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 7)
        self.assertTrue(self.fs.check_invariants())

    def test_concurrent_appends_preserve_all_bytes(self):
        self.fs.create_file("/log")
        count = 12
        barrier = threading.Barrier(count)

        def worker(index):
            barrier.wait()
            self.fs.append_file("/log", f"<{index:02d}>")

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(count)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        content = self.fs.read_file("/log")
        self.assertEqual(len(content), count * 4)
        self.assertEqual(sorted(content[i:i+4] for i in range(0, len(content), 4)),
                         sorted(f"<{i:02d}>" for i in range(count)))
        self.assertTrue(self.fs.check_invariants())

    def test_concurrent_capacity_competition_never_overcommits(self):
        fs = InMemoryFileSystem(capacity_bytes=100)
        barrier = threading.Barrier(2)
        successes, failures = [], []

        def worker(name):
            barrier.wait()
            try:
                fs.create_file("/" + name, b"x" * 60)
                successes.append(name)
            except StorageCapacityError as error:
                failures.append(error)

        threads = [threading.Thread(target=worker, args=(name,)) for name in ("a", "b")]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 1)
        self.assertEqual(fs.used_bytes, 60)
        self.assertTrue(fs.check_invariants())

    def test_concurrent_moves_to_same_named_destination(self):
        self.fs.mkdir("/left")
        self.fs.mkdir("/right")
        self.fs.mkdir("/other")
        self.fs.create_file("/left/item", "L")
        self.fs.create_file("/other/item", "R")
        barrier = threading.Barrier(2)
        outcomes = []

        def worker(source):
            barrier.wait()
            try:
                self.fs.move(source, "/right")
                outcomes.append("moved")
            except AlreadyExistsError:
                outcomes.append("collision")

        threads = [threading.Thread(target=worker, args=(path,))
                   for path in ("/left/item", "/other/item")]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        self.assertCountEqual(outcomes, ["moved", "collision"])
        self.assertEqual(len(self.fs.list_directory("/right")), 1)
        self.assertTrue(self.fs.check_invariants())

    def test_concurrent_reads_and_writes_return_complete_snapshots(self):
        self.fs.create_file("/atomic", b"A" * 128)
        barrier = threading.Barrier(2)
        snapshots = []

        def reader():
            barrier.wait()
            for _ in range(80):
                snapshots.append(self.fs.read_bytes("/atomic"))

        def writer():
            barrier.wait()
            for index in range(80):
                self.fs.write_file("/atomic", (b"B" if index % 2 else b"A") * 128)

        threads = [threading.Thread(target=reader), threading.Thread(target=writer)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        self.assertTrue(snapshots)
        self.assertTrue(all(value in (b"A" * 128, b"B" * 128) for value in snapshots))
        self.assertTrue(self.fs.check_invariants())

    def test_concurrent_delete_and_mutation_leave_valid_tree(self):
        self.fs.create_file("/target", b"start")
        barrier = threading.Barrier(2)
        outcomes = []

        def delete():
            barrier.wait()
            try:
                self.fs.remove_file("/target")
                outcomes.append("deleted")
            except NodeNotFoundError:
                outcomes.append("missing")

        def append():
            barrier.wait()
            try:
                self.fs.append_file("/target", b"+mutation")
                outcomes.append("mutated")
            except NodeNotFoundError:
                outcomes.append("missing")

        threads = [threading.Thread(target=delete), threading.Thread(target=append)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        self.assertEqual(len(outcomes), 2)
        self.assertTrue(self.fs.check_invariants())
        self.assertEqual(self.fs.used_bytes, 0 if not self.fs.exists("/target") else len(b"start+mutation"))


if __name__ == "__main__":
    unittest.main()
