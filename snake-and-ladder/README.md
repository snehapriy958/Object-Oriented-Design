# Snake and Ladder

## 1. Project Overview

This folder contains two related but distinct solutions: a deterministic-capable multi-player Snake and Ladder game simulation, and a breadth-first search solver for the minimum number of dice throws on a configured board. The simulation models turns and player positions. The solver models board positions as graph vertices and answers a shortest-path question; it does not simulate players or random game outcomes.

## 2. Problem Statement

Model a configurable linear board with snakes and ladders. Multiple players take turns rolling a die, moving by the result, following any jump chain, and winning only when they reach the final square exactly. Validate the jump configuration, including cycles. Separately, compute the minimum number of throws from the start to the finish under a chosen die size.

## 3. Functional Requirements

- Configure a final square, snakes, ladders, at least two players and an N-sided die.
- Inject a dice roll source or seed so game tests are deterministic.
- Rotate player turns in FIFO order.
- Apply exact-finish semantics: overshooting leaves a player at the same position.
- Follow chained jumps and record the path.
- Detect a winner and reject turns after the game ends.
- Validate jump endpoints, directions, duplicate starts and cyclic configurations.
- Run BFS to find minimum throws, applying the same jump resolution and exact-finish rule.

## 4. Non-Functional Requirements

- **Implemented:** explicit configuration validation, deterministic dependency injection, bounded turn operations and O(V·D) BFS after jump preprocessing.
- **Not implemented:** persistent games, online multiplayer synchronization, variable dice probabilities, multiple dice, extra-turn rules, or shortest-path plans with player-specific strategy.

## 5. Assumptions and Business Rules

- The board squares are numbered 1 through `final_square`. Position 0 means the player is before square 1.
- The final square must be at least 2. At least two players are required; player IDs must be unique and all players begin at position 0.
- Snake starts and ladder starts are in the interior squares 2 through `final_square - 1`; a snake ends at a lower on-board square and a ladder ends at a higher on-board square. A ladder may end at the final square.
- At most one jump starts at a given square. A jump chain follows each landing jump until reaching a square with no outgoing jump. Cycles are rejected during board construction.
- If a die roll would move past the final square, the player stays at their prior position; a later exact roll may win.
- Dice sides are uniformly distributed by the default seeded `random.Random` implementation; injected roll sources must return an integer from 1 through the configured number of sides.
- The BFS solver uses the same exact-finish and chained-jump semantics but chooses graph edges to minimize the number of throws. It does not account for probability or other players.

## 6. Approach and Design Thinking

### Game simulation model

`Game` owns players, a FIFO turn queue, board, injected die, status, winner and turn history. `Board` owns the jump map and resolves chained jumps. `Dice` provides one validated roll and isolates randomness behind an injectable callable. `Player` is an immutable value; after a turn, the game replaces that player's value with an updated position.

The turn queue is a `collections.deque` of player IDs. The ID at the front is current. After a non-winning turn, `rotate(-1)` moves that ID to the back in O(1), producing round-robin turns. On a win, the queue is not rotated and further turns are prohibited.

### Jump validation and chained jumps

Each square has at most one outgoing jump, so jumps form a directed graph with out-degree at most one. The board validates types, ranges, direction and duplicate start squares. It then walks each unresolved chain and memoizes the terminal destination for all visited starts. Revisiting a node in the current path is a cycle and rejects the board. Memoization makes a later final-position lookup O(1). The game separately records the traversed path for an explanation/result; this costs O(L) where L is the chain length.

### Separate shortest-path problem

For BFS, each position from 0 through the final square is a vertex. From position `p`, each die face `d` creates an edge to `resolve(p + d)` if `p + d` does not overshoot. A ladder or snake chain is applied before considering the destination vertex. Every edge has unit cost (one throw), so BFS explores positions in increasing throw count. The first time the destination is reached gives the minimum number of throws. This is a graph optimization problem, not a simulation: it does not roll randomly or rotate players.

## 7. UML Class Diagram

```mermaid
classDiagram
    class Player {
      +player_id: str
      +name: str
      +position: int
    }
    class Jump {
      +start: int
      +end: int
    }
    class Snake
    class Ladder
    class Board {
      +final_square: int
      -jumps: dict[int,int]
      -resolved_destinations: dict[int,int]
      +resolve_position(position) int
      +jump_path(position) tuple
    }
    class Dice {
      +sides: int
      -roll_source: Callable
      +roll() int
    }
    class TurnResult {
      +player_id: str
      +roll: int
      +start_position: int
      +tentative_position: int
      +final_position: int
      +jump_path: tuple
      +won: bool
    }
    class Game {
      -players: dict
      -turn_queue: deque
      -status: GameStatus
      -winner: Player
      -history: list[TurnResult]
      +play_turn() TurnResult
    }
    class MinimumThrowsSolver {
      +min_throws(board, dice_sides) int?
    }
    Jump <|-- Snake
    Jump <|-- Ladder
    Board "1" *-- "0..*" Snake : configures
    Board "1" *-- "0..*" Ladder : configures
    Game "1" *-- "1" Board : uses
    Game "1" *-- "1" Dice : injects
    Game "1" o-- "2..*" Player : turn queue
    Game "1" *-- "0..*" TurnResult : history
    MinimumThrowsSolver ..> Board : uses jump graph
```

`Jump` is a shared immutable data shape; the constructor enforces the direction rules specific to `Snake` and `Ladder`.

## 8. Class-by-Class Explanation

| Class | Responsibility and relationships |
|---|---|
| `Player` | Immutable player ID/name/position. The game replaces the value on movement and stores players by ID. |
| `Jump` | Immutable start/end pair shared by jump types. |
| `Snake` | A downward jump; `Board` validates `end < start`. |
| `Ladder` | An upward jump; `Board` validates `end > start`. |
| `Board` | Validates configuration, builds start-to-end and resolved-destination maps, exposes jump lookup and paths. |
| `Dice` | Generates seeded pseudo-random rolls by default or calls an injected source; validates every result. |
| `Game` | Composes board and dice, tracks the FIFO player queue, exact movement, status, winner and immutable turn results. |
| `TurnResult` | Captures one roll, tentative/final square, traversed jump path and winning status. |
| `MinimumThrowsSolver` | Independent BFS algorithm over position vertices; does not change player/game state. |
| `GameStatus` | Enum distinguishing ongoing play from a completed win. |
| Domain errors | `InvalidConfigurationError` and `GameFinishedError` make invalid setup and post-game operations explicit. |

## 9. System Workflow

### Game turn

```mermaid
sequenceDiagram
    participant Caller
    participant Game
    participant Queue as Turn deque
    participant Dice
    participant Board
    Caller->>Game: play_turn()
    Game->>Queue: peek front player ID
    Game->>Dice: roll()
    Dice-->>Game: validated 1..sides value
    Game->>Game: compute tentative position
    alt overshoots finish
        Game->>Game: keep prior position
    else within board
        Game->>Board: jump_path and resolve_position
        Board-->>Game: chain and stable destination
    end
    Game->>Game: update player and append TurnResult
    alt wins
        Game->>Game: set winner and WON
    else
        Game->>Queue: rotate front player to back
    end
    Game-->>Caller: TurnResult
```

### Game state flow

```mermaid
flowchart TD
    A[Current player at queue front] --> B[Injected die rolls]
    B --> C{Would roll overshoot?}
    C -- Yes --> D[Remain at current position]
    C -- No --> E[Land on tentative square]
    E --> F[Follow all chained jumps]
    D --> G{At final square?}
    F --> G
    G -- Yes --> H[Set winner; finish game]
    G -- No --> I[Rotate deque to next player]
```

### BFS graph construction

```mermaid
flowchart LR
    P0((0)) --> P1((1))
    P0 --> P2((2))
    P0 --> P3((3))
    P3 -. ladder 3 to 8 .-> P8((8))
    P2 --> P4((4))
    P8 --> PN((N))
```

Each possible die outcome creates a directed edge. A jump is resolved before the BFS enqueues the resulting vertex; the diagram illustrates only a few edges, not every die face.

## 10. Implementation and Method-by-Method Explanation

- `Dice.__init__` validates sides and exclusive use of a seed versus injected source. `roll` requests a result and validates its type/range.
- `Board.__init__` validates final square, jump object type, start/destination bounds, direction and unique start squares, then resolves all jump chains.
- `Board._validate_and_resolve_jumps` uses per-path membership plus memoized resolved destinations to reject cycles and cache the terminal square for each chain node.
- `Board.resolve_position` validates the position and returns the cached stable destination in O(1).
- `Board.jump_path` follows each configured edge and returns the encountered squares; cycle safety follows from constructor validation.
- `Game.__init__` validates at least two unique players starting at position 0 and initializes the deque in supplied order.
- `Game.play_turn` peeks at the front ID, rolls, applies exact finish, resolves jumps when within bounds, replaces the immutable player value, records a `TurnResult`, and either records a win or rotates the queue.
- `MinimumThrowsSolver.min_throws` starts with distance zero at vertex 0, explores all non-overshooting die outcomes, resolves jumps before visitation, and returns as soon as the destination is discovered. It returns `None` when no route exists.

The game and BFS share the board's validated jump map and resolver, but have separate control flows and goals. Simulation consumes a roll source and mutates one player's position; BFS explores alternative rolls to optimize throw count and mutates no game state.

## 11. Detailed Dry Runs

### Game simulation example

Board final square is 12, ladder 2→8, snake 10→4, and die outcomes are injected as 2, 4, 6. Players A and B start at position 0.

| Turn | Queue before | Roll | Tentative | Jump chain | Final position | Queue/state after |
|---:|---|---:|---:|---|---:|---|
| 1 | A, B | 2 | 2 | 2→8 | A=8 | B, A; in progress |
| 2 | B, A | 4 | 4 | none | B=4 | A, B; in progress |
| 3 | A, B | 6 | 14 (overshoot) | none | A stays 8 | B, A; in progress |

This shows a chained resolution point and exact-finish rule. If A later lands exactly on 12, A wins and the queue is no longer rotated.

### BFS shortest-throws dry run

Use final square N=10, die faces 1–6, and no jumps. Graph vertices are positions 0 through 10. From each p, directed edges go to `p+1 ... p+6` where the target is at most 10.

| BFS layer / throws | Frontier positions | Example expansion | Result |
|---:|---|---|---|
| 0 | `{0}` | From 0, enqueue 1, 2, 3, 4, 5, 6 | Distance 0 at start |
| 1 | `{1,2,3,4,5,6}` | From 4, roll 6 reaches 10 | Destination discovered at distance 2 |
| 2 | `{7,8,9,10,...}` | Search can stop once 10 is found | Minimum is 2 throws |

With a ladder 2→8 and snake 8→4, the edge for rolling 2 from position 0 resolves to vertex 4, because chained jumps are applied before BFS visitation. This shortest path calculation does not assert that a random player will choose those rolls.

## 12. OOP Principles

- **Abstraction:** `Dice` abstracts randomness; `Board` abstracts square and jump rules; `Game` abstracts turns and lifecycle.
- **Encapsulation:** the jump map, player map, deque and history are private; callers receive immutable snapshots.
- **Inheritance:** `Snake` and `Ladder` share the `Jump` data shape. Their behavioral difference is validated by the board.
- **Polymorphism:** the injected dice callable can supply deterministic or random outcomes through the same `roll()` behavior.
- **Composition:** `Game` owns/uses a board, die, player collection and history.
- **Association:** snakes and ladders correspond to numbered board squares; turn results refer to players by ID.

## 13. SOLID Principles

- **Single Responsibility:** `Dice` rolls, `Board` validates/resolves jumps, `Game` runs player turns, and `MinimumThrowsSolver` computes shortest paths.
- **Open-Closed:** new dice sources can be injected without changing the game. New jump semantics would require intentional validation/resolution changes; the current model is explicit about snake and ladder directions.
- **Liskov Substitution:** `Snake` and `Ladder` share the immutable `Jump` shape, but direction constraints are additional construction rules rather than overridden behavior.
- **Interface Segregation:** game depends on a small dice operation, represented here by a `Dice` wrapper and injectable callable.
- **Dependency Inversion:** game receives its board and dice rather than constructing random rolls internally, enabling deterministic tests.

## 14. Design Patterns

Dependency injection is used for the die source. The `deque` implements round-robin queue-based scheduling. BFS is the graph traversal algorithm for the separate minimum-throws query. No additional GoF pattern is needed; a strategy interface for multiple jump policies or dice rules would be premature here.

### Game simulation versus shortest-path solver

| Aspect | Game simulation | BFS solver |
|---|---|---|
| State | Player positions, winner, queue and history | Visited positions and distances |
| Roll behavior | One injected random/deterministic roll per active turn | Enumerates every possible face as an edge |
| Goal | Advance turns and identify a winner | Minimize number of throws to destination |
| Side effects | Updates one player's position/history | No player or game mutation |
| Algorithm | Queue rotation and jump resolution | BFS over an unweighted directed graph |

## 15. Time and Space Complexity

Let `N` be the final square, `J` the number of jumps, `L` the maximum chain length, `P` players and `D` die sides.

| Operation | Complexity | Notes |
|---|---:|---|
| Board validation and resolution preprocessing | O(J) average time, O(J) space | Each jump start is memoized once; cycle detection walks unresolved chains. |
| Dice roll | O(1) | One random/source call and a range check. |
| Game turn | O(L) time, O(L) result path | Position update and queue rotation are O(1); returning path lists each jump. |
| Queue rotation | O(1) | `deque.rotate(-1)` rotates one element. |
| BFS minimum throws | O(N·D) time, O(N) space | O(N+1) vertices, at most D outgoing roll edges per vertex; jump resolution is O(1) from preprocessing. |
| Player lookup/update | O(1) average | Dictionary keyed by ID. |

If probabilities or weighted costs are introduced, ordinary BFS no longer solves the corresponding weighted shortest path; Dijkstra's algorithm or another appropriate method may be needed.

## 16. Edge Cases and Error Handling

- Final square below 2, invalid dice sides/results, fewer than two players, duplicate IDs and nonzero starting positions are rejected.
- Jump starts must be interior positions; destinations must be on the board; snakes go down and ladders go up.
- Duplicate jump starts are rejected, including a snake and ladder sharing a start.
- Directed jump cycles are rejected during Board construction. Chained jumps terminate at a non-start square or the destination.
- An overshoot leaves the player where they were and does not trigger a jump.
- A player who reaches the final square exactly wins; additional turns raise `GameFinishedError`.
- BFS skips overshoot edges and returns `None` if the destination is unreachable under the configured die and jump map.
- Injected dice values are range-checked before player position changes.

## 17. Repository Structure

```text
snake-and-ladder/
├── README.md
├── snake_and_ladder.py
├── main.py
└── tests/
    └── test_snake_and_ladder.py
```

The game and BFS solver share one implementation module so the board/jump rules have a single source of truth. The solver remains a separate class and algorithm. No additional module is needed for this scope.

## 18. How to Run

From this directory:

```bash
python main.py
```

## 19. Testing

```bash
python -m unittest discover -s tests -v
```

The suite covers dice boundaries/injection, turn rotation, exact finish and overshoot, snakes, ladders, chained jumps, cycle and configuration rejection, winners, terminal protection, history and BFS results/unreachable routes. Tests use fixed roll sequences and no sleeps.

## 20. Example Input and Output

The demonstration uses a 20-square board, fixed rolls, a ladder at 3→11 and a snake at 17→7. Output begins:

```text
P1 rolled 3: 0 -> 11; jumps=(3, 11)
P2 rolled 4: 0 -> 4; jumps=()
P1 rolled 6: 11 -> 7; jumps=(17, 7)
...
Winner: Ravi
Minimum throws on this board (shortest-path model): 2
```

The BFS value is calculated from the actual configured board and die size; it is a mathematical minimum, not the observed number of random turns in a game.

## 21. Design Trade-offs and Limitations

The board is a one-dimensional track. Every jump start has one outgoing edge; multiple jumps at the same square are rejected. Chained jumps are followed immediately until stable, which is a documented variant rule. The simulation models no extra turn for rolling the maximum, no consecutive doubles, no probability weighting and no tournament. It does not persist state or synchronize simultaneous players. The BFS solver finds minimum throws for a single ideal player and does not optimize win probability or account for opponents.

## 22. Future Improvements

- Support configurable extra-turn and dice rules through an explicit rules object.
- Add a game service with optimistic turn versions and idempotent commands for online play.
- Add a graphical/client layer without moving game rules into UI code.
- Extend the BFS solver to weighted outcomes or expected-value analysis using suitable graph algorithms.
- Add board serialization and replay from turn history.
- Add property-based generation for valid acyclic jump maps and invariant checking.

### Alternative approaches

- A Python list can hold players and use an index modulo P; a deque makes the queue-based round-robin semantics direct and rotates in O(1).
- Jump resolution could follow the map on every roll; memoized terminal destinations speed repeated lookup at the cost of O(J) extra memory.
- A recursive cycle detector is concise but can hit recursion limits for long chains; the implementation uses an iterative path walk.
- A Monte Carlo simulator answers expected game length/probability questions, not minimum throws. BFS answers the shortest-path question exactly for an unweighted graph.

## 23. Interview Questions and Answers

### Beginner

1. **What is a snake?** A directed move from a higher square to a lower square.
2. **What is a ladder?** A directed move from a lower square to a higher square.
3. **What does position 0 represent?** A player before square 1, before their first successful movement.
4. **What is the exact-finish rule?** A roll past the final square leaves the player in place.
5. **How are turns ordered?** A deque holds player IDs; the front player acts, and a non-winner rotates to the back.
6. **Why inject dice rolls?** Tests can control outcomes exactly without depending on random luck.

### Intermediate

7. **How is a winning turn detected?** The resolved final position equals the board's final square.
8. **How are chained jumps handled?** Follow the destination if it is another jump start until reaching a stable square.
9. **How does the board prevent a jump cycle?** It tracks nodes in the current unresolved path and rejects a revisit.
10. **Why allow only one jump per start?** A position then has a deterministic outgoing edge, making resolution unambiguous.
11. **How are player positions updated if Player is immutable?** The game replaces the Player value in its ID map.
12. **What happens to turn order after a win?** It is not rotated; the game becomes terminal and rejects further turns.
13. **Why use a dictionary for players?** It gives average O(1) lookup/update by stable ID.
14. **What does BFS compute here?** Minimum edge count, equivalent to minimum die throws when every roll has unit cost.
15. **Why is BFS separate from simulation?** Simulation consumes one roll and mutates a player; BFS enumerates possibilities without mutation to optimize a path.

### Advanced algorithms and trade-offs

16. **What are BFS vertices?** Positions 0 through N after all jumps are resolved.
17. **What are BFS edges?** For each die face d, an edge from p to resolved(p+d) if the roll does not overshoot.
18. **Why does first discovery yield the minimum throws?** BFS explores all vertices at distance k before vertices at distance k+1 in an unweighted graph.
19. **What is BFS complexity?** O(N·D) time and O(N) visited/queue space, after O(J) jump preprocessing.
20. **Could BFS use a visited set instead of a distance map?** Yes, if only minimum count is needed, but the distance map also stores layer depth and avoids a separate count structure.
21. **How would weighted dice probabilities change the solver?** Minimum-throw count remains unweighted, but minimum expected cost/probability needs weighted or stochastic shortest-path methods.
22. **Can cycles exist in a one-outgoing-edge jump graph?** Yes, mixed ladders and snakes can form a directed cycle; the board rejects them.
23. **Why memoize jump destinations?** Repeated game/BFS landings can resolve in O(1) instead of traversing a chain each time.
24. **What is the trade-off of recording jump paths?** Better explanation and auditability, at O(L) per turn and O(L) result storage.

### Failure, concurrency and production

25. **What if the injected die returns zero?** `Dice.roll` rejects it before the player's position is changed.
26. **What if a jump points off board?** Board construction rejects the configuration.
27. **How would online turns avoid races?** Require an expected game version and atomically compare/update the current player and position.
28. **Is a thread lock sufficient across servers?** No; use database transactions or distributed coordination for shared game state.
29. **How would you replay a game?** Persist ordered rolls and outcomes, then deterministically apply the same rules/configuration.
30. **How would you support custom rules?** Add a rules component for overshoot, extra turns and jump timing; test each rule independently.
31. **Could a player land on the finish then be moved by a jump?** The model permits a ladder destination at finish, but a jump cannot start at finish; resolution is complete before winner evaluation.
32. **What is the difference between shortest path and likely outcome?** Shortest path assumes the best sequence of rolls; probability analysis considers the distribution of all possible rolls.
33. **Why is overshoot omitted from BFS edges?** It is a self-loop at the same position and cannot improve a shortest path.
34. **How might board state be persisted?** Store board configuration separately from per-game player positions, queue order, rolls and winner status.
