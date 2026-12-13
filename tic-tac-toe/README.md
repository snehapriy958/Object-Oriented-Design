# Tic-Tac-Toe

## 1. Project Overview

This project implements a two-player, configurable N × N Tic-Tac-Toe game. Players alternate placing X and O. A player wins by completing one row, column or either main diagonal; if the board fills first, the game is a draw. The implementation keeps the board separate from turn and game-status coordination.

## 2. Problem Statement

Design a game model that validates moves, prevents overwriting cells, alternates two players, detects terminal outcomes and refuses moves after completion. The board size is configurable, and the win condition is N in a row. The design should make the game restartable and should avoid rescanning all N cells after every move.

## 3. Functional Requirements

- Support two players using one X and one O symbol.
- Support any positive integer board size N.
- Validate coordinates and reject occupied cells.
- Alternate turns and record accepted moves.
- Detect row, column, main-diagonal and anti-diagonal wins.
- Detect a draw when every cell is filled without a winner.
- Reject moves after win/draw and support restarting, optionally choosing the starting symbol.

## 4. Non-Functional Requirements

- **Implemented:** O(1) move validation and win detection, explicit game status, immutable player/move records, and deterministic tests.
- **Not implemented:** AI, networking, persistence, undo, configurable K-in-a-row on an N × N board, timers, tournament management or concurrency control.

## 5. Assumptions and Business Rules

- Coordinates are zero-based: valid row and column values are in `[0, N)`.
- The board is square. The winning condition is exactly N symbols in one complete row, column or diagonal.
- X is the first player by default; player order can be supplied, but players must have unique IDs and one X/one O symbol.
- An invalid move has no effect on board cells, counters, move history, game status or whose turn it is.
- A win is checked before a draw after a valid move. The game terminates immediately and no following player turn is assigned after a terminal result.
- Restart clears board, counters, history, winner and status. If a starting symbol is provided, it becomes the starting player for that and subsequent default restarts.

## 6. Approach and Design Thinking

### From simple to optimized

The simplest design stores an N × N array and, after every move, scans the selected row, selected column and possibly both diagonals. A row/column scan costs O(N), while diagonal checks also cost O(N), so each move takes O(N) worst-case time. A different brute-force implementation that scans every board cell for all lines can cost O(N²) per move.

For the stated two-player, N-in-a-row rules, each symbol can be represented as `+1` for X and `-1` for O. Maintain one running total per row and column, and one total for each diagonal. When a move is placed, add that symbol's value to its row, column and applicable diagonal totals. A line is complete when the absolute total equals N. Since each move updates at most four counters, win detection is O(1).

Why does the sum test work? A line contains exactly N cells, each contributes either +1 or -1. The sum can have absolute value N only if every cell on that line belongs to the same player. This relies on two players and the rule that a cell is occupied at most once.

### Class responsibilities and structures

`Board` owns cells, validates positions and updates win counters. `Game` owns players, turn order, move history, winner and lifecycle status. Immutable `Player` and `Move` data objects describe participants and accepted actions. A list-of-lists gives direct O(1) cell access; lists of integer counters give direct O(1) aggregate updates. No player-specific subclass hierarchy is necessary.

## 7. UML Class Diagram

```mermaid
classDiagram
    class Player {
      +player_id: str
      +name: str
      +symbol: Symbol
    }
    class Move {
      +row: int
      +column: int
      +symbol: Symbol
    }
    class Board {
      +size: int
      -cells: list[list[Symbol?]]
      -row_totals: list[int]
      -column_totals: list[int]
      -main_diagonal_total: int
      -anti_diagonal_total: int
      +place(row, column, symbol) bool
      +cell_at(row, column) Symbol?
      +is_full bool
      +render() str
      +reset()
    }
    class Game {
      -players: tuple[Player, Player]
      -current_player_index: int
      -moves: list[Move]
      -status: GameStatus
      -winner: Player?
      +current_player Player
      +play(row, column) Move
      +restart(starting_symbol)
    }
    class Symbol {
      <<enumeration>>
      X
      O
    }
    class GameStatus {
      <<enumeration>>
      IN_PROGRESS
      X_WON
      O_WON
      DRAW
    }
    Game "1" *-- "1" Board : owns
    Game "1" o-- "2" Player : turn order
    Game "1" *-- "0..N²" Move : history
    Player --> Symbol
    Move --> Symbol
    Game --> GameStatus
```

## 8. Class-by-Class Explanation

| Class | Responsibility and relationships |
|---|---|
| `Player` | Immutable ID, display name and symbol; validates non-empty identity and symbol. The game holds exactly two players. |
| `Board` | Owns cell matrix and running row/column/diagonal totals. It validates a move's cell and reports whether that placement completes a line. |
| `Move` | Immutable record of an accepted row, column and symbol. `Game` appends it to history only after board placement succeeds. |
| `Game` | Coordinates the board, current player, status, winner and history. It rejects post-game moves and controls restarts. |
| `Symbol` | Enum with numeric signs used by the optimized counter algorithm. |
| `GameStatus` | Enum of in-progress, X win, O win and draw. |
| `TicTacToeError` subclasses | Distinguish invalid cell actions from attempts to play after game completion. |

`Game` composes a `Board` and move history, and associates two `Player` values. The board does not decide whose turn it is; the game does not manipulate the matrix's cell representation directly.

## 9. System Workflow

### Move flow

```mermaid
flowchart TD
    A[Receive row and column] --> B{Game in progress?}
    B -- No --> C[Raise GameFinishedError]
    B -- Yes --> D[Board validates bounds and vacancy]
    D --> E{Valid cell?}
    E -- No --> F[Raise InvalidMoveError with no mutation]
    E -- Yes --> G[Place current symbol and update counters]
    G --> H{Winning counter reached N?}
    H -- Yes --> I[Set winner and terminal status]
    H -- No --> J{Board full?}
    J -- Yes --> K[Set DRAW]
    J -- No --> L[Advance player turn]
```

### Move sequence

```mermaid
sequenceDiagram
    participant User
    participant Game
    participant Board
    User->>Game: play(row, column)
    Game->>Game: verify IN_PROGRESS
    Game->>Board: place(row, column, current symbol)
    Board->>Board: validate and update cell/counters
    Board-->>Game: winning line? true/false
    Game->>Game: append immutable Move
    alt winner
        Game->>Game: set winner/status
    else board full
        Game->>Game: set DRAW
    else
        Game->>Game: advance current player
    end
    Game-->>User: accepted Move
```

## 10. Implementation and Method-by-Method Explanation

- `Player.__post_init__` trims and validates identity fields and ensures its symbol is a `Symbol` value.
- `Board.__init__` validates positive integer N and initializes the N × N cells, N row totals, N column totals, two diagonal totals and accepted-move count.
- `Board.place(row, column, symbol)` validates symbol, integer coordinates, bounds and vacancy before mutation. It writes one cell, adds +1/-1 to its row and column and to each diagonal it intersects, increments move count and calls the constant-time line check.
- `Board._has_winning_line` checks the updated row, column and both diagonal totals for absolute value N. Checking a diagonal total on a move that is not on that diagonal is harmless: it cannot newly reach N on that move.
- `Board.is_full` compares accepted move count with N². `cell_at` safely reads a cell; `render` returns a display string; `reset` clears cells and every counter.
- `Game.__init__` validates exactly two uniquely identified players with opposite symbols, creates its board and selects the first player.
- `Game.play` checks the status before touching the board. It delegates placement, appends a `Move` only on success, then sets a win, draw or next turn in that order.
- `Game.restart` validates an optional starting symbol before resetting anything, then resets the board, history, status and winner.
- `Game.current_player`, `status`, `winner` and `moves` expose read-only views; `moves` returns an immutable tuple snapshot.

### Internal state changes

If X plays at `(r, c)`, the board cell becomes X and `row_totals[r]` and `column_totals[c]` each increase by one. If `r == c`, the main diagonal increases; if `r + c == N - 1`, the anti-diagonal increases. O contributes -1. Occupied-cell rejection occurs before any of these updates, preserving the invariant that each counter equals the signed sum of its corresponding occupied cells.

## 11. Detailed Dry Runs

### Example A: X wins across a row

For N=3, `R0`, `C0`, `D` and `A` are the first row, first column, main-diagonal and anti-diagonal totals.

| Move | Player / cell | Board (rows) | R0 | C0 | D | A | Status / next player |
|---:|---|---|---:|---:|---:|---:|---|
| 1 | X (0,0) | `X.. / ... / ...` | +1 | +1 | +1 | 0 | In progress / O |
| 2 | O (1,0) | `X.. / O.. / ...` | +1 | 0 | 0 | 0 | In progress / X |
| 3 | X (0,1) | `XX. / O.. / ...` | +2 | 0 | +2 | 0 | In progress / O |
| 4 | O (1,1) | `XX. / OO. / ...` | +2 | -1 | +1 | -1 | In progress / X |
| 5 | X (0,2) | `XXX / OO. / ...` | +3 | -1 | +1 | +1 | X wins; no next turn |

At move 5, the updated first-row total is +3, equal to N; no row scan is needed.

### Example B: Invalid occupied-cell attempt

After X has played `(0,0)`, O attempts `(0,0)`. `Board.place` sees the non-empty cell and raises before writing or updating counters. Move count remains 1, current player remains O, and history is unchanged.

### Example C: Draw

The sequence `(0,0),(0,1),(0,2),(1,1),(1,0),(1,2),(2,1),(2,0),(2,2)` fills a 3 × 3 board without completing a row, column or diagonal. The ninth valid move sets `DRAW` instead of advancing a turn.

## 12. OOP Principles

- **Encapsulation:** the board owns cell and counter mutations; the game owns turn/status changes. Callers use `play`, not raw counter updates.
- **Abstraction:** `Board` and `Game` expose game-oriented operations while hiding counter bookkeeping.
- **Composition:** `Game` contains a board and a history of move values.
- **Association:** the game refers to two player objects; each move carries a symbol.
- **Inheritance and polymorphism:** not needed for the rules. The design does not create piece/player subclasses without distinct behavior.

## 13. SOLID Principles

- **Single Responsibility:** `Board` handles cells and line counters; `Game` handles turns and lifecycle; `Player` and `Move` hold validated data.
- **Open-Closed:** new user interfaces or AI clients can use `Game.play` without changing board logic. New win rules such as K-in-a-row would require a deliberate rule abstraction or board-counter changes; the current implementation is specifically N-in-a-row.
- **Liskov Substitution:** no inheritance hierarchy is present, so LSP is not directly exercised.
- **Interface Segregation:** the board and game APIs are small and specific; no broad interface is added for a single implementation.
- **Dependency Inversion:** the game depends on the concrete `Board` because it is the only required board implementation. A board protocol would be justified if multiple board types were introduced.

## 14. Design Patterns

No GoF pattern is needed. The implementation uses entity/value-object modeling and composition. A Strategy pattern could be useful if multiple win evaluators or AI decision policies were introduced, but adding it to one fixed N-in-a-row rule would add indirection without benefit.

### Brute-force versus optimized win detection

| Approach | Per-move win check | Extra state | Trade-off |
|---|---:|---:|---|
| Scan selected row/column and applicable diagonals | O(N) | O(N²) board only | Straightforward and easy to generalize; does repeated reads. |
| Scan all possible board lines | O(N²) | O(N²) board only | Simplest global checker but repeats substantial work. |
| Signed row/column/diagonal counters (implemented) | O(1) | O(N) counters | Fast for two players and N-in-a-row; counters rely on validated alternating moves and are less suited to arbitrary K-in-a-row rules. |

## 15. Time and Space Complexity

Let N be board width/height and M be the number of accepted moves (`M ≤ N²`).

| Operation | Time | Space / notes |
|---|---:|---|
| Validate/place one move | O(1) | O(1) extra; direct cell access and at most four counter updates. |
| Win detection | O(1) | Checks four counters only. |
| Read one cell | O(1) | No copy of the board. |
| Check full board | O(1) | Move count equals N². |
| Render board | O(N²) | Output string contains every cell. |
| Restart | O(N²) | Recreates the cell matrix; counter reset is O(N). |
| Game storage | O(N² + M) = O(N²) | Board cells plus move history and O(N) counters. |

## 16. Edge Cases and Error Handling

- Non-positive, non-integer and boolean board sizes are rejected.
- Exactly two players, unique IDs, and one X plus one O are required.
- Non-integer/bool/out-of-range coordinates and non-enum symbols are rejected before mutation.
- Occupied cells are rejected without advancing turns or changing counters/history.
- A winning move is terminal; a draw is detected only after checking that the move did not win.
- Restart with a symbol not assigned to a player fails before resetting the current game.
- A 1 × 1 board is valid; the first move wins immediately.

## 17. Repository Structure

```text
tic-tac-toe/
├── README.md
├── tic_tac_toe.py
├── main.py
└── tests/
    └── test_tic_tac_toe.py
```

The implementation is self-contained; no additional modules are needed. `main.py` demonstrates a deterministic win, and the test module uses only `unittest`.

## 18. How to Run

From this directory:

```bash
python main.py
```

## 19. Testing

```bash
python -m unittest discover -s tests -v
```

The tests cover bounds and occupancy, turn order, row/column/both diagonal wins, either winner, draws, post-completion protection, restart behavior, custom board sizes, player validation, rendering and counter non-mutation after rejection. No coverage percentage is claimed.

## 20. Example Input and Output

The demo uses the move sequence `(0,0),(1,0),(0,1),(1,1),(0,2)`:

```text
X | X | X
O | O | .
. | . | .
Winner: Player 1 (X)
Status: x_won
```

## 21. Design Trade-offs and Limitations

The counter method is optimized for two players, a square board and a win requiring the full N cells of a row, column or diagonal. It does not implement arbitrary K-in-a-row, wraparound lines, gravity, undo or move history replay. Game methods are not synchronized for simultaneous remote moves; an online game should serialize actions and validate a turn/version atomically. AI and persistence are intentionally outside the core game model.

## 22. Future Improvements

- Add an AI player as a separate move-selection component. A minimax AI is practical for small boards; alpha-beta pruning reduces explored branches, while larger boards need heuristics.
- Add an injectable winning-rule strategy for K-in-a-row or variant boards; ensure its complexity is documented.
- Add undo by storing reversible counter deltas with each move, or rebuild counters from history.
- Add a game service/API with turn numbers, idempotent move IDs and optimistic version checks for concurrent clients.
- Persist game, player, move and status records for reconnect/replay.
- Add deterministic seeded tournament simulations without coupling randomness into the board rules.

### AI and concurrency considerations

The core game is deterministic. An AI can inspect legal empty cells and return a proposed coordinate; `Game.play` remains the sole authority for validation. For a networked game, concurrent requests should include the expected turn/version and be serialized under a lock or conditional database update. A stale request must be rejected rather than applied out of order.

## 23. Interview Questions and Answers

### Beginner

1. **What does the Board class own?** The N × N cells and the counters derived from accepted placements.
2. **What does Game own?** Players, turn, status, winner and accepted move history.
3. **Why use an enum for symbols?** It limits symbols to X/O and gives each a numeric sign for counters.
4. **Why are coordinates zero-based?** They align directly with Python list indexes.
5. **What is a draw?** The board is full and no player has completed a winning line.
6. **What happens on an occupied-cell move?** The board raises before mutation; turn and history stay unchanged.

### Intermediate

7. **How does the optimized win test work?** Add +1/-1 to row, column and relevant diagonal counters; an absolute total N means all N cells match.
8. **Why does the sum criterion require two players?** With only ±1 values, only N identical signs can produce magnitude N; extra symbol values break that simple proof.
9. **What is the win-detection complexity?** O(1) per move, independent of N.
10. **Why keep the cell matrix if counters exist?** It validates occupied cells and supports rendering and cell queries; counters only answer line completion efficiently.
11. **Why check winning status before full-board draw?** A final move can fill the board and complete a line; the win must take precedence.
12. **Why return a Move value?** It gives callers a stable description of the accepted action without exposing mutable board internals.
13. **Why return moves as a tuple?** Callers receive a read-only history snapshot rather than the game's mutable list.
14. **How does restart avoid partial reset on bad input?** It validates the optional symbol before clearing any board or game state.

### Advanced and trade-offs

15. **Why not scan after each move?** Scanning a row/column costs O(N); counters trade O(N) extra space for O(1) updates/checks.
16. **Can the counters detect K-in-a-row for K < N?** Not generally; mixed signs can obscure contiguous segments, so segment-aware tracking or scanning is needed.
17. **Could row counters be maintained per player instead of signed?** Yes, but it stores more values; separate counts are clearer when extending variants.
18. **Can both players win at once?** Not through legal `Game.play`: the game stops at the first win. Direct external board mutation is outside the game workflow.
19. **How would you support undo?** Record the affected counters and cell per move, then reverse them; alternatively rebuild from move history at O(M).
20. **What is the storage complexity?** O(N²) for cells/history and O(N) for counters.
21. **Why no player subclasses?** Players differ only by identity and symbol; subclasses would not add behavior.
22. **When would a win-rule strategy help?** When multiple variants (N-in-row, K-in-row, irregular boards) must coexist.

### Failure, concurrency and production

23. **What if two remote moves arrive simultaneously?** Serialize them and require a turn/version token so only the current turn is committed.
24. **Would a thread lock be enough for a multi-server game?** No; it protects one process only. Shared persistence needs transactions or a distributed coordination mechanism.
25. **How do you prevent duplicate network moves?** Use a client move ID and store it idempotently with the game version.
26. **How would you persist games?** Store game status/current player and ordered moves; derive or persist counters with validation/recovery rules.
27. **How would you build an AI?** Keep move choice separate; use minimax for small boards and alpha-beta pruning or heuristics for larger state spaces.
28. **What is the minimax challenge?** The game tree grows exponentially with empty cells, so pruning and board-size limits matter.
29. **How would you support spectators?** Publish accepted move events after committing the new version; subscribers render the same deterministic history.
30. **What should be tested beyond happy paths?** Every terminal rule, invalid move non-mutation, restart correctness, custom sizes and stale/concurrent turn rejection at a service boundary.
31. **Does the design implement an AI?** No; it exposes a clean `play` boundary for a future AI/player adapter.
32. **Does it support arbitrary winning conditions?** No. It implements N consecutive cells only along complete rows, columns and the two diagonals.
