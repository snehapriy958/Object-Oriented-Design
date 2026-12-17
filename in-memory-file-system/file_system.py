"""Thread-safe in-memory hierarchical file system.

All content and metadata live in Python objects. This module never reads from
or writes to the host operating system's filesystem.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from threading import RLock
from types import MappingProxyType
from typing import Callable, Iterable, Mapping


class FileSystemError(Exception):
    """Base exception for in-memory file-system operations."""


class InvalidPathError(FileSystemError):
    """Raised for malformed or semantically invalid paths."""


class NodeNotFoundError(FileSystemError):
    """Raised when a path component cannot be resolved."""


class AlreadyExistsError(FileSystemError):
    """Raised when creation would overwrite an existing child."""


class NotDirectoryError(FileSystemError):
    """Raised when a non-directory is used as a directory."""


class IsDirectoryError(FileSystemError):
    """Raised when a file-only operation receives a directory."""


class DirectoryNotEmptyError(FileSystemError):
    """Raised when a nonempty directory is removed without recursion."""


class StorageCapacityError(FileSystemError):
    """Raised when a mutation would exceed the configured byte quota."""


class RootOperationError(FileSystemError):
    """Raised when an operation would rename, move or delete the root."""


class CurrentDirectoryError(FileSystemError):
    """Raised when an operation would delete the current directory or ancestor."""


@dataclass(frozen=True, slots=True)
class FileMetadata:
    """Snapshot of a node's public metadata at one instant."""

    name: str
    node_type: str
    created_at: datetime
    modified_at: datetime
    size_bytes: int
    absolute_path: str


class FileSystemNode:
    """Common Composite component shared by file leaves and directories."""

    def __init__(self, name: str, parent: "Directory | None",
                 clock: Callable[[], datetime]) -> None:
        if parent is None:
            if name != "":
                raise InvalidPathError("the root name must be empty")
        else:
            _validate_name(name)
        self._name = name
        self._parent = parent
        self._clock = clock
        now = clock()
        self._created_at = now
        self._modified_at = now

    @property
    def name(self) -> str:
        return self._name

    @property
    def parent(self) -> "Directory | None":
        return self._parent

    @property
    def created_at(self) -> datetime:
        return self._created_at

    @property
    def modified_at(self) -> datetime:
        return self._modified_at

    @property
    def node_type(self) -> str:
        raise NotImplementedError

    @property
    def absolute_path(self) -> str:
        if self._parent is None:
            return "/"
        components: list[str] = []
        current: FileSystemNode | None = self
        while current is not None and current._parent is not None:
            components.append(current._name)
            current = current._parent
        return "/" + "/".join(reversed(components))

    @property
    def size_bytes(self) -> int:
        raise NotImplementedError

    def metadata(self) -> FileMetadata:
        """Return an immutable metadata snapshot."""
        return FileMetadata(self.name, self.node_type, self.created_at,
                            self.modified_at, self.size_bytes, self.absolute_path)

    def _touch(self, now: datetime | None = None) -> None:
        self._modified_at = now if now is not None else self._clock()


class File(FileSystemNode):
    """Leaf node whose content is stored as bytes."""

    def __init__(self, name: str, parent: "Directory | None",
                 clock: Callable[[], datetime], content: bytes = b"") -> None:
        super().__init__(name, parent, clock)
        self._content = bytes(content)

    @property
    def node_type(self) -> str:
        return "file"

    @property
    def size_bytes(self) -> int:
        return len(self._content)

    def read_bytes(self) -> bytes:
        """Return an immutable copy of the file bytes."""
        return bytes(self._content)

    def read_text(self, encoding: str = "utf-8") -> str:
        """Decode content with the selected codec; decoding errors propagate."""
        return self._content.decode(encoding)

    def _write(self, content: bytes, now: datetime) -> None:
        self._content = bytes(content)
        self._touch(now)

    def _append(self, content: bytes, now: datetime) -> None:
        self._content += content
        self._touch(now)


class Directory(FileSystemNode):
    """Composite node containing named child files and directories."""

    def __init__(self, name: str, parent: "Directory | None",
                 clock: Callable[[], datetime]) -> None:
        super().__init__(name, parent, clock)
        self._children: dict[str, FileSystemNode] = {}

    @property
    def node_type(self) -> str:
        return "directory"

    @property
    def children(self) -> Mapping[str, FileSystemNode]:
        """Expose a read-only snapshot, never the mutable child dictionary."""
        return MappingProxyType(dict(self._children))

    @property
    def size_bytes(self) -> int:
        total = 0
        stack: list[Directory] = [self]
        while stack:
            directory = stack.pop()
            for child in directory._children.values():
                if isinstance(child, File):
                    total += child.size_bytes
                else:
                    stack.append(child)
        return total

    def child(self, name: str) -> FileSystemNode | None:
        """Return a named child or None. Mutations remain file-system-owned."""
        return self._children.get(name)

    def _attach(self, child: FileSystemNode, now: datetime) -> None:
        """Attach a child internally; caller must hold the owning FS lock."""
        if child.name in self._children:
            raise AlreadyExistsError(f"child already exists: {child.name}")
        if child.parent is not self:
            raise AssertionError("child parent pointer must reference this directory")
        self._children[child.name] = child
        self._touch(now)

    def _detach(self, name: str, now: datetime) -> FileSystemNode:
        """Detach and return a child internally; caller holds the FS lock."""
        try:
            child = self._children.pop(name)
        except KeyError as exc:
            raise NodeNotFoundError(f"child does not exist: {name}") from exc
        self._touch(now)
        return child

    def list_children(self) -> tuple[FileSystemNode, ...]:
        """Return children in deterministic lexicographic order."""
        return tuple(self._children[name] for name in sorted(self._children))

    def walk_depth_first(self) -> Iterable[FileSystemNode]:
        """Yield descendants in deterministic pre-order using an explicit stack."""
        stack: list[FileSystemNode] = list(reversed(self.list_children()))
        while stack:
            node = stack.pop()
            yield node
            if isinstance(node, Directory):
                stack.extend(reversed(node.list_children()))

    def walk_breadth_first(self) -> Iterable[FileSystemNode]:
        """Yield descendants in deterministic breadth-first order."""
        queue: list[FileSystemNode] = list(self.list_children())
        index = 0
        while index < len(queue):
            node = queue[index]
            index += 1
            yield node
            if isinstance(node, Directory):
                queue.extend(node.list_children())


class StorageManager:
    """Content-byte quota accounting, accessed under the owning FS lock."""

    def __init__(self, capacity_bytes: int | None) -> None:
        if capacity_bytes is not None and (not isinstance(capacity_bytes, int) or capacity_bytes < 0):
            raise ValueError("capacity must be a nonnegative integer or None")
        self.capacity_bytes = capacity_bytes
        self.used_bytes = 0

    @property
    def remaining_bytes(self) -> int | None:
        return None if self.capacity_bytes is None else self.capacity_bytes - self.used_bytes

    def ensure_delta(self, delta: int) -> None:
        updated = self.used_bytes + delta
        if updated < 0:
            raise AssertionError("storage accounting underflow")
        if self.capacity_bytes is not None and updated > self.capacity_bytes:
            raise StorageCapacityError("operation exceeds storage capacity")

    def apply_delta(self, delta: int) -> None:
        self.ensure_delta(delta)
        self.used_bytes += delta


class InMemoryFileSystem:
    """In-memory rooted N-ary tree with process-local synchronized mutations."""

    def __init__(self, capacity_bytes: int | None = None,
                 clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = RLock()
        self._storage = StorageManager(capacity_bytes)
        self._root = Directory("", None, self._clock)
        self._cwd = self._root

    @property
    def root(self) -> Directory:
        """Return the root node reference; callers cannot replace the root."""
        return self._root

    def pwd(self) -> str:
        """Return the current directory's current absolute path."""
        with self._lock:
            return self._cwd.absolute_path

    def cd(self, path: str) -> str:
        """Change the shared working directory and return its absolute path."""
        with self._lock:
            node = self._resolve(path)
            if not isinstance(node, Directory):
                raise NotDirectoryError(f"not a directory: {path}")
            self._cwd = node
            return node.absolute_path

    def exists(self, path: str) -> bool:
        """Return False only for a missing path; malformed paths still raise."""
        with self._lock:
            try:
                self._resolve(path)
                return True
            except NodeNotFoundError:
                return False

    def is_file(self, path: str) -> bool:
        with self._lock:
            return isinstance(self._resolve(path), File)

    def is_directory(self, path: str) -> bool:
        with self._lock:
            return isinstance(self._resolve(path), Directory)

    def resolve(self, path: str) -> FileSystemNode:
        """Resolve a path and return its node reference."""
        with self._lock:
            return self._resolve(path)

    def mkdir(self, path: str, parents: bool = False) -> Directory:
        """Create one directory or all missing components atomically."""
        with self._lock:
            absolute, components, trailing = self._parse(path)
            current: FileSystemNode = self._root if absolute else self._cwd
            effective = [(index, part) for index, part in enumerate(components)
                         if part not in ("", ".")]
            if not effective:
                raise AlreadyExistsError(f"path already exists: {path}")
            last_index = effective[-1][0]
            planned: list[tuple[Directory, Directory]] = []
            overlay: dict[tuple[int, str], Directory] = {}
            for index, part in enumerate(components):
                if part == "":
                    continue
                if part == ".":
                    continue
                if part == "..":
                    if not isinstance(current, Directory):
                        raise NotDirectoryError("path component is not a directory")
                    current = current.parent or self._root
                    continue
                if not isinstance(current, Directory):
                    raise NotDirectoryError(f"intermediate component is a file: {part}")
                child = current._children.get(part) or overlay.get((id(current), part))
                if child is None:
                    if not parents and index != last_index:
                        raise NodeNotFoundError("parent directory does not exist")
                    _validate_name(part)
                    child = Directory(part, current, self._clock)
                    overlay[(id(current), part)] = child
                    planned.append((current, child))
                    current = child
                    continue
                if index == last_index:
                    if trailing and not isinstance(child, Directory):
                        raise NotDirectoryError("trailing slash requires a directory")
                    raise AlreadyExistsError(f"path already exists: {path}")
                if not isinstance(child, Directory):
                    raise NotDirectoryError(f"intermediate component is a file: {part}")
                current = child
            if not planned:
                raise AlreadyExistsError(f"path already exists: {path}")
            now = self._clock()
            for parent, child in planned:
                child._created_at = child._modified_at = now
                parent._children[child.name] = child
                parent._touch(now)
            assert isinstance(current, Directory)
            return current

    def create_file(self, path: str, content: str | bytes = b"") -> File:
        """Create a file, optionally with initial UTF-8 text or bytes."""
        data = _to_bytes(content)
        with self._lock:
            parent, name = self._resolve_parent(path)
            if name in parent._children:
                raise AlreadyExistsError(f"path already exists: {path}")
            self._storage.ensure_delta(len(data))
            node = File(name, parent, self._clock, data)
            now = self._clock()
            node._created_at = node._modified_at = now
            parent._attach(node, now)
            self._storage.apply_delta(len(data))
            return node

    def read_file(self, path: str, encoding: str = "utf-8") -> str:
        """Read a file and decode it; UnicodeDecodeError reports invalid text."""
        with self._lock:
            node = self._get_file(path)
            return node.read_text(encoding)

    def read_bytes(self, path: str) -> bytes:
        """Read file content without decoding."""
        with self._lock:
            return self._get_file(path).read_bytes()

    def write_file(self, path: str, content: str | bytes) -> None:
        """Replace a file's complete content while enforcing quota atomically."""
        data = _to_bytes(content)
        with self._lock:
            node = self._get_file(path)
            delta = len(data) - node.size_bytes
            self._storage.ensure_delta(delta)
            now = self._clock()
            node._write(data, now)
            self._storage.apply_delta(delta)

    def append_file(self, path: str, content: str | bytes) -> None:
        """Append bytes or UTF-8 text to a file as one synchronized update."""
        data = _to_bytes(content)
        with self._lock:
            node = self._get_file(path)
            self._storage.ensure_delta(len(data))
            now = self._clock()
            node._append(data, now)
            self._storage.apply_delta(len(data))

    def list_directory(self, path: str = ".") -> tuple[FileMetadata, ...]:
        """Return a sorted metadata snapshot of immediate children."""
        with self._lock:
            node = self._resolve(path)
            if not isinstance(node, Directory):
                raise NotDirectoryError(f"not a directory: {path}")
            return tuple(child.metadata() for child in node.list_children())

    def remove_file(self, path: str) -> None:
        """Remove a file and release its content bytes."""
        with self._lock:
            node = self._get_file(path)
            parent = node.parent
            assert parent is not None
            now = self._clock()
            parent._detach(node.name, now)
            self._storage.apply_delta(-node.size_bytes)

    def remove_directory(self, path: str, recursive: bool = False) -> None:
        """Remove an empty directory, or its complete subtree if recursive."""
        with self._lock:
            node = self._resolve(path)
            if not isinstance(node, Directory):
                raise NotDirectoryError(f"not a directory: {path}")
            if node is self._root:
                raise RootOperationError("cannot remove root")
            if self._is_ancestor_or_self(node, self._cwd):
                raise CurrentDirectoryError("cannot remove current directory or its ancestor")
            if node._children and not recursive:
                raise DirectoryNotEmptyError(f"directory not empty: {path}")
            parent = node.parent
            assert parent is not None
            released = node.size_bytes if recursive else 0
            parent._children.pop(node.name)
            parent._touch(self._clock())
            self._storage.apply_delta(-released)

    def rename(self, source: str, new_name: str) -> FileSystemNode:
        """Rename a file or directory within its current parent."""
        _validate_name(new_name)
        with self._lock:
            node = self._resolve(source)
            if node is self._root:
                raise RootOperationError("cannot rename root")
            parent = node.parent
            assert parent is not None
            if new_name == node.name:
                return node
            if new_name in parent._children:
                raise AlreadyExistsError(f"destination already exists: {new_name}")
            now = self._clock()
            parent._detach(node.name, now)
            old_name = node._name
            try:
                node._name = new_name
                parent._children[new_name] = node
            except Exception:
                node._name = old_name
                parent._children[old_name] = node
                raise
            node._touch(now)
            parent._touch(now)
            return node

    def move(self, source: str, destination_directory: str) -> FileSystemNode:
        """Move source beneath an existing directory, retaining its name.

        The destination is always a directory, never a new full path. Existing
        children are not overwritten. A same-parent move is a no-op.
        """
        with self._lock:
            node = self._resolve(source)
            destination = self._resolve(destination_directory)
            if node is self._root:
                raise RootOperationError("cannot move root")
            if not isinstance(destination, Directory):
                raise NotDirectoryError("move destination must be a directory")
            old_parent = node.parent
            assert old_parent is not None
            if destination is old_parent:
                return node
            if node.name in destination._children:
                raise AlreadyExistsError(f"destination already contains {node.name}")
            ancestor: Directory | None = destination
            while ancestor is not None:
                if ancestor is node:
                    raise InvalidPathError("cannot move a directory into itself or its descendant")
                ancestor = ancestor.parent
            # All validation precedes the structural change.
            now = self._clock()
            old_parent._detach(node.name, now)
            node._parent = destination
            destination._children[node.name] = node
            node._touch(now)
            destination._touch(now)
            return node

    def copy(self, source: str, destination_directory: str,
             new_name: str | None = None) -> FileSystemNode:
        """Deep-copy a node beneath an existing directory.

        Default destination name is ``<source-name>_copy``. All nodes are
        independently allocated; file contents are byte-copied. A detached
        clone and quota check happen before the destination is modified.
        """
        with self._lock:
            original = self._resolve(source)
            destination = self._resolve(destination_directory)
            if not isinstance(destination, Directory):
                raise NotDirectoryError("copy destination must be a directory")
            if isinstance(original, Directory) and self._is_ancestor_or_self(original, destination):
                raise InvalidPathError("cannot copy a directory into its own descendant")
            name = _validate_name(new_name if new_name is not None else f"{original.name}_copy")
            if name in destination._children:
                raise AlreadyExistsError(f"destination already contains {name}")
            byte_count = original.size_bytes
            self._storage.ensure_delta(byte_count)
            now = self._clock()
            clone = self._clone(original, destination, name, now)
            destination._attach(clone, now)
            self._storage.apply_delta(byte_count)
            return clone

    def search(self, start: str = "/", name: str | None = None,
               prefix: str | None = None, extension: str | None = None,
               breadth_first: bool = False) -> tuple[FileMetadata, ...]:
        """Search descendants by exact name, prefix and/or file extension."""
        if sum(value is not None for value in (name, prefix, extension)) == 0:
            raise ValueError("provide at least one search criterion")
        with self._lock:
            root = self._resolve(start)
            nodes = (root.walk_breadth_first() if breadth_first else root.walk_depth_first()) \
                if isinstance(root, Directory) else iter(())
            found: list[FileMetadata] = []
            for node in nodes:
                if name is not None and node.name != name:
                    continue
                if prefix is not None and not node.name.startswith(prefix):
                    continue
                if extension is not None and (not isinstance(node, File)
                                               or not node.name.endswith(extension)):
                    continue
                found.append(node.metadata())
            if not isinstance(root, Directory):
                if ((name is None or root.name == name)
                        and (prefix is None or root.name.startswith(prefix))
                        and (extension is None or isinstance(root, File)
                             and root.name.endswith(extension))):
                    found.append(root.metadata())
            return tuple(found)

    def render_tree(self, path: str = "/") -> str:
        """Render a deterministic Unicode tree without host filesystem access."""
        with self._lock:
            node = self._resolve(path)
            lines = ["/"] if node is self._root else [node.name + ("/" if isinstance(node, Directory) else "")]
            if not isinstance(node, Directory):
                return "\n".join(lines)
            stack: list[tuple[FileSystemNode, str, bool, bool]] = []
            children = node.list_children()
            for index in range(len(children) - 1, -1, -1):
                child = children[index]
                stack.append((child, "", index == len(children) - 1, True))
            while stack:
                current, prefix, last, _ = stack.pop()
                lines.append(prefix + ("\\-- " if last else "+-- ") + current.name
                             + ("/" if isinstance(current, Directory) else ""))
                if isinstance(current, Directory):
                    descendants = current.list_children()
                    next_prefix = prefix + ("    " if last else "|   ")
                    for index in range(len(descendants) - 1, -1, -1):
                        stack.append((descendants[index], next_prefix,
                                      index == len(descendants) - 1, True))
            return "\n".join(lines)

    @property
    def used_bytes(self) -> int:
        with self._lock:
            return self._storage.used_bytes

    @property
    def capacity_bytes(self) -> int | None:
        return self._storage.capacity_bytes

    @property
    def remaining_bytes(self) -> int | None:
        with self._lock:
            return self._storage.remaining_bytes

    def check_invariants(self) -> bool:
        """Perform a full debug audit of tree links, uniqueness and storage."""
        with self._lock:
            if self._root.parent is not None or self._root.name != "":
                raise AssertionError("root invariant violated")
            seen: set[int] = set()
            calculated_size = 0
            stack: list[tuple[FileSystemNode, Directory | None]] = [(self._root, None)]
            while stack:
                node, expected_parent = stack.pop()
                identity = id(node)
                if identity in seen:
                    raise AssertionError("cycle or duplicate node reference")
                seen.add(identity)
                if node.parent is not expected_parent:
                    raise AssertionError(f"parent mismatch at {node.absolute_path}")
                absolute_path = node.absolute_path
                if not absolute_path.startswith("/") or self._resolve(absolute_path) is not node:
                    raise AssertionError(f"absolute path does not resolve to node: {absolute_path}")
                if isinstance(node, File):
                    if node.size_bytes != len(node._content):
                        raise AssertionError("file byte size mismatch")
                    calculated_size += node.size_bytes
                elif isinstance(node, Directory):
                    for key, child in node._children.items():
                        if key != child.name:
                            raise AssertionError("child key/name mismatch")
                        if not key or key in (".", "..") or "/" in key or "\\" in key or "\0" in key:
                            raise AssertionError("invalid child name")
                        stack.append((child, node))
                else:
                    raise AssertionError("unknown node type")
            if calculated_size != self._storage.used_bytes:
                raise AssertionError(f"storage mismatch: tree={calculated_size}, counter={self._storage.used_bytes}")
            if self._storage.capacity_bytes is not None and calculated_size > self._storage.capacity_bytes:
                raise AssertionError("capacity exceeded")
            if id(self._cwd) not in seen:
                raise AssertionError("working directory is not reachable")
            return True

    def _parse(self, path: str) -> tuple[bool, list[str], bool]:
        if not isinstance(path, str) or path == "":
            raise InvalidPathError("path must be a nonempty string")
        if "\0" in path:
            raise InvalidPathError("null characters are not allowed in paths")
        if "\\" in path:
            raise InvalidPathError("paths use POSIX '/' separators only")
        absolute = path.startswith("/")
        trailing = len(path) > 1 and path.endswith("/")
        return absolute, path.split("/"), trailing

    def _resolve(self, path: str) -> FileSystemNode:
        absolute, raw_components, trailing = self._parse(path)
        current: FileSystemNode = self._root if absolute else self._cwd
        components = [component for component in raw_components if component != ""]
        for index, component in enumerate(components):
            if component == ".":
                continue
            if component == "..":
                if not isinstance(current, Directory):
                    raise NotDirectoryError("cannot traverse above a file")
                current = current.parent or self._root
                continue
            if not isinstance(current, Directory):
                raise NotDirectoryError(f"intermediate node is a file: {current.absolute_path}")
            child = current._children.get(component)
            if child is None:
                raise NodeNotFoundError(f"path does not exist: {path}")
            current = child
            if index < len(components) - 1 and not isinstance(current, Directory):
                raise NotDirectoryError(f"intermediate node is a file: {current.absolute_path}")
        if trailing and not isinstance(current, Directory):
            raise NotDirectoryError(f"trailing slash requires a directory: {path}")
        return current

    def _resolve_parent(self, path: str) -> tuple[Directory, str]:
        absolute, components, trailing = self._parse(path)
        if trailing:
            raise InvalidPathError("file paths cannot end with a slash")
        raw = [part for part in components if part != ""]
        if not raw:
            raise InvalidPathError("root is not a file path")
        name = raw[-1]
        if name in (".", ".."):
            raise InvalidPathError("file name cannot be '.' or '..'")
        _validate_name(name)
        parent_path = ("/" if absolute else "") + "/".join(raw[:-1])
        if parent_path in ("", "/"):
            parent = self._root if absolute or parent_path == "/" else self._cwd
        else:
            parent_node = self._resolve(parent_path)
            if not isinstance(parent_node, Directory):
                raise NotDirectoryError("file parent is not a directory")
            parent = parent_node
        return parent, name

    def _get_file(self, path: str) -> File:
        node = self._resolve(path)
        if isinstance(node, Directory):
            raise IsDirectoryError(f"is a directory: {path}")
        return node

    def _is_ancestor_or_self(self, ancestor: Directory, node: Directory) -> bool:
        current: Directory | None = node
        while current is not None:
            if current is ancestor:
                return True
            current = current.parent
        return False

    def _clone(self, source: FileSystemNode, parent: Directory, name: str,
               now: datetime) -> FileSystemNode:
        def clone_node(original: FileSystemNode, new_parent: Directory,
                       new_name: str) -> FileSystemNode:
            if isinstance(original, File):
                clone_node_value: FileSystemNode = File(
                    new_name, new_parent, self._clock, original.read_bytes())
            else:
                clone_node_value = Directory(new_name, new_parent, self._clock)
            clone_node_value._created_at = clone_node_value._modified_at = now
            return clone_node_value

        root_clone = clone_node(source, parent, name)
        if isinstance(source, Directory):
            stack: list[tuple[Directory, Directory]] = [(source, root_clone)]  # type: ignore[list-item]
            while stack:
                original_directory, copied_directory = stack.pop()
                for child in original_directory.list_children():
                    copied_child = clone_node(child, copied_directory, child.name)
                    copied_directory._children[copied_child.name] = copied_child
                    if isinstance(child, Directory):
                        assert isinstance(copied_child, Directory)
                        stack.append((child, copied_child))
        return root_clone


def _validate_name(name: str) -> str:
    if not isinstance(name, str) or not name:
        raise InvalidPathError("node name must be a nonempty string")
    if name in (".", "..") or "/" in name or "\\" in name or "\0" in name:
        raise InvalidPathError(f"invalid node name: {name!r}")
    return name


def _to_bytes(content: str | bytes) -> bytes:
    if isinstance(content, bytes):
        return bytes(content)
    if isinstance(content, str):
        return content.encode("utf-8")
    raise TypeError("content must be str or bytes")

