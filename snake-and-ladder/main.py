"""Run a deterministic Snake and Ladder simulation and BFS example."""

from collections import deque

from snake_and_ladder import (
    Board, Dice, Game, Ladder, MinimumThrowsSolver, Player, Snake,
)


def main() -> None:
    board = Board(
        final_square=20,
        snakes=[Snake(17, 7)],
        ladders=[Ladder(3, 11), Ladder(6, 15)],
    )
    rolls = deque([3, 4, 6, 5, 6, 6, 6, 4, 1])
    dice = Dice(sides=6, roll_source=rolls.popleft)
    game = Game([Player("P1", "Asha"), Player("P2", "Ravi")], board, dice)

    while game.winner is None:
        turn = game.play_turn()
        print(f"{turn.player_id} rolled {turn.roll}: "
              f"{turn.start_position} -> {turn.final_position}; jumps={turn.jump_path}")
    print(f"Winner: {game.winner.name}")

    minimum = MinimumThrowsSolver.min_throws(board, dice_sides=6)
    print(f"Minimum throws on this board (shortest-path model): {minimum}")


if __name__ == "__main__":
    main()
