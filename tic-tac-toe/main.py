"""Run a deterministic Tic-Tac-Toe game demonstration."""

from tic_tac_toe import Game, GameStatus


def main() -> None:
    game = Game(board_size=3)
    for row, column in ((0, 0), (1, 0), (0, 1), (1, 1), (0, 2)):
        game.play(row, column)
    print(game.board.render())
    if game.status is GameStatus.X_WON:
        print(f"Winner: {game.winner.name} ({game.winner.symbol.name})")
    print(f"Status: {game.status.value}")


if __name__ == "__main__":
    main()
