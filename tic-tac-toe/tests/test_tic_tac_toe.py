"""Deterministic tests for Tic-Tac-Toe rules and optimized win tracking."""

import unittest

from tic_tac_toe import (
    Game, GameFinishedError, GameStatus, InvalidMoveError, Player, Symbol,
)


class TicTacToeTests(unittest.TestCase):
    def test_initial_game_state_and_players(self):
        game = Game()
        self.assertEqual(game.status, GameStatus.IN_PROGRESS)
        self.assertEqual(game.current_player.symbol, Symbol.X)
        self.assertIsNone(game.winner)
        self.assertEqual(game.board.size, 3)

    def test_valid_move_and_alternating_turns(self):
        game = Game()
        move = game.play(0, 0)
        self.assertEqual(move.symbol, Symbol.X)
        self.assertEqual(game.current_player.symbol, Symbol.O)
        self.assertEqual(game.board.cell_at(0, 0), Symbol.X)
        self.assertEqual(game.play(2, 2).symbol, Symbol.O)
        self.assertEqual(game.current_player.symbol, Symbol.X)

    def test_out_of_bounds_and_non_integer_moves(self):
        game = Game()
        for row, column in ((-1, 0), (0, -1), (3, 0), (0, 3), (True, 1), (1.5, 0)):
            with self.subTest(row=row, column=column):
                with self.assertRaises(InvalidMoveError):
                    game.play(row, column)
        self.assertEqual(game.board.move_count, 0)
        self.assertEqual(game.current_player.symbol, Symbol.X)

    def test_occupied_cell_rejected_without_turn_change(self):
        game = Game()
        game.play(0, 0)
        with self.assertRaises(InvalidMoveError):
            game.play(0, 0)
        self.assertEqual(game.current_player.symbol, Symbol.O)
        self.assertEqual(game.board.move_count, 1)

    def test_row_win(self):
        game = Game()
        self.play_moves(game, [(0, 0), (1, 0), (0, 1), (1, 1), (0, 2)])
        self.assert_won_by(game, Symbol.X)

    def test_column_win(self):
        game = Game()
        self.play_moves(game, [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0)])
        self.assert_won_by(game, Symbol.X)

    def test_main_diagonal_win(self):
        game = Game()
        self.play_moves(game, [(0, 0), (0, 1), (1, 1), (0, 2), (2, 2)])
        self.assert_won_by(game, Symbol.X)

    def test_anti_diagonal_win(self):
        game = Game()
        self.play_moves(game, [(0, 2), (0, 0), (1, 1), (1, 0), (2, 0)])
        self.assert_won_by(game, Symbol.X)

    def test_o_player_can_win(self):
        game = Game()
        self.play_moves(game, [(0, 0), (1, 0), (0, 1), (1, 1), (2, 2), (1, 2)])
        self.assert_won_by(game, Symbol.O)

    def test_draw_detection(self):
        game = Game()
        moves = [(0, 0), (0, 1), (0, 2), (1, 1), (1, 0),
                 (1, 2), (2, 1), (2, 0), (2, 2)]
        self.play_moves(game, moves)
        self.assertEqual(game.status, GameStatus.DRAW)
        self.assertIsNone(game.winner)
        self.assertTrue(game.board.is_full)

    def test_move_after_win_or_draw_is_rejected(self):
        won = Game()
        self.play_moves(won, [(0, 0), (1, 0), (0, 1), (1, 1), (0, 2)])
        with self.assertRaises(GameFinishedError):
            won.play(2, 2)
        draw = Game()
        self.play_moves(draw, [(0, 0), (0, 1), (0, 2), (1, 1), (1, 0),
                               (1, 2), (2, 1), (2, 0), (2, 2)])
        with self.assertRaises(GameFinishedError):
            draw.play(0, 0)

    def test_restart_clears_board_winner_moves_and_status(self):
        game = Game()
        self.play_moves(game, [(0, 0), (1, 0), (0, 1), (1, 1), (0, 2)])
        game.restart()
        self.assertEqual(game.status, GameStatus.IN_PROGRESS)
        self.assertEqual(game.current_player.symbol, Symbol.X)
        self.assertIsNone(game.winner)
        self.assertEqual(game.moves, ())
        self.assertEqual(game.board.move_count, 0)
        self.assertIsNone(game.board.cell_at(0, 0))

    def test_restart_can_choose_starting_symbol(self):
        game = Game()
        game.play(0, 0)
        game.restart(starting_symbol=Symbol.O)
        self.assertEqual(game.current_player.symbol, Symbol.O)
        self.assertEqual(game.play(2, 2).symbol, Symbol.O)

    def test_invalid_restart_symbol_does_not_reset_game(self):
        game = Game()
        game.play(0, 0)
        with self.assertRaises(ValueError):
            game.restart(starting_symbol="X")
        self.assertEqual(game.board.move_count, 1)
        self.assertEqual(game.current_player.symbol, Symbol.O)

    def test_configurable_four_by_four_board(self):
        game = Game(board_size=4)
        moves = [(0, 0), (1, 0), (0, 1), (1, 1), (0, 2), (1, 2), (0, 3)]
        self.play_moves(game, moves)
        self.assert_won_by(game, Symbol.X)
        self.assertEqual(game.board.size, 4)

    def test_one_by_one_board(self):
        game = Game(board_size=1)
        game.play(0, 0)
        self.assert_won_by(game, Symbol.X)

    def test_invalid_board_size_and_player_configuration(self):
        for size in (0, -1, 1.5, True):
            with self.subTest(size=size):
                with self.assertRaises(ValueError):
                    Game(board_size=size)
        with self.assertRaises(ValueError):
            Game(players=(Player("P", "Only player", Symbol.X),))
        with self.assertRaises(ValueError):
            Game(players=(Player("P", "One", Symbol.X),
                          Player("P", "Two", Symbol.O)))
        with self.assertRaises(ValueError):
            Game(players=(Player("P1", "One", Symbol.X),
                          Player("P2", "Two", Symbol.X)))

    def test_move_history_is_immutable_snapshot(self):
        game = Game()
        game.play(0, 0)
        history = game.moves
        self.assertEqual(len(history), 1)
        self.assertEqual((history[0].row, history[0].column, history[0].symbol),
                         (0, 0, Symbol.X))
        self.assertIsInstance(history, tuple)

    def test_board_rendering(self):
        game = Game()
        game.play(0, 0)
        game.play(1, 1)
        self.assertEqual(game.board.render(), "X | . | .\n. | O | .\n. | . | .")

    def test_win_counters_only_change_for_placed_move(self):
        game = Game()
        game.play(0, 0)
        rows_before = game.board._row_totals.copy()
        columns_before = game.board._column_totals.copy()
        with self.assertRaises(InvalidMoveError):
            game.play(0, 0)
        self.assertEqual(game.board._row_totals, rows_before)
        self.assertEqual(game.board._column_totals, columns_before)

    @staticmethod
    def play_moves(game: Game, moves: list[tuple[int, int]]) -> None:
        for row, column in moves:
            game.play(row, column)

    def assert_won_by(self, game: Game, symbol: Symbol) -> None:
        self.assertEqual(game.status,
                         GameStatus.X_WON if symbol is Symbol.X else GameStatus.O_WON)
        self.assertEqual(game.winner.symbol, symbol)


if __name__ == "__main__":
    unittest.main()
