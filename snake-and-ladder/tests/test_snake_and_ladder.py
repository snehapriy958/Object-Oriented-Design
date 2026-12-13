"""Deterministic tests for game simulation, jump validation and BFS solver."""

import unittest
from collections import deque

from snake_and_ladder import (
    Board, Dice, Game, GameFinishedError, GameStatus,
    InvalidConfigurationError, Ladder, MinimumThrowsSolver, Player, Snake,
)


def fixed_dice(*rolls: int, sides: int = 6) -> Dice:
    values = deque(rolls)
    return Dice(sides=sides, roll_source=values.popleft)


def two_players():
    return [Player("P1", "Player One"), Player("P2", "Player Two")]


class SnakeAndLadderTests(unittest.TestCase):
    def test_dice_boundaries_and_injected_sequence(self):
        die = fixed_dice(1, 6)
        self.assertEqual(die.roll(), 1)
        self.assertEqual(die.roll(), 6)

    def test_dice_configuration_and_source_validation(self):
        for sides in (0, -2, 1.2, True):
            with self.subTest(sides=sides):
                with self.assertRaises(InvalidConfigurationError):
                    Dice(sides=sides)
        with self.assertRaises(InvalidConfigurationError):
            Dice(sides=6, roll_source=lambda: 0).roll()
        with self.assertRaises(InvalidConfigurationError):
            Dice(sides=6, roll_source=lambda: 2, seed=1)

    def test_basic_movement_and_fifo_turn_order(self):
        game = Game(two_players(), Board(final_square=20), fixed_dice(3, 4, 2))
        first = game.play_turn()
        second = game.play_turn()
        third = game.play_turn()
        self.assertEqual((first.player_id, first.final_position), ("P1", 3))
        self.assertEqual((second.player_id, second.final_position), ("P2", 4))
        self.assertEqual(third.player_id, "P1")
        self.assertEqual(game.current_player.player_id, "P2")

    def test_exact_finish_wins_and_overshoot_stays_put(self):
        overshoot = Game(two_players(), Board(final_square=10),
                         fixed_dice(6, 1, 5))
        overshoot.play_turn()  # P1 to 6
        overshoot.play_turn()  # P2 to 1
        result = overshoot.play_turn()  # P1 would reach 11: remains at 6
        self.assertEqual(result.tentative_position, 11)
        self.assertEqual(result.final_position, 6)
        self.assertFalse(result.won)
        self.assertEqual(overshoot.status, GameStatus.IN_PROGRESS)

        exact = Game(two_players(), Board(final_square=10), fixed_dice(6, 1, 4))
        exact.play_turn()
        exact.play_turn()
        result = exact.play_turn()
        self.assertTrue(result.won)
        self.assertEqual(result.final_position, 10)
        self.assertEqual(exact.winner.player_id, "P1")

    def test_game_rejects_turn_after_winner(self):
        game = Game(two_players(), Board(final_square=2), fixed_dice(2))
        game.play_turn()
        with self.assertRaises(GameFinishedError):
            game.play_turn()

    def test_snake_and_ladder_resolution(self):
        board = Board(final_square=20,
                      snakes=[Snake(5, 2)],
                      ladders=[Ladder(3, 12)])
        game = Game(two_players(), board, fixed_dice(3, 5))
        ladder_result = game.play_turn()
        snake_result = game.play_turn()
        self.assertEqual((ladder_result.tentative_position, ladder_result.final_position), (3, 12))
        self.assertEqual(ladder_result.jump_path, (3, 12))
        self.assertEqual((snake_result.tentative_position, snake_result.final_position), (5, 2))
        self.assertEqual(snake_result.jump_path, (5, 2))

    def test_landing_on_snake_moves_player_down(self):
        board = Board(final_square=10, snakes=[Snake(4, 1)])
        game = Game(two_players(), board, fixed_dice(4))
        result = game.play_turn()
        self.assertEqual(result.final_position, 1)
        self.assertEqual(game.players[-1].position, 1)

    def test_chained_ladder_then_snake_is_resolved(self):
        board = Board(final_square=20,
                      snakes=[Snake(12, 5)],
                      ladders=[Ladder(3, 12)])
        self.assertEqual(board.resolve_position(3), 5)
        self.assertEqual(board.jump_path(3), (3, 12, 12, 5))
        game = Game(two_players(), board, fixed_dice(3))
        result = game.play_turn()
        self.assertEqual(result.final_position, 5)
        self.assertEqual(result.jump_path, (3, 12, 12, 5))

    def test_duplicate_starts_invalid_ranges_and_wrong_directions(self):
        with self.assertRaises(InvalidConfigurationError):
            Board(final_square=10, snakes=[Snake(4, 2)], ladders=[Ladder(4, 7)])
        with self.assertRaises(InvalidConfigurationError):
            Board(final_square=10, snakes=[Snake(4, 7)])
        with self.assertRaises(InvalidConfigurationError):
            Board(final_square=10, ladders=[Ladder(4, 2)])
        with self.assertRaises(InvalidConfigurationError):
            Board(final_square=10, ladders=[Ladder(1, 7)])
        with self.assertRaises(InvalidConfigurationError):
            Board(final_square=10, snakes=[Snake(10, 2)])

    def test_cycle_in_mixed_jump_graph_is_rejected(self):
        with self.assertRaisesRegex(InvalidConfigurationError, "cycle"):
            Board(final_square=10,
                  snakes=[Snake(4, 2)],
                  ladders=[Ladder(2, 4)])

    def test_chain_that_ends_at_destination_can_win(self):
        board = Board(final_square=10, ladders=[Ladder(3, 8), Ladder(8, 10)])
        game = Game(two_players(), board, fixed_dice(3))
        result = game.play_turn()
        self.assertEqual(result.final_position, 10)
        self.assertTrue(result.won)

    def test_invalid_game_configuration(self):
        with self.assertRaises(InvalidConfigurationError):
            Board(final_square=1)
        with self.assertRaises(InvalidConfigurationError):
            Game([Player("P1", "Only")], Board(10), Dice())
        with self.assertRaises(InvalidConfigurationError):
            Game([Player("P1", "One"), Player("P1", "Duplicate")], Board(10), Dice())
        with self.assertRaises(InvalidConfigurationError):
            Game([Player("P1", "One", position=1), Player("P2", "Two")], Board(10), Dice())

    def test_turn_history_is_immutable_snapshot(self):
        game = Game(two_players(), Board(10), fixed_dice(2, 3))
        game.play_turn()
        history = game.history
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].player_id, "P1")
        self.assertEqual(history[0].final_position, 2)
        self.assertIsInstance(history, tuple)

    def test_bfs_minimum_throws_without_jumps(self):
        self.assertEqual(MinimumThrowsSolver.min_throws(Board(10), dice_sides=6), 2)
        self.assertEqual(MinimumThrowsSolver.min_throws(Board(2), dice_sides=1), 2)

    def test_bfs_uses_chained_jumps_and_is_separate_from_simulation(self):
        board = Board(final_square=10,
                      snakes=[Snake(8, 4)],
                      ladders=[Ladder(2, 8)])
        # Chained transitions are memoized, but a one-sided die cannot escape 4..8.
        self.assertIsNone(MinimumThrowsSolver.min_throws(board, dice_sides=1))
        self.assertEqual(MinimumThrowsSolver.min_throws(board, dice_sides=6), 2)
        game = Game(two_players(), board, fixed_dice(2))
        self.assertEqual(game.play_turn().final_position, 4)

    def test_bfs_invalid_dice_sides(self):
        for sides in (0, -1, 1.5, True):
            with self.subTest(sides=sides):
                with self.assertRaises(InvalidConfigurationError):
                    MinimumThrowsSolver.min_throws(Board(10), sides)

    def test_player_name_validation(self):
        with self.assertRaises(ValueError):
            Player(" ", "Name")
        with self.assertRaises(ValueError):
            Player("ID", " ")


if __name__ == "__main__":
    unittest.main()
