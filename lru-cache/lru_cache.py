"""Least Recently Used cache backed by a dict and a manual doubly linked list."""

from __future__ import annotations

from typing import Dict, Optional


class Node:
    """One cache entry or one of the list's sentinel nodes."""

    def __init__(self, key: Optional[int] = None,
                 value: Optional[int] = None) -> None:
        self.key = key
        self.value = value
        self.prev: Optional[Node] = None
        self.next: Optional[Node] = None
        self._owner: Optional[DoublyLinkedList] = None


class DoublyLinkedList:
    """Owns recency order, with MRU at head.next and LRU at tail.prev."""

    def __init__(self) -> None:
        self._head = Node()
        self._tail = Node()
        self._head.next = self._tail
        self._tail.prev = self._head
        self._size = 0

    def add_mru(self, node: Node) -> None:
        """Insert a detached data node immediately after the head sentinel."""
        if node is self._head or node is self._tail:
            raise ValueError("Sentinel nodes cannot be inserted as entries.")
        if node.prev is not None or node.next is not None or node._owner is not None:
            raise ValueError("Node must be detached before insertion.")
        first = self._head.next
        assert first is not None
        node.prev, node.next = self._head, first
        self._head.next = node
        first.prev = node
        node._owner = self
        self._size += 1

    def remove(self, node: Node) -> None:
        """Unlink a data node and leave it detached."""
        if node is self._head or node is self._tail:
            raise ValueError("Sentinel nodes cannot be removed.")
        previous, following = node.prev, node.next
        if previous is None or following is None or node._owner is not self:
            raise ValueError("Node is not linked in this list.")
        previous.next = following
        following.prev = previous
        node.prev = None
        node.next = None
        node._owner = None
        self._size -= 1

    def move_to_mru(self, node: Node) -> None:
        """Move an already linked node to the most-recent position."""
        if node is self._head or node is self._tail:
            raise ValueError("Sentinel nodes cannot be moved.")
        if node is self._head.next:
            return
        self.remove(node)
        self.add_mru(node)

    def pop_lru(self) -> Optional[Node]:
        """Remove and return the least-recent data node, if any."""
        node = self._tail.prev
        if node is self._head:
            return None
        assert node is not None
        self.remove(node)
        return node

    @property
    def size(self) -> int:
        return self._size

    def keys_mru_to_lru(self) -> list[int]:
        """Return a diagnostic ordering snapshot; not used by cache operations."""
        keys: list[int] = []
        current = self._head.next
        while current is not None and current is not self._tail:
            assert current.key is not None
            keys.append(current.key)
            current = current.next
        return keys

    def validate(self) -> bool:
        """Check sentinel endpoints, reciprocal links, and recorded size."""
        if self._head.prev is not None or self._tail.next is not None:
            return False
        if self._head.next is None or self._tail.prev is None:
            return False
        if self._head.next.prev is not self._head or self._tail.prev.next is not self._tail:
            return False
        count = 0
        previous = self._head
        current = self._head.next
        while current is not self._tail:
            if current is None or current.prev is not previous or current.next is None:
                return False
            if current.next.prev is not current:
                return False
            previous, current = current, current.next
            count += 1
        return previous is self._tail.prev and count == self._size


class LRUCache:
    """Fixed-capacity integer cache with O(1) average get and put."""

    def __init__(self, capacity: int) -> None:
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity <= 0:
            raise ValueError("Capacity must be a positive integer.")
        self.capacity = capacity
        self._nodes: Dict[int, Node] = {}
        self._recency = DoublyLinkedList()

    def get(self, key: int) -> int:
        """Return a value and mark its key most recently used, or -1 on a miss."""
        node = self._nodes.get(key)
        if node is None:
            return -1
        self._recency.move_to_mru(node)
        assert node.value is not None
        return node.value

    def put(self, key: int, value: int) -> None:
        """Insert or update a key, evicting the least-recent key if needed."""
        node = self._nodes.get(key)
        if node is not None:
            node.value = value
            self._recency.move_to_mru(node)
            return

        node = Node(key, value)
        self._nodes[key] = node
        self._recency.add_mru(node)
        if len(self._nodes) > self.capacity:
            evicted = self._recency.pop_lru()
            assert evicted is not None and evicted.key is not None
            del self._nodes[evicted.key]

    def validate_invariants(self) -> bool:
        """Run a full diagnostic consistency check; not called by get/put."""
        if len(self._nodes) != self._recency.size or len(self._nodes) > self.capacity:
            return False
        if not self._recency.validate():
            return False
        return all(self._nodes.get(node.key) is node
                   for node in self._iter_nodes())

    def _iter_nodes(self):
        current = self._recency._head.next
        while current is not None and current is not self._recency._tail:
            yield current
            current = current.next
