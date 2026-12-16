# Chess System

An educational, single-threaded chess rules implementation for two local human players. It generates legal moves, handles common special moves, detects checkmate and stalemate, and verifies the opening position with perft. No external chess package or engine is used.

## 1. Project Overview

Chess is a turn-based strategy game with a small board and many interacting rules. This project models pieces, positions, board occupancy, move history and game state, then validates moves by applying them temporarily and checking king safety.

## 2. Problem Statement

Build an 8 × 8 chess game where two players alternate legal moves. The system must recognize piece movement, captures, check, checkmate, stalemate, castling, en passant and promotion. Invalid moves must leave the complete state unchanged.

## 3. Functional Requirements

- Standard board and starting layout with algebraic coordinates.
- White and black turns, all piece types, legal move generation and captures.
- Friendly-piece and path collision checks, king attack detection and self-check prevention.
- Kingside and queenside castling, en passant and four promotion choices.
- Move and capture history, terminal status and restart.
- Perft counting for move-generation verification.

## 4. Non-Functional Requirements

The implementation uses Python's standard library, explicit state and deterministic tests. Legal move validation uses reversible state changes and restores castling rights and en passant state. The engine is single threaded and stores an in-memory game only. It is not a certified rules engine and does not implement every official draw rule.

## 5. Assumptions and Business Rules

The board always has 8 rows and columns. Coordinates use lowercase files a–h and ranks 1–8. White pawns move toward decreasing row indices, black pawns toward increasing indices. A pawn reaching the last rank must specify queen, rook, bishop or knight. Castling rights are explicit and never restored after moving a king or original rook. En passant is valid only on the immediately following turn.

The implementation handles check, checkmate and stalemate. It does not implement threefold repetition, the fifty-move rule, insufficient material, draw agreement, resignations, clocks, FEN, PGN, undo/redo or SAN notation. Therefore it does not claim full FIDE compliance.

## 6. Approach and Design Derivation

A board grid gives direct square lookup and simple rendering. Piece classes define pseudo-legal geometry. Attack detection is separate from legal move generation so a pinned enemy piece still attacks squares relevant to king safety. The game applies each candidate, tests the mover's king, and restores the original state before returning legal moves.

This make/unmake design avoids copying all 64 squares for each candidate. `_Undo` stores captured piece and square, rook movement, castling rights and en passant target. Move history, captures and current turn are changed only after a move passes validation.

An inheritance model is useful because each piece has a distinct movement geometry and a shared color/position contract. Composition strategies could instead store a movement policy on each piece. That allows behavior reuse but introduces another object and dispatch layer per rule. Here subclassing remains direct and understandable.

## 7. UML Class Diagram

```mermaid
classDiagram
    class Piece {
        <<abstract>>
        +Color color
        +Position position
        +pseudo_moves(board, origin)
        +attacks(board, origin, target)
    }
    Piece <|-- King
    Piece <|-- Queen
    Piece <|-- Rook
    Piece <|-- Bishop
    Piece <|-- Knight
    Piece <|-- Pawn
    class Position {
        +int row
        +int column
        +from_algebraic(square)$ Position
        +to_algebraic() str
    }
    class Board {
        +piece_at(position) Piece
        +place_piece(piece, position)
        +remove_piece(position) Piece
        +is_square_attacked(target, color) bool
        +render() str
    }
    class Move {
        +Position origin
        +Position destination
        +PieceKind promotion
    }
    class MoveRecord {
        +Move move
        +Color color
        +PieceKind captured_kind
        +int move_number
    }
    class Game {
        +Color current_player
        +GameStatus status
        +legal_moves(color) tuple
        +play(move) MoveRecord
        +play_squares(from, to, promotion)
        +restart()
    }
    Game *-- Board
    Board "1" *-- "0..32" Piece
    Game --> Move
    Game "1" *-- "*" MoveRecord
    Move *-- Position
```

## 8. Class-by-Class Explanation

| Class | Responsibility |
|---|---|
| `Color`, `PieceKind`, `GameStatus` | Enumerate sides, piece types and game outcomes. |
| `Position` | Validate board coordinates and convert algebraic notation. |
| `Move` | Immutable origin, destination and optional promotion selection. |
| `Piece` | Abstract interface for pseudo moves and attack geometry. |
| `King`, `Queen`, `Rook`, `Bishop`, `Knight`, `Pawn` | Implement piece-specific movement and attack rules. |
| `Board` | Own the two-dimensional grid, piece lookup, placement, removal, attacks and rendering. |
| `Player` | Associate a display name and color. |
| `MoveRecord` | Immutable data for a committed move and any captured piece. |
| `_Undo` | Internal record of every field changed by temporary or committed moves. |
| `Game` | Own turn, board, histories, castling rights, move generation and lifecycle. |
| `perft` | Recursively count legal move paths for testing. |

`create_piece` is a small factory for setup and promotion. It avoids duplicating class selection in those two paths.

## 9. System Workflow

```mermaid
flowchart TD
    A[Parse and validate squares] --> B[Check source ownership and turn]
    B --> C[Generate pseudo-legal candidates]
    C --> D[Apply candidate temporarily]
    D --> E{Own king attacked?}
    E -- Yes --> F[Restore candidate and discard]
    E -- No --> G[Restore candidate and keep]
    G --> H[Requested move among legal candidates?]
    H -- No --> I[Reject with no state change]
    H -- Yes --> J[Commit board and special move effects]
    J --> K[Append history, switch turn]
    K --> L[Check mate or stalemate]
```

```mermaid
flowchart LR
    A[Square a8] --> B[row 0, column 0]
    C[Square h8] --> D[row 0, column 7]
    E[Square a1] --> F[row 7, column 0]
    G[Square h1] --> H[row 7, column 7]
```

The mapping is `row = 8 − rank` and `column = file − 'a'`. A 2D array provides O(1) square lookup. A sparse map can be convenient for sparse analysis but adds key allocation and hashing. A 1D array uses `row × 8 + column`. Bitboards use integer masks and can speed engine operations, but are not needed for the object-oriented rules exercise.

```mermaid
flowchart TD
    G[Game] --> B[Board]
    G --> H[Move and capture history]
    G --> V[Move validation]
    B --> P[Piece objects]
    P --> K[King]
    P --> Q[Queen]
    P --> R[Rook]
    P --> BI[Bishop]
    P --> N[Knight]
    P --> PA[Pawn]
```

```text
Rook rays       up, down, left, right
Bishop rays     four diagonals
Queen rays      all eight directions
Knight          (±1, ±2) or (±2, ±1), may jump
King            max(|dr|, |dc|) = 1
White pawn      row −1 forward, diagonal captures
Black pawn      row +1 forward, diagonal captures
```

```mermaid
flowchart TD
    A[Find current player's king] --> B[Generate every piece candidate]
    B --> C[Apply candidate including en passant or castle]
    C --> D[Scan opposing attack geometry]
    D --> E[Restore board and rule state]
    E --> F{King safe?}
    F -- Yes --> G[Candidate is legal]
    F -- No --> H[Discard candidate]
```

Attack detection scans enemy piece attack geometry. Pawns attack one row diagonally, knights use L offsets, kings attack adjacent squares, and sliding pieces traverse rays until a blocker. It does not call `legal_moves`, so attack checks cannot recurse.

```mermaid
flowchart TD
    A[Current side has no legal moves?] --> B{King in check?}
    B -- Yes --> C[Opponent wins by checkmate]
    B -- No --> D[Draw by stalemate]
    A -- No --> E[Game remains in progress]
```

```mermaid
sequenceDiagram
    participant G as Game
    participant B as Board
    participant A as Attack detector
    G->>B: verify empty path and rights
    G->>A: test king origin
    G->>B: temporarily move king through transit square
    G->>A: test transit attack
    G->>B: temporarily apply final king and rook positions
    G->>A: test destination attack
    G->>B: restore, then commit if all checks pass
```

Only the king's route is tested for attack. An attack on b1 or b8 does not prohibit queenside castling when the king's e, d and c squares are safe, though b must still be empty.

En passant target geometry after black advances d7-d5:

```text
Before capture                 After e5xd6 e.p.
d5 black pawn                  d6 white pawn
e5 white pawn                  d5 empty
d6 target                      e5 empty
```

```mermaid
flowchart LR
    A[Pawn reaches last rank] --> B[Generate Q, R, B, N choices]
    B --> C[Apply selected replacement temporarily]
    C --> D{Own king safe?}
    D -- No --> E[Reject candidate]
    D -- Yes --> F[Commit promoted piece]
```

```mermaid
stateDiagram-v2
    [*] --> IN_PROGRESS
    IN_PROGRESS --> WHITE_WON: black checkmated
    IN_PROGRESS --> BLACK_WON: white checkmated
    IN_PROGRESS --> STALEMATE: no legal moves and no check
    WHITE_WON --> [*]
    BLACK_WON --> [*]
    STALEMATE --> [*]
```

## 10. Implementation and Method-by-Method Explanation

`Position.from_algebraic` validates file and rank before applying the row mapping. `Board.piece_at`, `place_piece` and `remove_piece` centralize grid access and update each piece's position. `render` prints uppercase white and lowercase black symbols.

Each piece's `pseudo_moves` describes movement geometry and occupancy. Sliders use direction vectors and stop at the first occupied square. Knights use eight fixed offsets. Pawns distinguish forward movement, diagonal capture, double advance, en passant and promotion ranks. `attacks` is separate. A pawn attacks diagonally even when no piece occupies that square.

`Board.is_square_attacked` asks each opposing piece for attack geometry, without checking whether that piece is pinned. A pinned piece still attacks squares for king movement rules. Sliding attacks stop at intervening pieces.

`Game.legal_moves` iterates piece candidates, expands promotions to four choices, applies each move, calls `is_in_check`, and restores state. Castling is generated separately. `Game.play` verifies that a requested `Move` belongs to the current legal move set before committing. `play_squares` parses strings and promotion choices.

`_apply` handles captures, en passant removal, castling rook movement, promotion replacement, castling rights and en passant targets. `_Undo` captures those values. `_unapply` restores them and reconnects the same captured and moving objects. It does not touch turn, history or captured history. `_commit` is only called after legal validation. `_refresh_status` checks whether any legal moves remain, then distinguishes checkmate from stalemate.

Castling checks current check and simulates the king on each traversed square. Only king path squares are tested. A rook may pass through an attacked square because the rule restricts the king's path. Queenside b-file emptiness is still required even though the king does not traverse b-file.

## 11. Detailed Dry Runs

1. **Initial board.** Rank 8 maps to row 0 and rank 1 to row 7. Back ranks are `r n b q k b n r` for black and uppercase for white. The engine generates 20 legal white moves.
2. **Pawn double move.** `e2-e4` moves a white pawn from `(6,4)` to `(4,4)`, sets `e3` as the en passant target for one reply, records the move and gives black the turn.
3. **Blocked rook.** `a1-a3` in the initial position crosses the pawn at a2. The candidate is not generated, play raises and board, rights, history and turn remain unchanged.
4. **Knight jump.** `b1-a3` is legal despite a2 being occupied. Knight offsets do not inspect intermediate squares.
5. **Bishop ray.** A bishop examines diagonal direction vectors and stops at the first blocker. It can capture an enemy at that first blocker but cannot continue beyond it.
6. **Queen capture.** A queen moving along a clear rank, file or diagonal stops on an enemy piece, removes it on commit and stores its color and kind in both move and capture history.
7. **Pinned piece.** A white rook on e2 blocks a black rook on e8 from the white king on e1. Simulating e2-f2 opens the file, attack detection finds check, and the move is omitted. Unmake restores the e2 rook and rights.
8. **Check response.** A rook checks a king along an open file. Legal generation keeps king escapes and any move that captures the attacker or blocks the ray. It filters all other moves.
9. **Fool's Mate.** Play `f2-f3`, `e7-e5`, `g2-g4`, `d8-h4`. White is checked with no legal responses, status becomes `BLACK_WON`, and later moves are rejected.
10. **Stalemate.** White king c6 and queen b6 face black king a8 to move. Black is not attacked, but a7, b8 and b7 are all controlled. No legal moves yields `STALEMATE`.
11. **Kingside castle.** With empty f1 and g1, available white rights and unattacked e1/f1/g1, `e1-g1` moves the king to g1 and rook h1 to f1 in the same apply operation.
12. **Castle through attack.** An enemy rook attacks f1. The king transit simulation detects it and removes the castle candidate. An attack only on the rook's path through an irrelevant square does not invalidate castling.
13. **Queenside castle.** Require b1, c1 and d1 empty. Check e1, d1 and c1 for attacks. Then move king e1-c1 and rook a1-d1.
14. **En passant.** White plays e2-e4, black a7-a6, white e4-e5, black d7-d5. The target becomes d6. White e5xd6 removes the black pawn from d5, not d6.
15. **En passant expires.** After d7-d5, white makes a different legal move. The next apply clears the target, so black or white cannot use the previous opportunity later.
16. **Promotion.** A white pawn on a7 moving to a8 produces four legal candidates. Selecting queen creates a new queen. Selecting knight is underpromotion and can avoid a stalemate or give a checking fork in suitable positions.
17. **Double check.** A rook and bishop both attack the black king. A single non-king move cannot remove both lines, so legal generation retains only king moves.
18. **Legal move generation and perft.** The starting position has 20 moves. Recursively apply and unapply each legal move to depth 2 and 3, producing 400 and 8,902 leaf paths.

## 12. OOP Principles

Abstraction defines what a piece must provide. Inheritance shares the piece interface while subclasses override movement and attacks. Runtime polymorphism dispatches `pseudo_moves` and `attacks`. Encapsulation keeps grid mutation in `Board` and move commitment in `Game`. Composition makes a game own a board, histories and players. Associations connect a move to positions and records.

## 13. SOLID Principles

Single responsibility separates board storage, piece geometry and game lifecycle. Open/closed allows a new piece subclass, though the six standard kinds and promotion factory must also recognize it. Liskov substitution requires each piece subclass to honor the pseudo-move and attack contracts. Interface segregation uses the small abstract `Piece` interface. Dependency inversion is present in the game using piece abstractions for rules, while the fixed 8 × 8 board remains a concrete domain choice.

## 14. Design Patterns and Alternatives

Implemented patterns are inheritance based polymorphism for pieces and a small factory for piece construction. `Move` is an immutable command-like value, but there is no undo/redo command history. Game status uses an enum and transition logic rather than separate State objects because the lifecycle is small. Observer notifications are not implemented.

Movement strategies by composition could make movement rules configurable, but the standard pieces have stable, distinct rules. A rule engine plugin system would add indirection without a current requirement.

## 15. Time and Space Complexity

Let N be board width for a generalized square board, P the number of pieces, M the number of pseudo-legal candidates and H the move history length. Piece lookup and placement are O(1). Rendering and scanning for a king cost O(N²). A slider ray costs O(N); all candidate destinations for one slider are O(N).

This implementation finds attackers by scanning pieces. A single attack query is O(PN) in the worst case because a slider may inspect a ray. Candidate generation is O(PN) as a coarse bound. Each candidate's legal filter locates a king and scans attacks, so legal generation is O(M × (N² + PN)); with M=O(PN), the loose bound is O(PN × (N² + PN)). For a fixed 8 × 8 board, these operations have a small bounded maximum, but that does not make the generalized algorithm constant time.

Move commitment is bounded by board and path work on 8 × 8. Move and capture history use O(H) storage. The board uses O(N²), pieces O(P), castling rights O(1), and temporary undo state O(1) per candidate. A perft tree explores O(b^d) positions in the rough branching-factor model, with move generation at each node.

## 16. Edge Cases, Invariants and Error Handling

Reject invalid squares, empty origins, wrong turns, friendly captures, blocked rays, king captures, illegal self-check, missing/invalid promotion and all moves after terminal status. A move is selected from fully legal candidates before any committed history changes.

Invariant checks include one king of each color for custom positions, one piece per square, piece position matching its square, no legal move leaving the mover in check, expired en passant, irreversible castling rights and restoration of all simulated changes. Kings cannot become adjacent because attack detection filters their moves.

## 17. Repository Structure

```text
chess/
├── README.md
├── chess.py
├── main.py
└── tests/
    └── test_chess.py
```

## 18. How to Run

From `chess`, run `python main.py`. Python 3.10 or later is required.

## 19. Testing and Perft Verification

Run `python -m unittest discover -s tests -v` and `python -m compileall -q .`. Tests exercise move rules, special moves, state preservation and terminal conditions. Perft counts legal move paths by recursive make/unmake and checks the conventional initial position values.

Actual perft results from the test run were depth 1 = 20, depth 2 = 400 and depth 3 = 8,902. Perft catches many move-generation and restoration defects, but matching these counts does not prove every chess rule is correct.

## 20. Example Input and Output

```text
Legal white moves: 20
white: e2-e4; next=black
black: e7-e5; next=white
white: g1-f3; next=black
black: b8-c6; next=white
Move records: 4; status=in_progress
```

The console board uses uppercase white pieces, lowercase black pieces and dots for empty squares.

## 21. Design Trade-offs and Limitations

Make/unmake is faster and simpler than copying the full board for every candidate, but it requires complete restoration of every changed field. Deep copying is easier to reason about initially, though it adds allocation and can copy history unnecessarily. The implementation is single threaded; a server should serialize moves per game or use a version check around state transitions.

The move engine does not implement draw claims, repetition, fifty-move, insufficient material, clocks, SAN/PGN/FEN, undo, AI or tournament rules. It handles standard move legality, checkmate and stalemate only and should not be treated as a complete tournament arbiter.

## 22. Future Improvements and Production Considerations

An online platform can use React or Next.js and mobile clients with REST for setup and WebSockets for moves. Authentication, matchmaking, game, rating and leaderboard services can be separated as needed. PostgreSQL can persist games and move records. Redis can hold live sessions. Kafka or RabbitMQ can carry events. Event sourcing can preserve an auditable move stream and support replay.

The server should be authoritative. Each move request includes a game version, actor and move. A transaction or optimistic version check prevents two requests from advancing the same turn. Reconnection resends state or history. Game clocks require monotonic server timing and atomic clock updates. Anti-cheating systems need separate analysis and abuse signals.

Elo rating is conceptually `R_new = R_old + K × (actual_score − expected_score)`, where expected score is `1 / (1 + 10^((opponent_rating − rating)/400))`. A chess AI can be injected behind a separate engine interface. It can call legal move generation without changing rule implementation.

At a high level, an engine searches a game tree with minimax: `V(s) = max_a min_b V(result(s,a,b))` for alternating players. Negamax expresses the same zero-sum recurrence as `V(s)=max_a(-V(child))`. Alpha-beta pruning skips branches that cannot change the root decision while retaining minimax's result. With branching factor b and depth d, naive search is O(b^d). Move ordering improves pruning. Iterative deepening searches progressively deeper. Evaluation estimates material, piece-square placement, mobility, king safety and pawn structure.

Transposition tables cache positions, often keyed by Zobrist hashes. Opening books and endgame tablebases provide prepared or solved positions. Monte Carlo Tree Search samples continuations. Neural evaluation and AlphaZero style self-play are advanced alternatives. Stockfish combines optimized search, evaluation and tablebases at a high level. Bitboards accelerate piece sets. These are conceptual extensions, not included in this rules program.

## 23. Interview Questions and Answers

### Beginner and object model

1. **What is a chess domain model?** It represents players, pieces, positions, moves and game state as objects. Rules are attached to the concepts they govern.
2. **Why model `Position` separately?** It validates coordinates and owns algebraic conversion. This avoids repeating row and file arithmetic across rules.
3. **What is abstraction in this design?** `Piece` states the operations every piece must support. `Game` can ask any piece for candidate moves without checking every concrete type.
4. **Why use inheritance for pieces?** Each piece has distinct movement geometry and a shared interface. Subclasses provide natural overrides for those differences.
5. **What is runtime polymorphism here?** Calling `pseudo_moves` on a `Piece` invokes the concrete class implementation. The caller does not need a switch over six kinds.
6. **How does encapsulation help the board?** `Board` controls placement and removal while synchronizing piece positions. A caller cannot accidentally update only one side of the representation through these methods.
7. **What is composition here?** A `Game` owns its `Board`, histories and player mapping. Those objects have a lifecycle tied to the game.
8. **Why are moves immutable?** An accepted move's endpoints and promotion choice should not change after validation. Frozen values make history safe to inspect.
9. **Why are piece positions mutable?** A piece moves through the game. `Board` updates that field whenever it removes or places the object.
10. **Why use enums for color and status?** They restrict values to known cases. Comparisons become explicit and invalid strings are rejected at the boundary.
11. **Why use a factory for piece creation?** Setup and promotion need to construct a class from a kind. A single factory keeps that mapping consistent.
12. **Why is there no factory hierarchy?** There are only six straightforward piece constructors. One function is enough for this scope.
13. **What is a move record?** It stores a committed move plus color, moving kind, capture facts and move number. It does not represent temporary search branches.
14. **What is the purpose of game status?** It prevents play after checkmate or stalemate. Check is derived from the current board rather than stored separately.
15. **Why require both kings in custom positions?** Check and legal movement need a king square for each side. Missing kings make the game's rules undefined.

### Board and movement

16. **How does algebraic mapping work?** File a maps to column zero and rank 8 maps to row zero. Row is `8 − rank` and column is file offset from a.
17. **Why choose a 2D array?** The board is dense and fixed at 64 cells. Direct coordinate indexing and rendering remain simple.
18. **When is a sparse dictionary useful?** Sparse variants or large boards may store only occupied cells. It incurs hashing and coordinate-key overhead.
19. **What is a direction vector?** A pair of row and column increments. Sliders repeatedly apply it to traverse a ray.
20. **How does ray traversal stop?** Continue through empty squares, include the first enemy square as a capture, and stop at any occupied square.
21. **Why can a knight jump?** Its geometry selects a destination by offsets and does not inspect intermediate cells.
22. **What is rook geometry?** Exactly one coordinate delta is zero while source and target differ. A ray check still has to verify no blocker.
23. **What is bishop geometry?** The absolute row and column deltas are equal. Intermediate diagonal squares must be empty.
24. **What is queen geometry?** It is rook or bishop geometry. Queen rays use the combined eight directions.
25. **How does king geometry work?** The maximum absolute coordinate delta is one. The destination must also be safe from attack.
26. **Why do pawn attacks differ from movement?** Pawns move forward into empty squares but attack diagonally. Check detection must use the diagonal pattern even when that square is empty.
27. **How do white and black pawn directions differ?** White decreases rows and starts at row six. Black increases rows and starts at row one.
28. **Why can a pawn move two squares initially?** It must be on its start row and both the one-step and two-step squares must be empty.
29. **Can a pawn capture forward?** No. Forward movement is non-capturing and diagonal movement is for captures, including en passant.
30. **How are friendly captures prevented?** Candidate generation excludes destinations occupied by the same color. Game validation uses only those candidates.

### Legality, attacks and state

31. **What is a pseudo-legal move?** It follows piece geometry and occupancy rules but may expose its own king. Legal filtering checks king safety.
32. **What is an attack map?** It records squares attacked by pieces under attack geometry. This implementation queries a square on demand rather than materializing a map.
33. **Why separate attack generation from legal moves?** If attack checking called legal move generation, king safety could recurse. Attack geometry provides a nonrecursive rule.
34. **Why does a pinned piece still attack?** Standard king movement rules consider its geometric attack even if moving it would expose its own king. Attack detection therefore does not filter pinned attackers.
35. **How does self-check prevention work?** Apply a candidate, locate the mover's king, test opposing attacks and restore the state. Keep only candidates that leave the king safe.
36. **What is a discovered check?** Moving a piece uncovers an attack from another piece. The post-move attack query observes the newly open ray.
37. **What is double check?** Two pieces attack the king simultaneously. Usually only a king move can resolve both attacks in one move.
38. **What is a pin?** Moving a piece would expose a more valuable line to its king. Legal simulation rejects moves that reveal check.
39. **Why forbid direct king capture?** Chess ends by checkmate. Candidate generation excludes the opposing king as a capturable destination.
40. **How is checkmate determined?** The current king is attacked and there are no legal moves. Checking only king moves would miss blocks and captures by other pieces.
41. **How is stalemate determined?** The side to move is not in check but has no legal moves. The game ends drawn in this implemented status model.
42. **Why simulate moves instead of special pin rules?** One legality path handles discovered checks, captures, king moves, en passant and castling consistently.
43. **What does make/unmake require?** Every mutation must be captured and restored. Missing en passant or rights restoration can corrupt later candidates.
44. **Why not copy the board per candidate?** Copying allocates a new grid and pieces repeatedly. Make/unmake reduces allocation but demands more careful restoration.
45. **Which fields does undo restore?** Board placement, piece positions, captured piece, castling rights, en passant target and castling rook movement. History and turn are untouched during simulation.

### Special moves

46. **What are castling prerequisites?** Rights must remain, the king and rook must be in original squares, path squares must be empty, and the king may not start, cross or end in check.
47. **Why not restore castling rights when a rook returns?** Moving the original rook permanently loses that right. A replacement rook on the corner does not restore history.
48. **Why can a rook pass through an attacked square?** The rule checks the king's origin, transit and destination squares. The rook's path squares are not part of that safety rule.
49. **Why must queenside b-file be empty?** The king-side path includes b1 or b8 clearance for the rook's route, though the king does not cross that square.
50. **What is en passant?** A pawn may capture an adjacent pawn that just advanced two squares, landing on the square it passed over.
51. **Where is the en passant pawn removed?** From its current adjacent square, not the empty destination square. The move record captures this special removal.
52. **When does en passant expire?** After the immediately following move. Each committed move clears the old target before possibly setting a new one.
53. **Why test en passant for self-check?** Removing two pawns from a rank or file can open a sliding attack on the king.
54. **What is promotion?** A pawn reaching the last rank is replaced by a queen, rook, bishop or knight. The player must choose one in this interface.
55. **What is underpromotion?** Selecting a rook, bishop or knight instead of queen. A knight can create a fork or avoid stalemate.
56. **Can promotion capture?** Yes. A pawn may capture an enemy diagonally on the last rank and then promote.
57. **How is a promotion simulated?** The pawn is temporarily replaced by the selected piece, king safety is checked, then undo restores the same pawn object.
58. **What if promotion choice is invalid?** Move construction or parsing rejects it before state commitment. No history or board state changes.
59. **What happens to castling after an original rook is captured?** The right associated with that rook's original corner is removed permanently.
60. **How are both colors' castles verified?** Tests build clear-path positions with independent rights and verify king and rook destinations for white and black.

### Algorithms and testing

61. **What is perft?** A recursive count of legal move paths to a fixed depth. It is widely useful for checking move generation.
62. **Why does start-position perft matter?** Counts 20, 400 and 8,902 at depths one through three catch many movement and state restoration errors.
63. **Does a matching perft prove correctness?** No. Different rule defects can cancel in counts, and special positions need their own tests.
64. **What is the complexity of a ray?** O(N) on an N-wide board because a direction can cross at most N squares.
65. **What is attack-query complexity here?** It scans up to P pieces and each sliding check may inspect O(N) path cells, giving O(PN) worst case.
66. **Why is fixed-board work bounded?** N is always eight and piece count is at most 32 in a normal game. This is a practical bound, not a generalized O(1) claim.
67. **What does legal move generation cost?** It generates candidate moves and simulates each one, with an attack query per candidate. The README gives a conservative generalized upper bound.
68. **How does minimax work?** Choose the move maximizing a position value while assuming the opponent chooses the response minimizing it. This assumes both sides play optimally to the searched depth.
69. **What is negamax?** A compact zero-sum minimax form where a parent's value is the negative of its child's value. It simplifies alternating player logic.
70. **What does alpha-beta prune?** It stops searching branches that cannot affect the root choice given current lower and upper bounds. Move ordering improves how much it can skip.
71. **Why use iterative deepening?** Search depth one, then two and onward. It yields a usable move under time limits and improves move ordering.
72. **What is a transposition table?** A map of previously searched positions and scores. Hashing avoids repeating work reached through different move orders.
73. **What is Zobrist hashing?** XOR random keys for piece-square and state features to identify positions incrementally. It is a common engine technique.
74. **What is a bitboard?** A machine integer whose bits represent squares for a piece set or occupancy. Bit operations can accelerate attacks and move generation.
75. **What is MCTS?** Monte Carlo Tree Search uses repeated sampled continuations to allocate search effort. It is an alternative to classic alpha-beta search.

### Production and architecture

76. **Why separate an AI engine from rules?** An engine selects among legal moves but should not redefine legality. An interface lets the game replace a human actor with an engine.
77. **What is server-authoritative state?** The server validates and commits moves, while clients submit intent and render accepted results. It prevents clients from inventing board states.
78. **How prevent simultaneous move conflicts?** Include a state version and update it atomically. A stale version is rejected and the client reloads current state.
79. **What does event sourcing add?** Persist each accepted move as an event and rebuild or replay the position. Snapshots reduce replay time.
80. **How would Elo update?** Compare actual score to expected score and multiply the difference by K. Expected score depends on the rating difference.
81. **What are reconnection concerns?** Reauthorize the player, restore current game version and send missed moves. Duplicate submissions need idempotent move IDs.
82. **How do game clocks work?** Record monotonic timestamps for turn changes and subtract elapsed time from the moving player's clock. Clock updates must be serialized with move acceptance.
83. **Why use WebSockets?** They provide low-latency bidirectional move and clock updates. Reconnection and message ordering still need explicit handling.
84. **How would anti-cheating work?** Combine engine-move similarity, timing, account and behavioral signals. Automated conclusions require careful review and privacy controls.
85. **How do cache and persistence interact?** Persist accepted game state durably and use Redis for live session acceleration. Cache eviction must not erase the authoritative game.
86. **What is a horizontal scaling challenge?** Requests for the same game need routing or shared state coordination. A process-local game object alone cannot coordinate servers.
87. **What is model evaluation in an AI engine?** It estimates position value using material, mobility, king safety, piece placement and pawn structure. It is heuristic unless solved by tablebase.
88. **What is an opening book?** A prepared set of opening positions and moves. It supplies known continuations without searching each from scratch.
89. **What is an endgame tablebase?** A precomputed exact result for eligible low-piece positions. It can return win, loss or draw with optimal play.
90. **What is semantic replay risk?** Reusing cached analysis after rules, engine version or position state changes may return invalid results. Version keys and authorization prevent unsafe reuse.
