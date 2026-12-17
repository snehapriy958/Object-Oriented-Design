"""Demonstrate the in-memory file system without touching host disk."""
from file_system import InMemoryFileSystem, StorageCapacityError


def main() -> None:
    file_system = InMemoryFileSystem(capacity_bytes=128)
    file_system.mkdir("/home/sneha/projects", parents=True)
    file_system.create_file("/home/sneha/projects/medmatch.py")
    file_system.write_file("/home/sneha/projects/medmatch.py", "print('Hello, Sneha!')\n")
    file_system.append_file("/home/sneha/projects/medmatch.py", "# in-memory demo\n")
    print("Working directory:", file_system.pwd())
    print("Tree:\n" + file_system.render_tree())
    print("Contents:", file_system.read_file("/home/sneha/projects/medmatch.py"), end="")
    print(f"Storage: {file_system.used_bytes}/{file_system.capacity_bytes} bytes")
    try:
        file_system.create_file("/home/sneha/projects/too-large.bin", b"x" * 129)
    except StorageCapacityError as error:
        print("Capacity check:", error)
    print("Invariants valid:", file_system.check_invariants())


if __name__ == "__main__":
    main()
