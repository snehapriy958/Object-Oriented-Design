"""Generate the repository's self-contained portfolio SVG illustrations."""

from __future__ import annotations

from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parent
BG = "#080E1B"
PANEL = "#111C30"
CYAN = "#22D3EE"
VIOLET = "#A78BFA"
TEXT = "#E2E8F0"
MUTED = "#94A3B8"
GREEN = "#10B981"
BORDER = "#23344D"


def text(x: int, y: int, value: str, size: int = 16, color: str = TEXT, weight: int = 400) -> str:
    return f'<text x="{x}" y="{y}" fill="{color}" font-family="Inter,Segoe UI,Arial,sans-serif" font-size="{size}" font-weight="{weight}">{escape(value)}</text>'


def rect(x: int, y: int, w: int, h: int, fill: str = PANEL, rx: int = 14, stroke: str = BORDER) -> str:
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}"/>'


def line(x1: int, y1: int, x2: int, y2: int, color: str = BORDER, width: int = 2, dash: str = "") -> str:
    extra = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<path d="M{x1} {y1} L{x2} {y2}" fill="none" stroke="{color}" stroke-width="{width}"{extra}/>'


def shell(title: str, desc: str, body: str, width: int = 1120, height: int = 440) -> str:
    # A subtle grid is decorative only; essential information remains SVG text and README text.
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">
<title id="title">{escape(title)}</title><desc id="desc">{escape(desc)}</desc>
<defs><linearGradient id="accent" x1="0" x2="1"><stop stop-color="{CYAN}"/><stop offset="1" stop-color="{VIOLET}"/></linearGradient>
<pattern id="grid" width="32" height="32" patternUnits="userSpaceOnUse"><path d="M32 0H0V32" fill="none" stroke="#16253A" stroke-width="1"/></pattern></defs>
<rect width="{width}" height="{height}" rx="22" fill="{BG}"/><rect width="{width}" height="{height}" rx="22" fill="url(#grid)" opacity=".64"/>
{body}</svg>'''


def save(name: str, title: str, desc: str, body: str, width: int = 1120, height: int = 440) -> None:
    (OUT / name).write_text(shell(title, desc, body, width, height), encoding="utf-8")


def hero() -> None:
    b = [
        '<path d="M600 55H755V105H830M600 105H730V205H805M600 155H760V300H825" fill="none" stroke="#24415A" stroke-width="2"/>',
        '<circle cx="755" cy="55" r="4" fill="#22D3EE"/><circle cx="830" cy="105" r="4" fill="#A78BFA"/><circle cx="805" cy="205" r="4" fill="#22D3EE"/>',
        text(70, 80, "SOFTWARE ENGINEERING PORTFOLIO", 13, CYAN, 700),
        '<text x="66" y="158" font-family="Inter,Segoe UI,Arial,sans-serif" font-size="62" font-weight="800" fill="url(#accent)">OOPS &amp; LLD</text>',
        text(72, 205, "THE SYSTEM DESIGN ENGINEERING LAB", 21, TEXT, 700),
        text(72, 252, "Design. Build. Test. Engineer.", 20, MUTED, 500),
        text(72, 301, "From Objects to Scalable Systems", 18, TEXT, 500),
        text(72, 356, "ENGINEERED BY SNEHA KUMARI", 13, CYAN, 700),
        rect(790, 64, 260, 102, "#101D31", 14, "#31506C"), text(812, 94, "OrderService", 15, TEXT, 650),
        line(812, 106, 1025, 106, CYAN, 2), text(812, 132, "+ place_order()", 13, MUTED),
        rect(700, 220, 152, 72), text(718, 250, "Payment", 14, TEXT, 650), text(718, 274, "<<strategy>>", 11, VIOLET),
        rect(910, 220, 152, 72), text(928, 250, "Delivery", 14, TEXT, 650), text(928, 274, "<<service>>", 11, CYAN),
        line(850, 165, 775, 219, CYAN), line(927, 165, 975, 219, VIOLET),
        '<circle cx="680" cy="120" r="5" fill="#10B981"/><circle cx="1080" cy="335" r="5" fill="#22D3EE"/>',
        text(70, 408, "20 SYSTEMS  ·  PYTHON  ·  TESTED DESIGNS  ·  ENGINEERING TRADE-OFFS", 12, MUTED, 600),
    ]
    save("hero-banner.svg", "OOPS and LLD — The System Design Engineering Lab", "A software engineering portfolio presenting twenty object-oriented and low-level design systems, authored by Sneha Kumari.", "".join(b), 1120, 440)


def metrics() -> None:
    vals = [("20", "IMPLEMENTED SYSTEMS", CYAN), ("405", "PASSING TESTS", GREEN), ("8", "IMPLEMENTED PATTERN FAMILIES", VIOLET), ("1,244", "DOCUMENTED INTERVIEW Q&As", CYAN), ("60", "PYTHON SOURCE FILES", GREEN)]
    b = [text(46, 50, "ENGINEERING AT A GLANCE", 13, CYAN, 700), text(46, 83, "Measured from the checked-in project folders", 17, MUTED)]
    for i, (v, label, color) in enumerate(vals):
        x = 44 + i * 214
        b += [rect(x, 115, 196, 188), f'<rect x="{x}" y="115" width="196" height="4" rx="2" fill="{color}"/>', text(x + 18, 194, v, 40, TEXT, 750), text(x + 18, 236, label, 11, color, 700), text(x + 18, 270, "REPOSITORY AUDIT", 10, MUTED, 500)]
    b += [text(46, 350, "405 = 19 prior suites (370) + scheduler suite (35); every suite passed independently.", 14, TEXT, 500),
          text(46, 380, "Pattern families are counted only where implementation and project documentation support the pattern.", 12, MUTED)]
    save("engineering-metrics.svg", "Verified engineering metrics", "Twenty systems, 405 passing tests, eight implemented pattern families, 1,244 documented interview questions and answers, and sixty Python files.", "".join(b), 1120, 410)


SYSTEMS = [
    ("01", "Parking Lot", "Allocation · pricing"), ("02", "Library", "Copies · FIFO holds"), ("03", "LRU Cache", "Hash map · DLL"), ("04", "Vending Machine", "Finite state"),
    ("05", "Tic-Tac-Toe", "Game state · rules"), ("06", "Snake & Ladder", "Queue · BFS"), ("07", "Logger", "Filter chain"), ("08", "Notifications", "Workers · retries"),
    ("09", "Elevator", "LOOK · dispatch"), ("10", "ATM", "Transactions · cash"), ("11", "Splitwise", "Ledger · splits"), ("12", "Movie Booking", "Seat holds"),
    ("13", "Food Delivery", "Order events"), ("14", "Car Rental", "Intervals"), ("15", "Rate Limiter", "Quota algorithms"), ("16", "LFU Cache", "Frequency buckets"),
    ("17", "Chess", "Move validation"), ("18", "Ride Booking", "Matching · pricing"), ("19", "In-Memory FS", "Composite tree"), ("20", "Task Scheduler", "Heaps · workers"),
]
ICONS = [
    '<path d="M2 14h20l-2-6H7l-3 6zm2 0v4h3v-4m11 0v4h3v-4"/>',
    '<path d="M4 3h13a3 3 0 0 1 3 3v15H7a3 3 0 0 1-3-3V3zm3 0v18m3-13h7m-7 4h7"/>',
    '<circle cx="5" cy="12" r="3"/><circle cx="19" cy="6" r="3"/><circle cx="19" cy="18" r="3"/><path d="m8 11 8-4m-8 6 8 4"/>',
    '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8m-8 4h8m-8 4h5"/>',
    '<path d="M3 3h6v6H3zm12 0h6v6h-6zM3 15h6v6H3zm12 0h6v6h-6zM9 6h6m-9 3v6m12-6v6m-9 3h6"/>',
    '<path d="M3 18h18M5 17l4-7 4 5 5-10 3 3"/>',
    '<path d="M4 5h16M4 10h11M4 15h16M4 20h9"/>',
    '<path d="M6 18h12l-1-9a5 5 0 0 0-10 0l-1 9zm-2 2h16m-8-17V1"/>',
    '<rect x="5" y="2" width="14" height="20" rx="3"/><path d="M8 7h8m-8 4h8M12 18v-2m0-2 2 2-2 2-2-2"/>',
    '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18m-13 5h4"/>',
    '<circle cx="6" cy="7" r="3"/><circle cx="18" cy="17" r="3"/><path d="M9 8c5 0 2 8 6 8"/>',
    '<path d="M3 6h18v12H3zM7 6v3m10-3v3M7 15v3m10-3v3"/><path d="M8 12h8"/>',
    '<path d="M4 16h16l-2-7h-9l-3 7zm2 0v3h3v-3m8 0v3h3v-3"/><path d="M2 7h4m12 0h4"/>',
    '<path d="M3 15h18l-2-6H7l-3 6zm2 0v4h3v-4m10 0v4h3v-4"/><circle cx="7" cy="7" r="2"/>',
    '<path d="M4 20V4m0 16h17M8 16v-4h3v4m2 0V8h3v8m2 0V5h3v11"/>',
    '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2M8 2 6 4m10-2 2 2"/>',
    '<path d="M12 3 5 8l2 3-3 3 4 1 1 6h6l1-6 4-1-3-3 2-3-7-5z"/>',
    '<path d="M3 15h18l-2-6h-9l-4 6zm3 0v4h3v-4m9 0v4h3v-4"/><circle cx="8" cy="7" r="2"/>',
    '<path d="M3 7h8l2 3h8v10H3zM3 7V4h8l2 3"/>',
    '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/><path d="M4 4 2 2m16 2 2-2"/>',
]


def catalogue() -> None:
    b = [text(38, 42, "SYSTEM DESIGN CATALOGUE", 13, CYAN, 700)]
    for i, (num, name, concept) in enumerate(SYSTEMS):
        col, row = i % 4, i // 4
        x, y = 34 + col * 270, 64 + row * 72
        color = [CYAN, VIOLET, GREEN, "#F59E0B"][col]
        b += [rect(x, y, 250, 58, PANEL, 11), f'<circle cx="{x+24}" cy="{y+29}" r="15" fill="{color}" opacity=".13" stroke="{color}"/>', text(x + 13, y + 33, num, 9, color, 750), f'<g transform="translate({x+48} {y+17})" fill="none" stroke="{color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">{ICONS[i]}</g>', text(x + 79, y + 25, name, 13, TEXT, 650), text(x + 79, y + 44, concept, 9, MUTED, 500)]
    b += [text(38, 438, "The linked Markdown table below provides direct paths, concepts, patterns and suite counts.", 12, MUTED)]
    save("system-catalogue.svg", "System design catalogue", "A twenty-card catalogue grouped across resource management, transactional systems, algorithms, event systems, concurrency and games.", "".join(b), 1120, 460)


def pattern_atlas() -> None:
    pairs = [
        ("Strategy", "Swap policies at runtime", "Parking · Rate Limiter · Ride Booking · Car Rental"),
        ("State", "Keep valid behavior with state", "Vending Machine · ATM"),
        ("Observer", "Publish domain events to subscribers", "Food Delivery · Notification workflows"),
        ("Chain of Responsibility", "Pass work through ordered handlers", "Logger filters · ATM denomination handling"),
        ("Composite", "Treat tree nodes uniformly", "In-Memory File System"),
        ("Repository", "Separate lookup/storage from use cases", "Food Delivery · Splitwise"),
        ("Dependency Injection", "Supply clocks, providers and policies", "Scheduler · Rate Limiter · ATM"),
        ("Producer–Consumer", "Separate submission from execution", "Task Scheduler · Notifications"),
    ]
    b = [text(40, 45, "PATTERN → ENGINEERING PROBLEM → IMPLEMENTATION", 13, CYAN, 700)]
    for i, (name, why, where) in enumerate(pairs):
        col, row = i % 2, i // 2
        x, y = 38 + col * 535, 70 + row * 86
        c = CYAN if col == 0 else VIOLET
        b += [rect(x, y, 500, 70, PANEL, 12), f'<circle cx="{x+24}" cy="{y+23}" r="5" fill="{c}"/>', text(x + 40, y + 28, name, 15, TEXT, 700), text(x + 18, y + 48, why, 11, MUTED), text(x + 18, y + 64, where, 10, c, 500)]
    b += [text(40, 425, "Pattern names are selective: a data structure or enum is not automatically a GoF pattern.", 12, MUTED)]
    save("design-pattern-atlas.svg", "Implemented design patterns atlas", "Eight evidenced pattern families mapped to the engineering problem they address and to repository systems.", "".join(b), 1120, 450)


def roadmap() -> None:
    stages = ["OOP Fundamentals", "SOLID Principles", "Design Patterns", "Object Modelling", "System Architecture", "Data Structures & Algorithms", "Concurrency & Thread Safety", "Testing & Reliability", "Engineering Trade-offs"]
    links = ["Parking · Chess · Vending", "Food Delivery · Logger", "Vending · Rate Limiter", "Library · ATM · Games", "Elevator · Delivery · Booking", "Caches · BFS · Intervals", "Scheduler · ATM · File System", "All 20 system test suites", "Every README trade-off section"]
    b = [text(42, 42, "A STUDY PATH THROUGH IMPLEMENTATION", 13, CYAN, 700)]
    for i, (title, examples) in enumerate(zip(stages, links)):
        y = 70 + i * 39
        color = CYAN if i < 3 else VIOLET if i < 6 else GREEN
        if i < len(stages) - 1:
            b.append(line(65, y + 25, 65, y + 45, BORDER, 3))
        b += [f'<circle cx="65" cy="{y+15}" r="12" fill="{BG}" stroke="{color}" stroke-width="2"/>', text(59, y + 19, str(i + 1), 9, color, 700), text(95, y + 13, title, 14, TEXT, 650), text(490, y + 13, examples, 11, MUTED)]
    save("engineering-roadmap.svg", "Engineering mastery roadmap", "Nine progressive engineering topics linked to concrete systems and documentation in the repository.", "".join(b), 1120, 440)


def solid() -> None:
    cards = [("S", "Single Responsibility", "Services separate pricing, payment,\nassignment and lifecycle work.", "Food Delivery · ATM"),
             ("O", "Open / Closed", "Policy interfaces make strategies\nreplaceable without rewriting callers.", "Rate Limiter · Parking"),
             ("L", "Liskov Substitution", "Concrete strategies and piece types\nhonor their declared contracts.", "Chess · Pricing policies"),
             ("I", "Interface Segregation", "Small focused contracts avoid forcing\nunrelated operations on clients.", "Clock · Strategy protocols"),
             ("D", "Dependency Inversion", "High-level logic depends on abstractions;\nclocks and providers are injected.", "Scheduler · ATM")]
    b = [text(40, 48, "SOLID IN PRACTICE — PRINCIPLE, DESIGN MOVE, EXAMPLE", 13, CYAN, 700)]
    for i, (letter, name, desc, ex) in enumerate(cards):
        y = 70 + i * 67
        color = [CYAN, VIOLET, GREEN, "#F59E0B", CYAN][i]
        b += [rect(42, y, 1030, 54, PANEL, 10), f'<circle cx="{72}" cy="{y+27}" r="18" fill="{color}" opacity=".18" stroke="{color}"/>', text(67, y + 33, letter, 16, color, 800), text(104, y + 24, name, 14, TEXT, 700), text(350, y + 22, desc.split("\n")[0], 11, MUTED), text(350, y + 39, desc.split("\n")[1], 11, MUTED), text(870, y + 31, ex, 10, color, 600)]
    b += [text(42, 423, "SOLID is a review lens, not a requirement to add interfaces where a stable single policy is clearer.", 12, MUTED)]
    save("solid-principles.svg", "SOLID principles in repository systems", "Five SOLID principles, a concise design application and verified example systems.", "".join(b), 1120, 445)


def workflow(name: str, title: str, labels: list[str], filename: str) -> None:
    b = [text(42, 45, title.upper(), 13, CYAN, 700)]
    coords = [(40 + (i % 3) * 355, 78 + (i // 3) * 102) for i in range(len(labels))]
    for i, (label, (x, y)) in enumerate(zip(labels, coords)):
        color = CYAN if i % 3 == 0 else VIOLET if i % 3 == 1 else GREEN
        b += [rect(x, y, 310, 58, PANEL, 12, BORDER), f'<circle cx="{x+25}" cy="{y+29}" r="13" fill="{color}" opacity=".18" stroke="{color}"/>', text(x + 21, y + 33, str(i + 1), 10, color, 700), text(x + 48, y + 35, label, 13, TEXT, 600)]
        if i < len(labels) - 1:
            nx, ny = coords[i + 1]
            if ny == y:
                b.append(line(x + 310, y + 29, nx - 5, ny + 29, color, 2))
            else:
                b.append(f'<path d="M{x+310} {y+29} H1090 V{ny+29} H25 V{ny+29} H{nx-5}" fill="none" stroke="{color}" stroke-width="2"/>')
    save(filename, name, f"A step-by-step visual workflow: {'; '.join(labels)}.", "".join(b), 1120, 410)


def concurrency() -> None:
    lanes = [("Task Scheduler", "Condition lock · pending state · worker pool", "Atomic queue transitions; command runs outside lock", CYAN),
             ("ATM / Food Delivery", "Shared account, inventory and assignment locks", "Serialize financial mutation and assignment capacity", VIOLET),
             ("Rate Limiter / Elevator", "Per-policy state guarded during check-and-update", "Quota consumption and request dispatch stay atomic", GREEN),
             ("File System / Logger", "Locks protect tree mutations and handler records", "Concurrent operations preserve tested invariants", "#F59E0B")]
    b = [text(42, 45, "SHARED STATE → LOCKED TRANSITION → INVARIANT", 13, CYAN, 700)]
    for i, (name, lock, effect, color) in enumerate(lanes):
        y = 70 + i * 79
        b += [rect(42, y, 1035, 64, PANEL, 12), text(62, y + 24, name, 14, color, 700), text(300, y + 24, lock, 12, TEXT, 550), line(300, y + 33, 1020, y + 33, BORDER, 1), text(300, y + 51, effect, 11, MUTED)]
    b += [text(42, 411, "Mechanisms differ by system; systems without synchronization are not presented as thread-safe.", 12, MUTED)]
    save("concurrency-models.svg", "Concurrency models in selected systems", "Actual threaded systems, their synchronization boundaries and the invariant each boundary protects.", "".join(b), 1120, 430)


def testing() -> None:
    stages = [("UNIT", "Domain rules", "valid + invalid inputs"), ("BOUNDARY", "Limits", "capacity · dates · amounts"), ("STATE", "Lifecycle", "allowed + rejected transitions"), ("THREADS", "Races", "barriers · events · locks"), ("MODEL", "Sequences", "seeded reference checks"), ("REGRESSION", "Repository", "20 independent suites")]
    b = [text(42, 48, "TESTING AS AN ENGINEERING FEEDBACK LOOP", 13, CYAN, 700)]
    for i, (tag, title, sub) in enumerate(stages):
        x = 38 + i * 178
        color = [CYAN, VIOLET, GREEN, "#F59E0B", CYAN, GREEN][i]
        b += [rect(x, 100, 156, 150, PANEL, 14), f'<circle cx="{x+78}" cy="137" r="19" fill="{color}" opacity=".17" stroke="{color}"/>', text(x + 42, 142, f"0{i+1}", 11, color, 750), text(x + 18, 185, tag, 12, color, 700), text(x + 18, 211, title, 14, TEXT, 650), text(x + 18, 235, sub, 10, MUTED)]
        if i < 5:
            b.append(line(x + 156, 175, x + 174, 175, color, 2))
    b += [text(42, 306, "Verified run: 405 tests passed across 20 separately invoked unittest suites.", 15, TEXT, 600), text(42, 338, "The suite total is a run result—not a coverage percentage or a claim of exhaustive correctness.", 12, MUTED)]
    save("testing-strategy.svg", "Testing strategy and verified run", "A testing progression from domain behavior to regression, with 405 passing tests across twenty suites.", "".join(b), 1120, 370)


def complexity() -> None:
    rows = [("LRU / LFU lookup & update", "O(1) average", "Hash map + linked structures", CYAN),
            ("Snake and Ladder minimum throws", "O(V + E)", "BFS on board-state graph", VIOLET),
            ("Car rental interval selection", "O(n log n)", "Sort intervals, then dynamic program", GREEN),
            ("Task Scheduler queue operation", "O(log n)", "Heap insertion / removal", "#F59E0B"),
            ("File system path lookup", "O(d)", "Map lookup per path component", CYAN),
            ("Chess move legality", "Board-dependent", "Piece rays + attack / king-safety checks", VIOLET)]
    b = [text(42, 47, "SELECTED ALGORITHMS · ASYMPTOTIC COST · WHY", 13, CYAN, 700)]
    for i, (label, cost, why, color) in enumerate(rows):
        y = 72 + i * 51
        b += [rect(42, y, 1035, 42, PANEL, 8), text(58, y + 27, label, 13, TEXT, 600), text(475, y + 27, cost, 13, color, 750), text(680, y + 27, why, 11, MUTED)]
    b += [text(42, 405, "Complexity is workload and representation dependent; per-system READMEs document assumptions.", 12, MUTED)]
    save("complexity-dashboard.svg", "Verified algorithm complexity examples", "Selected data structures and algorithms with asymptotic costs and their implementation rationale.", "".join(b), 1120, 430)


def philosophy() -> None:
    b = ['<rect x="38" y="42" width="1044" height="198" rx="20" fill="#0C1628" stroke="#31506C"/>',
         '<path d="M62 80H87V106H112M1008 180H1033V154H1058" fill="none" stroke="url(#accent)" stroke-width="3"/>',
         text(82, 100, "ENGINEERING PHILOSOPHY", 12, CYAN, 700),
         '<text x="82" y="151" font-family="Inter,Segoe UI,Arial,sans-serif" font-size="30" font-weight="750" fill="#E2E8F0">Design for clarity.</text>',
         '<text x="82" y="190" font-family="Inter,Segoe UI,Arial,sans-serif" font-size="30" font-weight="750" fill="url(#accent)">Build for correctness. Test for confidence.</text>',
         text(82, 220, "Maintainability · Simplicity · Correctness · Extensibility · Explicit trade-offs", 12, MUTED)]
    save("engineering-philosophy.svg", "Engineering philosophy", "Design for clarity. Build for correctness. Test for confidence. Maintainability, simplicity, extensibility and explicit trade-offs.", "".join(b), 1120, 280)


def footer() -> None:
    b = ['<path d="M0 35H210L240 65H420M1120 240H910L880 210H700" fill="none" stroke="#24415A" stroke-width="2"/>',
         text(50, 95, "ENGINEERED BY", 11, CYAN, 700), text(50, 135, "Sneha Kumari", 27, TEXT, 750),
         text(50, 174, "SOFTWARE ENGINEERING  ·  OBJECT-ORIENTED DESIGN", 11, MUTED, 600),
         text(50, 199, "LOW-LEVEL SYSTEM DESIGN  ·  CONTINUOUS LEARNING", 11, MUTED, 600),
         line(700, 72, 700, 205, BORDER), text(740, 110, "THE SYSTEM DESIGN", 13, VIOLET, 700),
         text(740, 138, "ENGINEERING LAB", 20, TEXT, 750), text(740, 176, "Design. Build. Test. Engineer.", 13, CYAN, 600),
         '<circle cx="1010" cy="190" r="5" fill="#10B981"/><circle cx="1040" cy="190" r="5" fill="#22D3EE"/><circle cx="1070" cy="190" r="5" fill="#A78BFA"/>']
    save("footer.svg", "The System Design Engineering Lab", "Engineered by Sneha Kumari. Software Engineering, Object-Oriented Design, Low-Level System Design and Continuous Learning.", "".join(b), 1120, 250)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    hero(); metrics(); catalogue(); pattern_atlas(); roadmap();
    solid(); workflow("Architecture workflow", "From requirement to verified design", ["Requirements", "Domain Modelling", "Class Responsibilities", "Interfaces & Abstractions", "Pattern Selection", "Implementation", "Concurrency & Edge Cases", "Testing", "Documentation"], "architecture-workflow.svg")
    concurrency(); testing(); complexity(); philosophy(); footer()


if __name__ == "__main__":
    main()
