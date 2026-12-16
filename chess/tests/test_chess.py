"""Chess rule, state restoration and perft tests."""

import unittest

from chess import (
    Bishop, Color, Game, GameStatus, IllegalMoveError, King, Knight, Move,
    Pawn, PieceKind, Position, Queen, Rook, perft,
)


def position(*pieces, turn=Color.WHITE, rights=(), ep=None):
    """Build concise legal test positions using (kind, color, square) triples."""
    return Game.from_position(pieces, turn, rights, ep)


class ChessTests(unittest.TestCase):
    def test_initial_setup_coordinates_and_twenty_moves(self):
        game = Game()
        self.assertEqual(Position.from_algebraic("a8"), Position(0, 0))
        self.assertEqual(Position.from_algebraic("h8"), Position(0, 7))
        self.assertEqual(Position.from_algebraic("a1"), Position(7, 0))
        self.assertEqual(Position.from_algebraic("h1"), Position(7, 7))
        for square in ("a8", "h1", "e4"):
            self.assertEqual(Position.from_algebraic(square).to_algebraic(), square)
        for square in ("i4", "e9", "", "a10"):
            with self.assertRaises(ValueError):
                Position.from_algebraic(square)
        self.assertEqual(len(game.board.pieces()), 32)
        self.assertEqual(len(game.legal_moves()), 20)
        self.assertEqual(game.status, GameStatus.IN_PROGRESS)

    def test_perft_initial_position_depths_one_to_three(self):
        game = Game()
        snapshot = game.board.render()
        self.assertEqual(perft(game, 1), 20)
        self.assertEqual(perft(game, 2), 400)
        self.assertEqual(perft(game, 3), 8902)
        self.assertEqual(game.board.render(), snapshot)
        self.assertEqual(len(game.move_history), 0)

    def test_pawn_e4_ep_target_and_turn(self):
        game = Game()
        record = game.play_squares("e2", "e4")
        self.assertEqual(str(record.move), "e2-e4")
        self.assertEqual(game.board.piece_at("e4").kind, PieceKind.PAWN)
        self.assertEqual(game.board.en_passant_target, Position.from_algebraic("e3"))
        self.assertEqual(game.current_player, Color.BLACK)
        self.assertEqual(game.move_number, 1)

    def test_black_pawn_direction_double_step_and_blocking(self):
        game = Game()
        game.play_squares("e2", "e4")
        game.play_squares("e7", "e5")
        pawn = game.board.piece_at("e5")
        self.assertIsInstance(pawn, Pawn)
        self.assertEqual(pawn.direction, 1)
        self.assertNotIn("e5-e4", [str(m) for m in game.legal_moves_from("e5")])
        blocked = position((PieceKind.KING, Color.WHITE, "a1"),
                           (PieceKind.KING, Color.BLACK, "h8"),
                           (PieceKind.PAWN, Color.WHITE, "e2"),
                           (PieceKind.PAWN, Color.WHITE, "e3"))
        self.assertNotIn("e2-e3", [str(m) for m in blocked.legal_moves_from("e2")])
        self.assertNotIn("e2-e4", [str(m) for m in blocked.legal_moves_from("e2")])

    def test_pawn_diagonal_capture_and_no_forward_capture(self):
        game = position((PieceKind.KING, Color.WHITE, "a1"),
                        (PieceKind.KING, Color.BLACK, "h8"),
                        (PieceKind.PAWN, Color.WHITE, "e4"),
                        (PieceKind.KNIGHT, Color.BLACK, "e5"),
                        (PieceKind.BISHOP, Color.BLACK, "f5"),
                        (PieceKind.ROOK, Color.BLACK, "d5"))
        moves = {str(m) for m in game.legal_moves_from("e4")}
        self.assertNotIn("e4-e5", moves)
        self.assertIn("e4-f5", moves)
        self.assertIn("e4-d5", moves)

    def test_invalid_turn_owner_and_piece_move_preserve_state(self):
        game = Game()
        before = (game.board.render(), set(game.castling_rights), game.board.en_passant_target,
                  tuple(game.move_history), game.current_player)
        for move in (("e7", "e5"), ("e2", "e5"), ("a1", "a4"), ("e2", "e4", "K")):
            with self.assertRaises(ValueError):
                game.play_squares(*move)
            self.assertEqual((game.board.render(), set(game.castling_rights), game.board.en_passant_target,
                              tuple(game.move_history), game.current_player), before)

    def test_each_piece_geometry_and_sliding_blockers(self):
        game = Game()
        self.assertEqual(len(game.legal_moves_from("b1")), 2)  # Knight jumps over pawns.
        with self.assertRaises(IllegalMoveError):
            game.play_squares("a1", "a3")
        with self.assertRaises(IllegalMoveError):
            game.play_squares("c1", "h6")
        custom = position((PieceKind.KING, Color.WHITE, "a1"),
                          (PieceKind.KING, Color.BLACK, "h7"),
                          (PieceKind.QUEEN, Color.WHITE, "d4"))
        queen_moves = {m.destination.to_algebraic() for m in custom.legal_moves_from("d4")}
        self.assertIn("d8", queen_moves)
        self.assertIn("h8", queen_moves)
        occupied_king = position((PieceKind.KING, Color.WHITE, "a1"),
                                 (PieceKind.KING, Color.BLACK, "h8"),
                                 (PieceKind.QUEEN, Color.WHITE, "d4"), turn=Color.BLACK)
        queen = occupied_king.board.piece_at("d4")
        self.assertNotIn(Position.from_algebraic("h8"),
                         tuple(queen.pseudo_moves(occupied_king.board, Position.from_algebraic("d4"))))

    def test_successful_rook_bishop_and_queen_rays(self):
        game = position((PieceKind.KING, Color.WHITE, "a1"),
                        (PieceKind.KING, Color.BLACK, "h7"),
                        (PieceKind.ROOK, Color.WHITE, "a4"),
                        (PieceKind.BISHOP, Color.WHITE, "b2"),
                        (PieceKind.QUEEN, Color.WHITE, "f3"))
        rook_moves = {m.destination.to_algebraic() for m in game.legal_moves_from("a4")}
        bishop_moves = {m.destination.to_algebraic() for m in game.legal_moves_from("b2")}
        queen_moves = {m.destination.to_algebraic() for m in game.legal_moves_from("f3")}
        self.assertIn("a8", rook_moves)
        self.assertIn("e5", bishop_moves)
        self.assertIn("f7", queen_moves)

    def test_king_cannot_capture_enemy_protected_piece(self):
        game = position((PieceKind.KING, Color.WHITE, "e1"),
                        (PieceKind.KING, Color.BLACK, "e3"),
                        (PieceKind.ROOK, Color.BLACK, "d2"))
        self.assertFalse(game.is_in_check(Color.WHITE))
        self.assertNotIn("e1-d2", [str(m) for m in game.legal_moves_from("e1")])
        with self.assertRaises(IllegalMoveError):
            game.play_squares("e1", "d2")

    def test_piece_lookup_capture_and_history(self):
        game = Game()
        for origin, destination in (("e2", "e4"), ("d7", "d5"), ("e4", "d5")):
            game.play_squares(origin, destination)
        self.assertEqual(len(game.captured_pieces), 1)
        self.assertEqual(game.captured_pieces[0].kind, PieceKind.PAWN)
        self.assertEqual(game.move_history[-1].captured_color, Color.BLACK)
        self.assertEqual(game.board.piece_at("d5").color, Color.WHITE)

    def test_friendly_collision_and_king_capture_forbidden(self):
        game = position((PieceKind.KING, Color.WHITE, "a1"),
                        (PieceKind.KING, Color.BLACK, "h8"),
                        (PieceKind.ROOK, Color.WHITE, "a2"))
        with self.assertRaises(IllegalMoveError):
            game.play_squares("a2", "a1")
        self.assertFalse(any(move.destination == Position.from_algebraic("h8")
                             for move in game.legal_moves_from("a2")))

    def test_pinned_piece_cannot_expose_king(self):
        game = position((PieceKind.KING, Color.WHITE, "e1"),
                        (PieceKind.ROOK, Color.WHITE, "e2"),
                        (PieceKind.ROOK, Color.BLACK, "e8"),
                        (PieceKind.KING, Color.BLACK, "a8"))
        before = game.board.render()
        self.assertNotIn("e2-f2", [str(m) for m in game.legal_moves_from("e2")])
        with self.assertRaises(IllegalMoveError):
            game.play_squares("e2", "f2")
        self.assertEqual(game.board.render(), before)

    def test_check_responses_and_discovered_check(self):
        checked = position((PieceKind.KING, Color.WHITE, "e1"),
                           (PieceKind.ROOK, Color.BLACK, "e8"),
                           (PieceKind.KING, Color.BLACK, "a8"), turn=Color.WHITE)
        self.assertTrue(checked.is_in_check(Color.WHITE))
        self.assertTrue(checked.legal_moves())
        discovered = position((PieceKind.KING, Color.WHITE, "a1"),
                              (PieceKind.ROOK, Color.WHITE, "e1"),
                              (PieceKind.BISHOP, Color.WHITE, "e4"),
                              (PieceKind.KING, Color.BLACK, "e8"))
        discovered.play_squares("e4", "f5")
        self.assertTrue(discovered.is_in_check(Color.BLACK))

    def test_double_check_only_king_can_move(self):
        game = position((PieceKind.KING, Color.WHITE, "a1"),
                        (PieceKind.KING, Color.BLACK, "e8"),
                        (PieceKind.ROOK, Color.WHITE, "e1"),
                        (PieceKind.BISHOP, Color.WHITE, "b5"), turn=Color.BLACK)
        self.assertTrue(game.is_in_check(Color.BLACK))
        self.assertTrue(all(game.board.piece_at(move.origin).__class__ is King
                            for move in game.legal_moves()))

    def test_fools_mate_checkmate_terminal_state(self):
        game = Game()
        for origin, destination in (("f2", "f3"), ("e7", "e5"), ("g2", "g4"), ("d8", "h4")):
            game.play_squares(origin, destination)
        self.assertEqual(game.status, GameStatus.BLACK_WON)
        self.assertTrue(game.is_in_check(Color.WHITE))
        self.assertEqual(game.legal_moves(), ())
        with self.assertRaises(IllegalMoveError):
            game.play_squares("e2", "e4")

    def test_stalemate_position(self):
        game = position((PieceKind.KING, Color.WHITE, "c6"),
                        (PieceKind.QUEEN, Color.WHITE, "b6"),
                        (PieceKind.KING, Color.BLACK, "a8"), turn=Color.BLACK)
        self.assertFalse(game.is_in_check(Color.BLACK))
        self.assertEqual(game.legal_moves(), ())
        self.assertEqual(game.status, GameStatus.STALEMATE)

    def test_kingside_castling_both_colors(self):
        rights = {(Color.WHITE, "king"), (Color.BLACK, "king")}
        for color, king_square, rook_square, king_to, rook_to, turn in (
                (Color.WHITE, "e1", "h1", "g1", "f1", Color.WHITE),
                (Color.BLACK, "e8", "h8", "g8", "f8", Color.BLACK)):
            game = position((PieceKind.KING, Color.WHITE, "e1"),
                            (PieceKind.ROOK, Color.WHITE, "h1"),
                            (PieceKind.KING, Color.BLACK, "e8"),
                            (PieceKind.ROOK, Color.BLACK, "h8"),
                            turn=turn, rights=rights)
            if color is Color.WHITE:
                game.play_squares(king_square, king_to)
            else:
                game.play_squares(king_square, king_to)
            self.assertIsInstance(game.board.piece_at(king_to), King)
            self.assertIsInstance(game.board.piece_at(rook_to), Rook)
            self.assertNotIn((color, "king"), game.castling_rights)

    def test_queenside_castling_both_colors(self):
        rights = {(Color.WHITE, "queen"), (Color.BLACK, "queen")}
        for color, king_from, king_to, rook_to, turn in (
                (Color.WHITE, "e1", "c1", "d1", Color.WHITE),
                (Color.BLACK, "e8", "c8", "d8", Color.BLACK)):
            game = position((PieceKind.KING, Color.WHITE, "e1"),
                            (PieceKind.ROOK, Color.WHITE, "a1"),
                            (PieceKind.KING, Color.BLACK, "e8"),
                            (PieceKind.ROOK, Color.BLACK, "a8"), turn=turn, rights=rights)
            game.play_squares(king_from, king_to)
            self.assertIsInstance(game.board.piece_at(king_to), King)
            self.assertIsInstance(game.board.piece_at(rook_to), Rook)

    def test_castling_through_check_current_check_and_destination_check(self):
        rights = {(Color.WHITE, "king")}
        base = ((PieceKind.KING, Color.WHITE, "e1"), (PieceKind.ROOK, Color.WHITE, "h1"),
                (PieceKind.KING, Color.BLACK, "a8"))
        through = position(*base, (PieceKind.ROOK, Color.BLACK, "f8"), rights=rights)
        self.assertNotIn("e1-g1", [str(m) for m in through.legal_moves_from("e1")])
        current = position(*base, (PieceKind.ROOK, Color.BLACK, "e8"), rights=rights)
        self.assertTrue(current.is_in_check(Color.WHITE))
        self.assertNotIn("e1-g1", [str(m) for m in current.legal_moves_from("e1")])
        destination = position(*base, (PieceKind.ROOK, Color.BLACK, "g8"), rights=rights)
        self.assertNotIn("e1-g1", [str(m) for m in destination.legal_moves_from("e1")])

    def test_queenside_rook_may_pass_attacked_b_square(self):
        game = position((PieceKind.KING, Color.WHITE, "e1"),
                        (PieceKind.ROOK, Color.WHITE, "a1"),
                        (PieceKind.KING, Color.BLACK, "h8"),
                        (PieceKind.ROOK, Color.BLACK, "b8"),
                        rights={(Color.WHITE, "queen")})
        self.assertTrue(game.board.is_square_attacked(Position.from_algebraic("b1"), Color.BLACK))
        self.assertIn("e1-c1", [str(move) for move in game.legal_moves_from("e1")])
        game.play_squares("e1", "c1")
        self.assertIsInstance(game.board.piece_at("d1"), Rook)

    def test_castling_rights_are_irreversible_and_rook_capture_revokes(self):
        rights = {(Color.WHITE, "king"), (Color.WHITE, "queen")}
        game = position((PieceKind.KING, Color.WHITE, "e1"),
                        (PieceKind.ROOK, Color.WHITE, "h1"),
                        (PieceKind.KING, Color.BLACK, "a8"), rights=rights)
        game.play_squares("h1", "h2")
        game.play_squares("a8", "a7")
        game.play_squares("h2", "h1")
        self.assertNotIn((Color.WHITE, "king"), game.castling_rights)
        capture = position((PieceKind.KING, Color.WHITE, "e1"),
                           (PieceKind.ROOK, Color.WHITE, "h1"),
                           (PieceKind.KING, Color.BLACK, "a8"),
                           (PieceKind.ROOK, Color.BLACK, "h8"), turn=Color.BLACK,
                           rights={(Color.WHITE, "king")})
        capture.play_squares("h8", "h1")
        self.assertNotIn((Color.WHITE, "king"), capture.castling_rights)

    def test_en_passant_both_colors_and_capture_history(self):
        game = Game()
        for origin, destination in (("e2", "e4"), ("a7", "a6"), ("e4", "e5"), ("d7", "d5")):
            game.play_squares(origin, destination)
        self.assertEqual(game.board.en_passant_target, Position.from_algebraic("d6"))
        record = game.play_squares("e5", "d6")
        self.assertEqual(record.captured_kind, PieceKind.PAWN)
        self.assertIsNone(game.board.piece_at("d5"))
        self.assertIsInstance(game.board.piece_at("d6"), Pawn)
        black = position((PieceKind.KING, Color.WHITE, "a1"),
                         (PieceKind.KING, Color.BLACK, "h8"),
                         (PieceKind.PAWN, Color.WHITE, "c4"),
                         (PieceKind.PAWN, Color.BLACK, "d4"), turn=Color.BLACK, ep="c3")
        black.play_squares("d4", "c3")
        self.assertIsNone(black.board.piece_at("c4"))

    def test_en_passant_expires_after_next_move(self):
        game = Game()
        for origin, destination in (("e2", "e4"), ("a7", "a6"), ("e4", "e5"), ("d7", "d5")):
            game.play_squares(origin, destination)
        game.play_squares("a2", "a3")
        self.assertIsNone(game.board.en_passant_target)
        self.assertNotIn("e5-d6", [str(m) for m in game.legal_moves_from("e5")])

    def test_illegal_en_passant_discovered_rook_check(self):
        game = position((PieceKind.KING, Color.WHITE, "h5"),
                        (PieceKind.PAWN, Color.WHITE, "f5"),
                        (PieceKind.ROOK, Color.BLACK, "a5"),
                        (PieceKind.PAWN, Color.BLACK, "g5"),
                        (PieceKind.KING, Color.BLACK, "h8"), turn=Color.WHITE, ep="g6")
        before = game.board.render()
        self.assertNotIn("f5-g6", [str(m) for m in game.legal_moves_from("f5")])
        with self.assertRaises(IllegalMoveError):
            game.play_squares("f5", "g6")
        self.assertEqual(game.board.render(), before)
        self.assertEqual(game.board.en_passant_target, Position.from_algebraic("g6"))
        self.assertEqual(game.move_history, [])
        self.assertEqual(game.captured_pieces, [])

    def test_promotions_all_pieces_and_capture(self):
        for kind in (PieceKind.QUEEN, PieceKind.ROOK, PieceKind.BISHOP, PieceKind.KNIGHT):
            game = position((PieceKind.KING, Color.WHITE, "a1"),
                            (PieceKind.KING, Color.BLACK, "h8"),
                            (PieceKind.PAWN, Color.WHITE, "a7"))
            game.play_squares("a7", "a8", kind)
            self.assertEqual(game.board.piece_at("a8").kind, kind)
        capture = position((PieceKind.KING, Color.WHITE, "a1"),
                           (PieceKind.KING, Color.BLACK, "a8"),
                           (PieceKind.PAWN, Color.WHITE, "g7"),
                           (PieceKind.ROOK, Color.BLACK, "h8"))
        capture.play_squares("g7", "h8", "N")
        self.assertEqual(capture.board.piece_at("h8").kind, PieceKind.KNIGHT)
        self.assertEqual(capture.move_history[-1].captured_kind, PieceKind.ROOK)

    def test_invalid_promotion_choices_are_atomic(self):
        game = position((PieceKind.KING, Color.WHITE, "a1"),
                        (PieceKind.KING, Color.BLACK, "h8"),
                        (PieceKind.PAWN, Color.WHITE, "a7"))
        before = game.board.render()
        for choice in (None, PieceKind.KING, PieceKind.PAWN, "X"):
            with self.assertRaises(ValueError):
                game.play_squares("a7", "a8", choice)
            self.assertEqual(game.board.render(), before)
            self.assertEqual(game.move_history, [])

    def test_simulations_restore_complete_state(self):
        game = Game()
        before = (game.board.render(), set(game.castling_rights), game.board.en_passant_target,
                  game.current_player, game.move_number, tuple(game.move_history), tuple(game.captured_pieces))
        game.legal_moves()
        after = (game.board.render(), set(game.castling_rights), game.board.en_passant_target,
                 game.current_player, game.move_number, tuple(game.move_history), tuple(game.captured_pieces))
        self.assertEqual(before, after)

    def test_restart(self):
        game = Game()
        game.play_squares("e2", "e4")
        game.play_squares("d7", "d5")
        game.play_squares("e4", "d5")
        game.restart()
        self.assertEqual(len(game.board.pieces()), 32)
        self.assertEqual(game.current_player, Color.WHITE)
        self.assertEqual(game.move_number, 1)
        self.assertEqual(game.status, GameStatus.IN_PROGRESS)
        self.assertEqual(game.move_history, [])
        self.assertEqual(game.captured_pieces, [])

    def test_attack_detection_includes_pinned_piece_attacks(self):
        game = position((PieceKind.KING, Color.WHITE, "e1"),
                        (PieceKind.ROOK, Color.WHITE, "e2"),
                        (PieceKind.KING, Color.BLACK, "a8"),
                        (PieceKind.ROOK, Color.BLACK, "e8"))
        # The pinned white rook still attacks e7 for king-safety purposes.
        self.assertTrue(game.board.is_square_attacked(Position.from_algebraic("e7"), Color.WHITE))


if __name__ == "__main__":
    unittest.main()
