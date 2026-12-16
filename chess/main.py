"""Deterministic console demonstration of an ordinary chess game."""

from chess import Game, GameStatus


def main() -> None:
    game = Game("Asha", "Ben")
    print("Initial position")
    print(game.board.render())
    print(f"Legal white moves: {len(game.legal_moves())}")
    for origin, destination in (("e2", "e4"), ("e7", "e5"), ("g1", "f3"), ("b8", "c6")):
        record = game.play_squares(origin, destination)
        print(f"{record.color.value}: {record.move}; next={game.current_player.value}")
    print(game.board.render())
    print(f"Move records: {len(game.move_history)}; status={game.status.value}")
    if game.status is not GameStatus.IN_PROGRESS:
        raise RuntimeError("Demonstration should remain in progress.")


if __name__ == "__main__":
    main()
