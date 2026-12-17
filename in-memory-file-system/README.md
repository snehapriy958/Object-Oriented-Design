# In-Memory File System

A standard-library Python model of a small, hierarchical file system. All nodes, bytes and metadata are held in Python memory. No method opens, reads, writes, renames or deletes host files. The goal is to make tree structure, path semantics, Composite design and synchronized mutation understandable.

## 1. Real-World Motivation

Filesystems organize named data into directories so that applications can address information by path rather than by a flat list. An in-memory version is useful for learning, tests, virtual workspaces, interpreters, archive tools and sandbox prototypes. A correct tree has more obligations than a dictionary of path strings: parent links, subtree movement, path resolution, quota updates, metadata, and concurrent mutations must remain consistent together.

## 2. Problem Statement, Requirements and Assumptions

The system creates root and nested directories, byte-backed files, reads/writes/appends, lists, deletes, renames, moves, deep copies, resolves absolute and relative paths, manages one working directory per file-system instance, reports metadata and size, searches, renders the tree, accounts for optional byte capacity and synchronizes all public operations.

Assumptions and business rules:

- Paths use POSIX `/` separators on every host. Backslashes and NUL are rejected. Names are case-sensitive and cannot be empty, `.` or `..`, or contain `/`, `\` or NUL.
- Repeated separators, `.` and trailing separators are accepted for resolution. `..` is applied as each component is visited, never blindly removed before traversal. Moving above root stays at root.
- Empty path strings are invalid. Missing intermediate nodes raise `NodeNotFoundError`; traversing through a file raises `NotDirectoryError`. A trailing slash requires a directory. File creation paths cannot have a trailing slash.
- `mkdir(path)` creates one final directory and requires its parent. `mkdir(path, parents=True)` creates missing directories along the sequential path. Existing final targets raise `AlreadyExistsError`.
- `move(source, destination_directory)` moves the source beneath an existing directory, retaining the source name. A collision fails. It never implicitly overwrites or renames.
- `copy(source, destination_directory, new_name=None)` deep-copies beneath that directory. The default name is `<source-name>_copy`. Copying into the source subtree is rejected.
- Directory listings and traversal are deterministic lexicographic pre-order / breadth-first order. Storage capacity counts file-content bytes only, not metadata or Python object overhead.
- `pwd` is shared by callers of a single `InMemoryFileSystem` object. It stores a directory node reference. Rename/move of it or its ancestors changes the resulting `pwd`; removing it or an ancestor is forbidden.

## 3. Functional and Nonfunctional Design Derivation

The naive implementation is a flat `dict[path, content]`. It is easy to write, but rename/move requires rewriting every descendant path, parent/child relationships are implicit, recursive directory deletion is error-prone, and path prefixes can confuse siblings such as `/a` and `/ab`.

The tree design follows these steps:

1. Create one root `Directory` with no parent.
2. Store each child in a parent's name-to-node dictionary.
3. Give each non-root node exactly one parent reference. Derive paths dynamically from parent pointers.
4. Share only appropriate common state through `FileSystemNode`. Keep file bytes on `File`; child mappings and traversal stay on `Directory`.
5. Resolve one path component at a time from root or the current-directory reference.
6. Validate a complete mutation and any quota delta before publishing its structure/content change.
7. Use one reentrant lock for public operations. Do not call the full invariant checker during normal operations.

The implementation favors correctness and clear tree semantics over parallel write throughput. It does not model POSIX permissions, links, file handles, disk allocation or crash durability.

## 4. Tree Representation and Composite Pattern

The tree is a rooted N-ary tree. The root has no parent. A directory is an internal node and may have children. A file is a leaf. Ancestors are parent-chain nodes; descendants are nodes reached below a node; the subtree includes that node and its descendants. Depth is the number of edges from root. Height is the largest descendant depth. Directory traversal is iterative to avoid Python's recursion limit.

```mermaid
flowchart TD
  Root[/ root /] --> Home[home/]
  Root --> Tmp[tmp/]
  Home --> Sneha[sneha/]
  Sneha --> Projects[projects/]
  Projects --> File[medmatch.py]
```

```mermaid
classDiagram
  class FileSystemNode {
    <<component>>
    -name
    -parent
    -created_at
    -modified_at
    +absolute_path
    +size_bytes
    +metadata()
  }
  class File {
    <<leaf>>
    -content: bytes
    +read_bytes()
    +read_text(encoding)
  }
  class Directory {
    <<composite>>
    -children: dict[name, node]
    +child(name)
    +list_children()
    +walk_depth_first()
    +walk_breadth_first()
    +size_bytes
  }
  class InMemoryFileSystem {
    -root
    -cwd
    -lock
    -storage
    +resolve(path)
    +mkdir(path, parents)
    +create_file(path, content)
    +move(source, destination)
    +copy(source, destination, new_name)
    +check_invariants()
  }
  FileSystemNode <|-- File
  FileSystemNode <|-- Directory
  Directory o-- FileSystemNode : named children
  InMemoryFileSystem *-- Directory : root
```

The common abstraction supports name, parent, timestamps, node type, path and size. File and directory responsibilities differ, so the interface is **safe**, not fully transparent: code must ask for a directory before listing it, and files expose content operations. This avoids meaningless child operations on files. `_children` is private; `children` returns a read-only mapping snapshot.

## 5. System Architecture and Data Structure Choices

```mermaid
flowchart LR
  Caller --> FS[InMemoryFileSystem]
  FS --> Resolver[Sequential POSIX-like resolver]
  FS --> RootTree[Rooted node tree]
  RootTree --> Dir[Directory: name to node dict]
  RootTree --> Leaf[File: immutable byte snapshots]
  FS --> Quota[StorageManager]
  FS --> Lock[One RLock]
  FS --> Clock[Injected clock]
```

Dictionary child storage gives average `O(1)` child lookup and insertion, subject to hash-table assumptions. A list uses `O(K)` lookup but naturally preserves insertion order. A trie shares path prefixes but uses character nodes and is not needed when each directory already indexes names. A flat path map offers fast exact path lookup but makes parent changes and subtree moves costly. Parent-pointer trees make current-working-directory ancestry checks, rename and cycle prevention simple; descendants do not need cached paths.

The root is one object and the current directory is a reference to a directory node, not a stored string. The file system object owns one coarse lock, the quota counter, and all public operations.

## 6. Class-by-Class and Method-by-Method Explanation

- `FileSystemNode`: component base for validated names, parent pointer, injected clock, timestamps, dynamic absolute path, node type and metadata snapshot. Its iterative parent walk computes path without recursion.
- `File`: leaf with immutable `bytes` values. `read_bytes` returns a bytes value; `read_text` decodes with a selected encoding. Internal `_write` and `_append` replace content and timestamp.
- `Directory`: composite with private `dict[str, FileSystemNode]`. `child` looks up a name, `list_children` sorts, `walk_depth_first` uses a stack, `walk_breadth_first` uses a queue/index, `size_bytes` iteratively sums descendants. `_attach`/`_detach` are internal mutation helpers intended under the owning file-system lock.
- `FileMetadata`: frozen snapshot with name, node type, create/modify time, size and absolute path.
- `StorageManager`: optional nonnegative capacity, used count and remaining count. `ensure_delta` validates before mutation; `apply_delta` commits a known-safe byte delta. Accounting excludes metadata overhead.
- `InMemoryFileSystem.__init__`: creates exactly one root, cwd reference, lock and quota manager. A clock can be injected.
- `pwd`, `cd`: return or change cwd under the lock; `cd` accepts only a directory.
- `exists`, `is_file`, `is_directory`, `resolve`: resolve from root for absolute paths or cwd for relative paths. `exists` suppresses only missing-node errors.
- `_parse`, `_resolve`: validate path text, then process each component sequentially. Empty/repeated separators and `.` are skipped; `..` moves through the current parent and clamps at root. A non-directory intermediate node fails immediately.
- `mkdir`: plans missing directories, validates the complete path and attaches the chain under the lock. `parents=False` requires all intermediate directories. `parents=True` supports recursive creation.
- `_resolve_parent`, `create_file`: find a valid containing directory, reject collision, reserve quota, then attach one file. Initial text is UTF-8.
- `read_file`, `read_bytes`: validate file type and return decoded or byte data. Invalid UTF-8 raises Python's `UnicodeDecodeError`.
- `write_file`, `append_file`: encode/convert before the lock, compute byte delta, check capacity, atomically replace/append and update accounting.
- `list_directory`: return sorted immutable metadata snapshots of immediate children.
- `remove_file`, `remove_directory`: unlink under lock and release content bytes. Recursive directory deletion counts the subtree first. Root and cwd ancestry cannot be deleted.
- `rename`: validates the new name and collision before changing parent map and node name. Descendant paths update automatically through parent pointers.
- `move`: validates source, destination type, collision and destination ancestry before unlink/attach. Directory moves preserve descendant identities and detect cycles by walking destination ancestors.
- `copy`, `_clone`: check destination, cycle and storage before attachment. Iteratively deep-copy nodes and bytes so copied state is independent. Clone nodes receive fresh timestamps.
- `search`: deterministic DFS by default, optional BFS, exact name, prefix and file-extension filters.
- `render_tree`: deterministic iterative ASCII tree rendering, portable across terminal encodings.
- `check_invariants`: separate debug audit for root, parent links, unique identity/reachability, keys, valid names, capacity, cwd and byte-count consistency.
- `FileSystemError` subclasses: express malformed paths, absent nodes, collisions, wrong node types, nonempty directories, quota, root and cwd protection.

## 7. Path Resolution and Path Normalization

```mermaid
flowchart TD
  A[Path string] --> B{Valid nonempty POSIX path?}
  B -->|no| X[InvalidPathError]
  B -->|yes| C{Starts with /?}
  C -->|yes| R[Start at root]
  C -->|no| W[Start at cwd reference]
  R --> P[Process components in order]
  W --> P
  P --> D{component}
  D -->|empty or .| P
  D -->|..| U[Move to parent, clamp at root]
  D -->|name| L[Directory child lookup]
  L -->|missing| M[NodeNotFoundError]
  L -->|file before end| N[NotDirectoryError]
  L -->|valid| P
  U --> P
  P --> Z[Return node; enforce trailing slash directory rule]
```

Path components are resolved **sequentially**, not normalized lexically first. Thus `/missing/../present` still fails at `missing`; silently removing `missing/..` could bypass the fact that the intermediate entry does not exist. This is also important in real filesystems with symbolic links, where lexical simplification can change the target.

`/`, `/home//sneha/`, `./projects`, `../documents` are supported. Backslash is rejected regardless of host OS. Empty string and NUL are invalid. Above-root `..` stays at `/`. File paths ending in slash fail. Names are case-sensitive. A file cannot be used as an intermediate directory. `mkdir` accepts a trailing slash because its target is a directory. `cd` updates the reference; if cwd or an ancestor is renamed or moved, its computed path changes and remains valid. Removal of cwd or any ancestor is rejected until `cd` moves elsewhere.

## 8. File Operations and Content Semantics

Content is stored as `bytes`. String inputs are encoded as UTF-8. `create_file(path)` creates a zero-byte file; `write_file` replaces it; `append_file` extends it. `read_bytes` avoids decoding. `read_file` decodes using UTF-8 by default and exposes decoding errors instead of corrupting bytes. There is no host disk I/O.

For ASCII `"cat"`, `len(text) == len(text.encode("utf-8")) == 3`. For `"é🙂"`, Python character count is 2 but UTF-8 byte count is 6. Empty content uses zero bytes. Binary `b"\xff\x00"` uses two bytes and is not valid UTF-8 by default.

```mermaid
sequenceDiagram
  participant C as Caller
  participant FS as InMemoryFileSystem
  participant D as Parent Directory
  participant Q as StorageManager
  C->>FS: create_file(path, content)
  FS->>FS: Resolve and validate parent/name
  FS->>Q: ensure_delta(byte_count)
  Q-->>FS: quota available
  FS->>D: attach File
  FS->>Q: apply_delta(byte_count)
  FS-->>C: File reference
```

Writes use delta `new_byte_count - old_byte_count`; appends use appended byte count. Overwrite can lower used storage. Content is copied/encoded before entering the critical section, and only committed after quota validation.

## 9. Directory Operations, Rename and Move

Directory children are keyed by names. Duplicate file/file or file/directory names are rejected uniformly. Listing sorts lexicographically for repeatable output. Sorting K children costs `O(K log K)` versus insertion-order `O(K)` listing; dictionary lookup remains average `O(1)`.

```mermaid
sequenceDiagram
  participant C as Caller
  participant FS as FileSystem
  participant Old as Old Parent
  participant New as Destination Directory
  C->>FS: move(source, destination)
  FS->>FS: Resolve and validate source/destination
  FS->>FS: Walk destination ancestors for cycle
  FS->>FS: Check collision
  FS->>Old: detach source
  FS->>New: attach same node reference
  FS->>FS: Update parent pointers and timestamps
  FS-->>C: moved node
```

Cycle prevention walks up from the destination. If the source directory appears in that parent chain, destination is the source or its descendant. This costs `O(H)`, compared with traversing the source subtree in `O(S)`. Cached ancestry can accelerate checks but complicates updates after moves.

```mermaid
flowchart TD
  M[Move source into destination] --> A[Start at destination directory]
  A --> B{Current ancestor is source?}
  B -->|yes| X[Reject cycle before mutation]
  B -->|no and parent exists| C[Move to parent]
  C --> B
  B -->|no and root reached| V[Validate collision and commit move]
```

All normal validation occurs before structural mutation. Move preserves descendants and storage count. Rename only changes the containing dictionary key and node name; dynamic paths of descendants follow parent links. Root cannot be moved or renamed. Nonrecursive deletion requires an empty directory; recursive deletion removes precisely that subtree, never unrelated siblings.

## 10. Copying, Deletion and Object Identity

```mermaid
flowchart TD
  S[Resolve source] --> D[Resolve destination directory]
  D --> C{Directory into its own descendant?}
  C -->|yes| E[Reject]
  C -->|no| N[Select destination name]
  N --> X{Collision?}
  X -->|yes| E
  X -->|no| Q[Count source file bytes]
  Q --> K[Check quota]
  K -->|no room| E
  K -->|room| B[Build detached iterative deep clone]
  B --> A[Attach one completed clone]
  A --> U[Commit storage delta]
```

Shallow copying would share child objects and parent pointers, violating the one-parent tree invariant. Deep copy allocates new node identities and independent byte contents. Copy-on-write and structural sharing can reduce duplication but need immutable persistent nodes or reference-counted storage; they are not implemented. Copy failure before attachment leaves the visible tree and quota unchanged. Recursive deletion computes subtree byte size, removes the directory entry and subtracts exactly those bytes.

## 11. Metadata, Time and Storage Capacity

`FileMetadata` exposes name, type, creation time, modification time, content size and current absolute path. Clock injection makes tests deterministic. File write/append updates file modification time. Child insertion/removal updates the containing directory. Rename/move updates node and affected parents. Copies get fresh creation/modification values. Reads do not update access time. There is no ctime, permission, ownership or full POSIX timestamp model.

Invariant: `used_bytes == sum(file.size_bytes for every reachable file)`. Remaining capacity is `capacity - used`; with no capacity it is `None`. Empty files reserve zero content bytes. Rename/move do not change storage. Copy adds content bytes. Deletion frees them. Quota is checked before change. Logical file size means bytes in content. Real allocated blocks can exceed logical size due to block rounding, sparse extents, compression, metadata and copy-on-write; these are absent here.

```mermaid
flowchart LR
  Write[Write or append] --> Delta[Calculate byte delta]
  Delta --> Check{Used + delta <= capacity?}
  Check -->|no| Reject[Raise; preserve old content/accounting]
  Check -->|yes| Commit[Change bytes under FS lock]
  Commit --> Counter[Apply same storage delta]
```

## 12. Traversal, Search and Tree Rendering

DFS uses an explicit stack and deterministic sorted child order. BFS uses a queue represented by a list plus advancing index. Recursive traversal is concise but can hit Python's recursion depth on very deep trees, so the implementation's traversal, size, clone and render operations are iterative. Search supports exact name, prefix and extension filters. Extension filtering applies only to files. Tree rendering is a deterministic pre-order ASCII snapshot.

## 13. Concurrency and Structural Invariants

One `RLock` protects every public file-system operation and the quota/cwd state. This coarse critical section makes check-and-mutate atomic: no reader through the public API observes a half-attached subtree, half-moved node or mismatched quota. The full debug invariant checker is intentionally separate and is not called inside every operation.

Concurrent behavior tested with real threads, `Barrier` and no sleeps:

1. Eight creators racing for the same file yield one success and seven collisions.
2. Twelve appends retain every complete tagged chunk.
3. Two 60-byte creations competing for 100 bytes yield one success, one quota failure and exactly 60 used bytes.
4. Two same-named files racing to one directory yield one move and one collision.
5. A reader concurrent with whole-file replacements sees only complete old/new byte snapshots.
6. Delete racing append yields a valid serialization: either append then deletion or deletion then missing-file error.

```mermaid
sequenceDiagram
  participant T1 as Thread A
  participant L as File-system RLock
  participant T2 as Thread B
  T1->>L: acquire
  T1->>L: resolve + validate + mutate + quota update
  T2->>L: wait
  T1->>L: release
  T2->>L: acquire and observe committed state
```

The lock is process-local. It does not coordinate multiple processes or hosts, and public node references expose some read-only state outside service locking. Finer-grained per-directory/per-file locks, reader-writer locks, hierarchical locking or optimistic versions can improve throughput, but require a consistent lock order and atomic multi-node quota updates. None are implemented.

Structural invariants checked by `check_invariants()` include one empty-named root with no parent, each reachable non-root exactly one parent matching its child entry, no duplicate object identity/cycle, child key equals name, valid node names, files have no children, cwd is reachable, content-byte sum matches quota use and capacity is not exceeded.

## 14. Mandatory Dry Runs (1–5)

Each run assumes an empty in-memory instance unless stated otherwise.

**1. Root initialization.** Initial state: no nodes. Input: construct the file system. Steps: construct one empty-name Directory, no parent; set cwd to it; storage used 0. Final output: `pwd() == "/"`, `ls("/") == ()`, root metadata path `/`. Invariants: one root, no parent, cwd reachable.

**2. Nested directories.** Input: `mkdir("/home/sneha/projects", parents=True)`. Steps: resolve root; plan `home`, `sneha`, `projects`; attach in order, parent links root→home→sneha→projects. Output path `/home/sneha/projects`. Invariants: unique names, each parent pointer agrees, size remains 0.

**3. Create file.** Initial: `/home/sneha/projects` exists. Input: `create_file("/home/sneha/projects/medmatch.py")`. Steps: resolve parent sequentially, verify final name absent, reserve zero bytes, attach leaf. Output: empty File, size 0. Invariant: file has parent and no children.

**4. Write content.** Input: write `"abc"`. Steps: UTF-8 encode to three bytes, delta `3-0=3`, quota check, replace content and increment used. Output read text `abc`, used 3. Invariant: tree file-byte sum equals 3.

**5. Append.** Initial content `abc`, used 3. Input append `"de"`; UTF-8 bytes=2, check quota, concatenate under lock. Output `abcde`, size and used 5. Invariant: no lost update.

## 15. Mandatory Dry Runs (6–10)

**6. Unicode.** Input write `"é🙂"`. Python character count is 2; UTF-8 representation is `c3 a9 f0 9f 99 82`, six bytes. Output file size/used increases by 6, not 2. Invariant: accounting uses encoded bytes.

**7. Deterministic listing.** Input create `/d/z`, `/d/a`, `/d/m`. Internal dictionary insertion order follows creation, but `list_directory("/d")` sorts names and returns `a,m,z`. Output is stable across identical trees. Invariant: list is a snapshot and cannot mutate the private map.

**8. Relative resolution.** Input create `/home/sneha/projects`, then `cd("/home/sneha")`; `resolve("./projects")`. Steps begin from cwd reference, skip `.`, lookup `projects`. Output path `/home/sneha/projects`; `pwd` remains `/home/sneha`. Invariant cwd is a reachable Directory.

**9. Sequential normalization.** `/home//sneha/./projects/../documents/` processes `home`, `sneha`, `.`, `projects`, `..`, `documents`. It resolves to `/home/sneha/documents`. `/missing/../documents` fails at missing rather than erasing it lexically. Invariant no traversal bypasses absent components.

**10. Duplicate creation.** Initial `/a` is a file. Input `mkdir("/a")`. The final child key already exists, so `AlreadyExistsError` occurs before mutation. Output tree and storage unchanged. Invariant no file/directory name collision.

## 16. Mandatory Dry Runs (11–15)

**11. Rename file.** Initial `/docs/old.txt` exists. Input rename to `new.txt`. Validate name and absence, remove old key, update node name, insert new key, touch node/parent. Output `/docs/new.txt`; storage unchanged. Invariant key matches name.

**12. Move subtree.** Initial `/src/tree/sub/file` exists and `/archive` exists. Input `move("/src/tree", "/archive")`. Validate no collision/cycle, detach from `/src`, attach same object under `/archive`. Output descendant path `/archive/tree/sub/file`; identity and bytes preserved. Invariant single parent.

**13. Cycle prevention.** Initial `/a/b/c`. Input move `/a` to `/a/b/c`. Walk destination parents `c→b→a`; encounter source `a`, reject before detach. Output original tree unchanged. Invariant acyclic.

**14. File copy.** Initial `/source` has bytes `abc`. Input copy into `/` as `copy`. Quota adds 3, a new File receives bytes, parent is root. Write `xyz` to copy. Output original remains `abc`. Invariant independent object/content state and used 6 bytes.

**15. Recursive copy.** Initial `/tree/sub/item` contains `old`. Input deep copy `/tree` to `/tree_copy`. Preflight all bytes, iteratively allocate each directory/file and parent link, attach clone once. Output descendant paths begin `/tree_copy`; IDs differ. Changing cloned item does not change original. Invariant tree has one parent per clone.

## 17. Mandatory Dry Runs (16–20)

```mermaid
flowchart TD
  R[remove_directory(path)] --> V[Resolve directory and protect root/cwd]
  V --> E{Empty?}
  E -->|yes| U[Unlink directory]
  E -->|no, recursive false| X[Raise without change]
  E -->|no, recursive true| S[Count subtree file bytes]
  S --> D[Unlink whole subtree]
  D --> Q[Release exact byte count]
  U --> T[Touch parent metadata]
  Q --> T
```

**16. Nonempty delete.** Initial `/d/f`. Input nonrecursive remove `/d`. Detect child and raise `DirectoryNotEmptyError` before unlink. Output unchanged. Invariant no accidental data loss.

**17. Recursive delete.** Initial `/d/a` (3 bytes) and `/d/sub/b` (5 bytes), used 8. Input recursive remove `/d`. Compute subtree size 8, unlink `/d`, subtract 8. Output `/d` absent and used 0. Invariant remaining tree accounting still sums correctly.

**18. Capacity rejection.** Capacity 5; `/f` contains `12345`. Input append `!` or copy `/f`. Delta would exceed capacity; raise before modifying bytes or destination. Output content still `12345`, used 5, no partial copy. Invariant capacity and content preserved.

**19. DFS versus BFS.** Initial `/d/a/sub.txt`, `/d/b.txt`. Sorted DFS explores directory `a` fully before sibling `b`, so exact `.txt` result is `sub.txt,b.txt`. BFS sees siblings first and returns `b.txt,sub.txt`. Invariant both orders deterministic and visit each descendant once.

**20. Concurrent mutations.** Capacity 100, two threads each create a 60-byte file after a Barrier. First lock holder checks 60 and commits. Second then observes used 60 and fails its 60-byte delta. Output one complete file, used 60, one capacity exception. Invariant no overcommit or partial file.

## 18. Algorithmic Complexity

Let `D` be path components, `H` tree height, `N` total nodes, `K` one directory's child count, `S` subtree nodes, and `B` content bytes. Dictionary costs below are average-case; pathological hash collisions can make an individual lookup `O(K)`/`O(N)`.

| Operation | Time | Extra space / notes |
|---|---:|---|
| Child lookup | average `O(1)`, worst `O(K)` | `O(1)` |
| Absolute/relative path resolution | average `O(D)`, worst `O(DK)` | `O(D)` split components |
| File creation | `O(D+B)` conversion plus lookup | `O(B)` content |
| Directory creation | `O(D)` average, plus created nodes | `O(D)` plan |
| Recursive mkdir | `O(D)` average, worst hash caveat | `O(D)` |
| Byte read | `O(1)` immutable bytes reference here; text decoding `O(B)` | decoded text `O(B)` |
| File write | `O(B_new)` conversion/storage operation | `O(B_new)` input representation |
| File append | `O(B_old+B_new)` due to immutable bytes concatenation | `O(B_old+B_new)` transient |
| Directory listing | `O(K log K)` sorted; unsorted dict iteration `O(K)` | `O(K)` snapshot |
| File deletion | `O(D)` resolve + average `O(1)` unlink | `O(1)` |
| Empty directory delete | `O(D)` resolve and checks | `O(1)` |
| Recursive delete | `O(D+S)` to resolve/count subtree | iterative traversal stack up to `O(S)` |
| Rename | `O(D)` resolve + average `O(1)` key changes | `O(1)` |
| Move | `O(D+H)` resolution and ancestor check + average map writes | `O(1)` |
| Cycle detection | `O(H)` parent walk | `O(1)` |
| File copy | `O(D+B)` | `O(B)` copied content |
| Recursive directory copy | `O(D+S log K_max+B)` due to sorted child traversal | `O(S+B)` detached clone |
| Filename search | `O(N)` traversal plus path metadata costs | `O(N)` worst-case result/queue |
| Directory size | `O(S)` nodes | `O(S)` worst-case stack |
| Tree rendering | `O(N)` emitted names (plus sorting per directory) | `O(N)` lines/stack |
| Metadata lookup | `O(D)` resolve; directory size adds `O(S)` | `O(1)` snapshot beyond string |
| Storage update | `O(1)` after content conversion | `O(1)` counters |
| Invariant check | `O(NH+B_accounting)` including path re-resolution; sums file lengths | `O(N)` visited/stack |

Processing, encoding, decoding, append and deep copy depend on content size. Not all file operations are constant time. Resolving a complete path is not constant time even though one dictionary child lookup is average `O(1)`.

## 19. OOP, SOLID and Design Patterns

**OOP:** encapsulation keeps child map private and centralizes mutation under the file-system lock. Abstraction exposes node metadata and subtype-specific capabilities. Inheritance shares appropriate node data. Composition builds directories from nodes. Polymorphism is used for node type and size behavior, not to force files to pretend to be directories.

- **Composite (implemented):** a Directory contains components and a File is a leaf. Common metadata/path/size lets callers handle node references uniformly while the safe interface preserves subtype distinctions.
- **Iterator (implemented in spirit):** DFS/BFS generators yield nodes in stable order.
- **Visitor (not implemented):** useful if many independent operations need per-node dispatch; current few operations fit clear node/service APIs.
- **Command (conceptual):** could record reversible mutations for undo/redo, but storage and timestamps complicate rollback.
- **Strategy (conceptual extension):** swap quota/storage accounting or ordering policies; a single byte quota does not justify a hierarchy here.
- **Factory (not needed):** File and Directory construction is simple and centralized in the service.
- **Proxy/Decorator (conceptual):** wrap nodes for access control, encryption or compression; none exists in this educational in-memory tree.

SOLID application: SRP separates file bytes, directory children, storage accounting and orchestration; OCP allows node/policy extensions with care; LSP is limited to common metadata/path behavior rather than unsafe universal child operations; ISP favors safe subtype APIs; DIP can be improved by injecting clock and storage manager (clock is injected; storage manager is currently concrete). Avoid claiming every principle is fully realized in this small model.

## 20. Operating System Connections

A real filesystem adds layers the model omits:

- **Names and metadata:** directory entries map names to inode-like identities. Inodes hold metadata and block references; file descriptors and open-file tables represent opened handles. System calls cross into kernel code. A Virtual File System dispatches operations to mounted filesystem implementations.
- **Permissions and identity:** ownership, groups, mode bits, ACLs, access control and path traversal protections determine who may observe or mutate nodes. This model has no users or permissions.
- **Storage allocation:** contiguous allocation is simple but fragments; linked allocation chains blocks; indexed allocation uses an index block. Extents represent ranges of blocks. Disk blocks cause internal fragmentation. External fragmentation is available-space layout that impedes large contiguous allocations. Bitmaps track free blocks.
- **Consistency and cache:** journaling/WAL record intended changes before applying them; crash recovery replays or rolls back. Page/buffer caches reduce device access. Memory-mapped files map file pages into virtual memory. This model is volatile RAM with no cache hierarchy, crash recovery or durability.
- **Filesystem families:** FAT uses allocation tables and is simple/portable; NTFS supports richer metadata/security/journaling; ext4 and XFS are journaling Linux filesystems; Btrfs and ZFS add features such as checksums, snapshots and copy-on-write.
- **Storage services:** NFS exposes remote file access; distributed systems such as GFS/HDFS distribute large data and tolerate node failures. Object stores such as S3 address objects by keys and APIs, not a POSIX mutable directory tree. Block storage exposes addressable volumes, while file storage exposes named files/directories.
- **Links and mounts:** hard links provide multiple directory entries to one inode; symbolic links store a path and can create traversal cycles. Mount points attach another filesystem subtree. Neither is implemented.

## 21. Production Architecture and AI/ML Storage Extensions

Production evolution could add persistent inode-like metadata, block/object storage, WAL/journaling, crash recovery, snapshots and copy-on-write; ownership, permissions, ACLs, quotas, encryption at rest and compression; transactional metadata updates; distributed metadata services, replication, locking, backup and restore; audit logs, metrics, tracing and alerting. Local filesystems provide local kernel-managed persistence; network filesystems expose remote file semantics; distributed filesystems partition/replicate metadata and data; object stores scale durable key-value blobs but do not generally provide POSIX rename/locking semantics. Process-local locks do not provide cross-process consistency or durability after crash.

AI/ML systems store datasets, model checkpoints, versioned artifacts, features, embeddings, RAG documents and temporary agent workspaces. Content-addressable storage names blobs by cryptographic digest, enabling deduplication and integrity checks. Dataset caches avoid repeated reads; distributed-training checkpoints coordinate many workers. Object-store keys are opaque object identifiers; filesystem paths describe hierarchical names; database IDs identify records. An in-memory tree alone is not a secure sandbox: code sharing the process can access objects, Python runtime isolation is absent, and no OS permissions/syscalls/network/memory boundaries are enforced. Production sandboxes need OS/container/VM isolation and strict mount, syscall and resource policies.

## 22. Verification, Limitations and Unsupported Operations

Run in this folder:

```powershell
python main.py
python -m unittest discover -s tests -v
python -m compileall -q .
```

Tests cover paths, tree links, type errors, binary/UTF-8 content, metadata clocks, operations, copy independence, cycle protection, storage quotas, tree rendering, deterministic search, real-thread races, invariant checks and 2,000 seeded operations versus a separate flat string-path model. The reference model does not reuse the production resolver or mutation logic.

Limitations: one in-memory instance is volatile; no actual OS I/O, symlinks, hard links, permissions, ownership, open handles, partial I/O, sparse files, block allocation, journaling, crash recovery, persistence, replication, distributed lock, per-user cwd, links, file descriptors or transactional multi-process API. Metadata overhead is not charged. Tree operations are protected by one lock, which can serialize long copies and searches. Exposed node references should not be treated as a secure or durable API. These are deliberate learning boundaries, not claims of operating-system compatibility.

## 23. Interview Questions and Answers (1–100)

### Fundamentals and Paths

1. **What is a filesystem?** A system that names, organizes, stores and retrieves data, often through files and directories.
2. **Why use a hierarchy?** It groups related entries and makes names contextual, avoiding one global flat namespace.
3. **What is the root?** The unique top directory from which absolute paths begin; this model names it `/` and gives it no parent.
4. **Absolute versus relative path?** Absolute starts at root; relative starts at a process/session working directory. Here cwd is per filesystem instance.
5. **What does `.` mean?** The current directory in path traversal; it does not create a child named dot.
6. **What does `..` mean?** The parent directory. Above root this implementation remains at root.
7. **Why process components sequentially?** Missing or non-directory intermediate components must fail. Lexically deleting `x/..` could hide that `x` is absent.
8. **What does repeated slash mean here?** Empty separators are ignored, so `/a//b` resolves like `/a/b`.
9. **Why reject backslashes?** To keep POSIX semantics identical on Windows and Linux rather than host-dependent interpretation.
10. **Why reject NUL?** It is not a valid path/name character for this model and can cause truncation ambiguity in lower-level APIs.
11. **Are names case-sensitive?** Yes. Dictionary keys use exact Python string equality; `/Data` and `/data` differ.
12. **What if a path ends in slash?** It must resolve to a Directory. File-path creation also rejects a trailing slash.
13. **What is a cwd?** The base directory for relative paths. Storing a node reference keeps it valid across renames/moves.
14. **Why prevent deleting cwd ancestors?** Otherwise the current-directory reference would become unreachable or stale.
15. **What happens if cwd ancestor is renamed?** Its node identity remains; dynamic parent-based path computation returns the new path.
16. **What is path traversal vulnerability?** An attacker uses crafted paths such as `../` to escape an authorized root. This model has no access-control root boundary.
17. **Why is lexical normalization unsafe with symlinks?** Symlink resolution changes which directory `..` refers to, so string simplification can change target semantics.
18. **What is tree depth?** Number of parent-child edges from root to node.
19. **What is tree height?** Maximum number of edges from a node to a descendant leaf.
20. **What is a leaf?** A node with no children; File is always a leaf in this model.

### Data Structures and Patterns

21. **Why use an N-ary tree?** A directory can have any number of named child entries.
22. **Why dictionary children?** Name lookup and collision checking are average `O(1)` under normal hash distribution.
23. **What is dictionary worst-case lookup?** It can degrade toward linear in bucket count under pathological collisions.
24. **Why not store children in a list?** Name lookup/collision checks cost `O(K)`, though list order is naturally stable.
25. **When is a trie useful?** Prefix-heavy key lookup can share path prefixes, though it uses character-level nodes.
26. **Why not only a flat path dictionary?** Subtree renames/moves require rewriting descendant path keys and maintaining hierarchy separately.
27. **What do parent pointers enable?** Dynamic absolute paths, upward traversal, cwd ancestry checks and `O(H)` move-cycle checks.
28. **What is Composite?** A pattern that lets a client treat individual leaves and containers through a shared component abstraction.
29. **Why choose a safe Composite interface?** A file should not expose meaningless add-child operations; directories and files keep subtype behavior explicit.
30. **What is the root of the hierarchy?** The single Directory object held by InMemoryFileSystem; no ordinary operation may replace it.
31. **What is an Iterator pattern?** An object/generator that yields collection elements without exposing traversal implementation.
32. **How does this use Iterator?** DFS and BFS generators yield descendants in deterministic order.
33. **When use Visitor?** When many external operations need type-specific behavior across a stable node hierarchy.
34. **What does Command add?** Encapsulated operations that can be queued or reversed; undo needs careful inverse metadata/storage state.
35. **What is a Strategy?** An interchangeable policy object, such as alternative quota or ordering logic.
36. **What is a Factory?** Centralized construction logic for node variants; the current two simple constructors do not require one.
37. **What is a Proxy?** A stand-in controlling access or loading; useful for permission checks or lazy remote nodes.
38. **What is a Decorator?** A wrapper adding behavior such as compression/encryption while preserving an interface.
39. **How does encapsulation appear here?** `_children` is private and structural changes are intended to occur through locked file-system methods.
40. **Is the class hierarchy fully Liskov substitutable?** Only for common node operations; file and directory capabilities intentionally differ under a safe Composite.

### File Content and Metadata

41. **Why store bytes?** Filesystem content is arbitrary binary data; text is one interpretation layered over bytes.
42. **Why encode text as UTF-8?** It is an explicit, portable encoding for string convenience methods.
43. **Why does Unicode size differ from `len(text)`?** Python counts Unicode code points; UTF-8 uses variable-length bytes per code point.
44. **What happens reading invalid UTF-8 as text?** `UnicodeDecodeError` is raised; `read_bytes` remains available.
45. **What is logical file size?** Number of content bytes, which is exactly what this quota tracks.
46. **What is allocated size?** Device blocks actually reserved; it may exceed logical bytes due to block granularity and metadata.
47. **What is creation time?** When this in-memory node was constructed; copies receive new creation timestamps.
48. **What is modification time here?** Last content change for files or direct child-map change for directories, plus rename/move node updates.
49. **What is access time?** Last read timestamp. It is not recorded here.
50. **What is ctime?** POSIX metadata-change time, not necessarily creation time. This model does not implement it.
51. **Why inject a clock?** Deterministic tests can assert timestamp changes without sleeping or depending on wall-clock timing.
52. **What is an inode?** A POSIX-like metadata object identified independently from a path; directory entries map names to inode identities.
53. **What is a directory entry?** A name-to-object/inode association in one directory.
54. **What is a file descriptor?** A process-level handle to an opened kernel object; this model has node references, not descriptors.
55. **What is an open-file table?** Kernel/process structures tracking opened files, offsets and modes; absent in this model.
56. **What is a system call?** A controlled transition from application code into kernel services for operations such as `open` or `read`.
57. **What is a VFS?** A kernel abstraction routing common filesystem operations to mounted filesystem drivers.
58. **What is mounting?** Attaching another filesystem namespace at a directory mount point.
59. **Hard link versus symbolic link?** A hard link is another name for the same inode; a symlink stores a path target. Neither is supported.
60. **Why are symlinks tricky?** They affect traversal, cycles, permissions and the meaning of `..`.

### Storage, Caching and Durability

61. **What is contiguous allocation?** File blocks occupy adjacent locations; sequential access is efficient but growth/fragmentation can be hard.
62. **What is linked allocation?** Blocks point to the next block; growth is easy but random access and pointer reliability suffer.
63. **What is indexed allocation?** An index maps file offsets to blocks; it supports random access with index overhead.
64. **What is an extent?** A contiguous range of blocks represented as one allocation descriptor.
65. **What is internal fragmentation?** Unused space inside allocated blocks, such as a partially filled final block.
66. **What is external fragmentation?** Free space split into noncontiguous regions that impedes large contiguous allocation.
67. **What is a free-space bitmap?** One bit or bit group records whether each allocation unit is free.
68. **What is journaling?** Recording operations/metadata before applying them to help recover after crashes.
69. **What is write-ahead logging?** Log the intended change durably before writing the affected data page.
70. **Does this model have crash consistency?** No. All state is volatile and lost with the process.
71. **What is copy-on-write?** Preserve old blocks and write changed data to new blocks, then atomically switch references.
72. **What is a snapshot?** A point-in-time view of data, often implemented with copy-on-write or versioned metadata.
73. **What is a page cache?** Memory caching of file-backed pages to reduce storage-device operations.
74. **What is a buffer cache?** Cache of disk blocks/metadata buffers, historically distinct though implementations often unify it.
75. **What is memory mapping?** Mapping file contents into virtual address space so loads/stores access file-backed pages.
76. **How does virtual memory relate to files?** File mappings can back virtual pages; anonymous pages have no file backing.
77. **What is file caching?** Retaining frequently used content or metadata in memory to avoid slower storage access.
78. **What is FAT?** A filesystem using a file allocation table to track block chains; widely compatible and relatively simple.
79. **What does NTFS provide?** A Windows filesystem with rich metadata, security controls and journaling features.
80. **What are ext4 and XFS?** Mature Linux filesystems with journaling and high-performance allocation/features.
81. **What distinguish Btrfs/ZFS?** They use copy-on-write designs and offer capabilities such as checksums, snapshots and pooled storage.
82. **What is NFS?** A network protocol/filesystem service that provides remote file access semantics.
83. **What is HDFS?** A distributed filesystem designed for large data sets and throughput across clusters.
84. **What is GFS?** Google's distributed filesystem design for large files and fault-tolerant cluster storage.
85. **Object versus file storage?** Object storage addresses blobs by keys and APIs; file storage exposes directories and path operations.
86. **What is block storage?** Raw addressable volumes where a filesystem or database can manage blocks.
87. **Why is S3 not a POSIX filesystem?** Keys can resemble paths, but rename, locking and directory semantics are generally different.
88. **What is replication?** Maintaining copies of data on multiple nodes for availability or read scaling.
89. **What is distributed metadata management?** Coordinating namespace and object metadata across servers/partitions.
90. **Why is an in-memory tree not durable?** Process memory is lost on crash/restart unless state is persisted and recovered.

### Algorithms, Safety and Concurrency

91. **What is DFS?** Explore a branch deeply before siblings, often with stack or recursion.
92. **What is BFS?** Visit nodes by increasing distance from the starting node using a queue.
93. **Why iterative traversal?** It avoids consuming Python call stack for deep trees.
94. **Why can recursion fail?** Python limits call depth; sufficiently deep trees raise `RecursionError`.
95. **How is recursive size computed?** Sum file byte sizes across descendants. It costs `O(S)` for a subtree.
96. **How is tree height different from depth?** Depth is root-to-node distance; height is node-to-farthest-leaf distance.
97. **How detect a move cycle efficiently?** Walk up from destination; if source appears, it would become its own ancestor.
98. **Why not traverse source descendants for cycle detection?** That costs `O(S)` instead of `O(H)` parent steps.
99. **What is a race condition?** Concurrent operations interleave so the result depends on timing without suitable synchronization.
100. **What is a critical section?** A region operating on shared state that must be protected from unsafe concurrent interleaving.

### More Advanced Operating-System and Infrastructure Questions

101. **Why use a mutex?** To make compound reads/checks/writes mutually exclusive and preserve invariants.
102. **Why use a coarse lock first?** It reduces lock-order complexity and makes multi-node operations atomic, at the cost of concurrency.
103. **What is a reader-writer lock?** A lock allowing concurrent readers but exclusive writers; it needs fairness and upgrade rules.
104. **What is hierarchical locking?** Locking tree ancestors/descendants under a defined protocol to permit unrelated branches to proceed concurrently.
105. **What causes deadlock?** Circular wait, hold-and-wait, no preemption and mutual exclusion can combine into a cycle.
106. **How prevent deadlocks?** Use a consistent lock order, minimize nested locks, or use transaction/lock timeout protocols.
107. **What is optimistic concurrency?** Read a version, prepare work, then commit only if version is unchanged; otherwise retry.
108. **What does this lock protect?** Public operations called through the InMemoryFileSystem instance and its internal quota/cwd/tree state.
109. **Does the lock coordinate multiple processes?** No. A threading lock is local to one process.
110. **What is a storage quota?** A limit on storage consumed by a user, tenant or namespace; this sample applies one global content-byte limit.
111. **What is multi-tenant isolation?** Ensuring one tenant cannot read/write another tenant's data or exceed its resources.
112. **Does this tree provide access control?** No users, permissions, ACLs or isolation boundaries are implemented.
113. **How can path traversal escape a sandbox?** Resolve `..` or links outside the authorized root; secure systems anchor resolution and validate every step.
114. **What is observability for a filesystem?** Metrics, logs and traces for latency, errors, capacity, cache behavior and storage health.
115. **What are backup and recovery?** Copying durable data and restoring it after loss/corruption; absent from volatile memory model.
116. **What is a consistency model?** Rules defining when reads observe writes and ordering across concurrent/distributed actors.
117. **How is mutation atomic here?** A process-local lock protects validation and commit; exception paths validate capacity before changing bytes/links.
118. **How might DB persistence help?** Transactions can atomically update directory entries, parent IDs, metadata and quota rows.
119. **Why use content-addressable storage?** A cryptographic digest identifies identical blobs, enabling deduplication and integrity validation.
120. **What is a RAG repository?** A storage/indexing layer for source documents and derived chunks/embeddings used by retrieval-augmented generation.

### AI, ML and Design Follow-Ups

121. **Where store ML datasets?** Often object or distributed storage with manifests, checksums, versions and access policies.
122. **What are model checkpoints?** Saved model/optimizer state used to resume or reproduce training.
123. **Why version model artifacts?** Reproducibility requires immutable artifacts tied to code, data and configuration versions.
124. **What is feature storage?** A system that serves consistent feature values for training and online inference.
125. **How store embeddings?** In vector databases or indexed arrays with metadata and version keys; raw vectors may also be objects.
126. **How does an agent workspace use a filesystem?** It provides temporary files for tools/code, but needs OS-level sandboxing and quota enforcement.
127. **Why is process-local tree not a secure sandbox?** Code in the same process can reach objects or invoke host APIs; no kernel boundary exists.
128. **What is dataset caching?** Retaining hot datasets or blocks closer to compute to reduce repeated remote fetch latency.
129. **How deduplicate artifacts?** Hash content, store one immutable blob per digest, and reference it from multiple manifests.
130. **What is distributed checkpointing?** Coordinating model/shard state across workers so a consistent training point can be restored.
131. **Why are object-store keys not filesystem paths?** They are identifiers in a flat namespace with optional prefixes, not necessarily hierarchical mutable directories.
132. **What is multi-tenant artifact isolation?** Separate namespaces/authorization/quotas, usually enforced in service and storage layers.
133. **How would copy-on-write reduce copy cost?** Share immutable blocks until mutation creates a replacement; needs ref tracking/version semantics.
134. **What if a copy fails for quota?** Validate full subtree byte cost before attachment, leaving tree and accounting unchanged.
135. **What if concurrent directory moves target each other?** The coarse lock serializes them; each subsequent operation revalidates against the newly committed ancestry.
136. **What if current directory is moved?** Its object remains reachable at its new parent, and `pwd()` computes the new path.
137. **What if cwd parent is deleted?** This API rejects deletion until cwd changes outside that subtree.
138. **Why are directory listings sorted?** Deterministic results improve predictable API behavior, tests and rendering, with `O(K log K)` cost.
139. **Why no insertion order contract?** It is not necessary for POSIX-like name semantics and sorting is explicit/reproducible.
140. **How would a Visitor fit?** Implement operations such as disk-usage report or permission audit as visitors dispatched by File/Directory.
141. **Why not cache absolute paths?** Rename/move would require descendant invalidation; deriving from parent pointers keeps one source of truth.
142. **How could cached ancestry help?** It can speed containment checks but needs updates on every subtree move and risks stale data.
143. **What does atomic file replacement mean?** Readers observe either old or new content, not a partial byte sequence; the lock ensures this through public APIs.
144. **Does a successful write survive process crash?** No. Durability requires persistent storage, flush ordering and recovery protocol.
145. **How would journaling be added?** Persist intent/redo records before applying metadata/data, then replay or roll back after crash.
146. **How would quotas become per tenant?** Track ownership and per-tenant byte deltas under transactions, preventing races between concurrent writers.
147. **What is fragmentation?** Allocation layout that wastes space or impairs contiguous I/O; this logical in-memory byte store has no disk blocks.
148. **Why does metadata overhead not count?** The educational quota is explicitly content bytes; real quotas may count blocks, snapshots and metadata.
149. **What is a data durability guarantee?** A promise that acknowledged data survives specified failures; this implementation offers none.
150. **What would you change first for production?** Define an authorization/durability model, use transactional persistent metadata and storage, then test recovery and concurrent multi-process updates.
