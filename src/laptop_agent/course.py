"""The Code page's typed course: Python, SQL, Rust and JavaScript from basics to advanced.

Each lesson is a short explanation and a program the learner types line by line while the page
checks every key. The expected output sits beside the code and is not produced by the page: a
test runs every Python, SQL, Rust and JavaScript lesson and compares (`tests/test_course.py`),
so a lesson can never teach output its own code does not print. SQL lessons start from
`SQL_SETUP`, a small shop database the learner reads but does not type.

The hints are what the page says when the learner has missed the same character three times:
what that character or word does in this language, never a generic "wrong".
"""

from __future__ import annotations

import functools
from dataclasses import asdict, dataclass

LEVELS = ("basics", "intermediate", "advanced")
LANGUAGES = {"python": "Python", "sql": "SQL", "rust": "Rust", "javascript": "JavaScript"}


@dataclass(frozen=True)
class Lesson:
    id: str
    title: str
    level: str
    explain: str
    code: str
    output: str


SQL_SETUP = """\
CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT, city TEXT, age INTEGER);
INSERT INTO people VALUES (1, 'Ada', 'London', 36), (2, 'Ben', 'Paris', 25),
  (3, 'Cy', 'London', 41), (4, 'Di', 'Rome', 29);
CREATE TABLE orders (id INTEGER PRIMARY KEY, person_id INTEGER, item TEXT, amount REAL);
INSERT INTO orders VALUES (1, 1, 'book', 12.5), (2, 1, 'pen', 2.0), (3, 2, 'lamp', 30.0),
  (4, 3, 'book', 12.5);
"""

_PYTHON = (
    Lesson(
        "py-print",
        "Your first line",
        "basics",
        "`print` writes whatever you give it to the screen. Text goes inside quotes, and the "
        "quotes themselves are not printed.",
        'print("Hello, world!")',
        "Hello, world!",
    ),
    Lesson(
        "py-variables",
        "Variables",
        "basics",
        "A variable is a name for a value: `=` stores the value on the right under the name on "
        "the left. `print` with commas prints each value with a space between.",
        'name = "Ada"\nage = 36\nprint(name, "is", age)',
        "Ada is 36",
    ),
    Lesson(
        "py-math",
        "Numbers and arithmetic",
        "basics",
        "`+ - * /` work as you expect. `//` divides and drops the remainder, `%` gives only the "
        "remainder, and `**` raises to a power.",
        "total = 7 + 5\nprint(total * 2)\nprint(17 // 5, 17 % 5)\nprint(2 ** 10)",
        "24\n3 2\n1024",
    ),
    Lesson(
        "py-strings",
        "Strings and f-strings",
        "basics",
        "An f-string (an `f` before the quote) fills `{name}` with the variable's value. Strings "
        "have methods such as `.upper()`, and `len` counts characters.",
        'city = "Paris"\nprint(f"I love {city}!")\nprint(city.upper(), len(city))',
        "I love Paris!\nPARIS 5",
    ),
    Lesson(
        "py-if",
        "Making decisions",
        "basics",
        "`if` runs its block only when the condition is true; `elif` tries another condition and "
        "`else` catches the rest. The colon opens the block and the indented lines are inside it.",
        'temperature = 31\nif temperature > 30:\n    print("Hot")\nelif temperature > 15:\n'
        '    print("Warm")\nelse:\n    print("Cold")',
        "Hot",
    ),
    Lesson(
        "py-lists",
        "Lists",
        "basics",
        "A list holds values in order inside square brackets. Positions start at 0, `-1` is the "
        "last item, and `.append` adds to the end.",
        'fruits = ["apple", "banana"]\nfruits.append("cherry")\nprint(fruits[0], fruits[-1])\nprint(len(fruits))',
        "apple cherry\n3",
    ),
    Lesson(
        "py-for",
        "Loops",
        "basics",
        "`for` runs its block once per item. `range(1, 4)` counts 1, 2, 3: it stops before the second number.",
        "for n in range(1, 4):\n    print(n, n * n)",
        "1 1\n2 4\n3 9",
    ),
    Lesson(
        "py-functions",
        "Functions",
        "intermediate",
        "`def` names a reusable block. Parameters can have defaults, and `return` hands a value "
        "back to whoever called it.",
        'def greet(name, greeting="Hello"):\n    return f"{greeting}, {name}!"\n\n'
        'print(greet("Sam"))\nprint(greet("Kim", "Hi"))',
        "Hello, Sam!\nHi, Kim!",
    ),
    Lesson(
        "py-dicts",
        "Dictionaries",
        "intermediate",
        "A dictionary maps keys to values. Assigning to a new key adds it, and `.items()` gives "
        "each key with its value, which `for` can unpack into two names.",
        'ages = {"ana": 31, "ben": 25}\nages["cy"] = 40\nfor name, age in ages.items():\n    print(name, age)',
        "ana 31\nben 25\ncy 40",
    ),
    Lesson(
        "py-comprehensions",
        "List comprehensions",
        "intermediate",
        "A comprehension builds a list in one line: the expression first, then the loop, then an "
        "optional `if` that keeps only some items.",
        "squares = [n * n for n in range(5)]\nevens = [n for n in squares if n % 2 == 0]\nprint(squares)\nprint(evens)",
        "[0, 1, 4, 9, 16]\n[0, 4, 16]",
    ),
    Lesson(
        "py-errors",
        "Handling errors",
        "intermediate",
        "Code that might fail goes in `try`. If it raises the named error, the `except` block "
        "runs instead of the program crashing, and `as err` keeps the error to read.",
        'try:\n    value = int("forty")\nexcept ValueError as err:\n    print("Not a number:", err)',
        "Not a number: invalid literal for int() with base 10: 'forty'",
    ),
    Lesson(
        "py-classes",
        "Classes",
        "intermediate",
        "A class is a blueprint for objects. `__init__` runs when one is made, and `self` is the "
        "object itself, so `self.count` belongs to that one counter.",
        "class Counter:\n    def __init__(self):\n        self.count = 0\n\n    def tick(self):\n"
        "        self.count += 1\n        return self.count\n\nc = Counter()\nc.tick()\nprint(c.tick())",
        "2",
    ),
    Lesson(
        "py-generators",
        "Generators",
        "advanced",
        "`yield` hands back one value and pauses the function until the next is asked for, so a "
        "generator makes values lazily instead of building a whole list.",
        "def countdown(n):\n    while n > 0:\n        yield n\n        n -= 1\n\nprint(list(countdown(3)))",
        "[3, 2, 1]",
    ),
    Lesson(
        "py-decorators",
        "Decorators",
        "advanced",
        "A decorator is a function that wraps another. `@shout` above `hello` means "
        "`hello = shout(hello)`, so every call now goes through `wrapper`.",
        "def shout(func):\n    def wrapper(*args):\n        return func(*args).upper()\n    return wrapper\n\n"
        '@shout\ndef hello(name):\n    return f"hello {name}"\n\nprint(hello("ada"))',
        "HELLO ADA",
    ),
    Lesson(
        "py-dataclasses",
        "Dataclasses and type hints",
        "advanced",
        "`@dataclass` writes `__init__` and a readable `repr` from the annotated fields. "
        "`-> int` is a type hint: it documents the return type and lets tools check it.",
        "from dataclasses import dataclass\n\n@dataclass\nclass Point:\n    x: int\n    y: int\n\n"
        "    def dist2(self) -> int:\n        return self.x ** 2 + self.y ** 2\n\n"
        "print(Point(3, 4), Point(3, 4).dist2())",
        "Point(x=3, y=4) 25",
    ),
    Lesson(
        "py-context",
        "Context managers",
        "advanced",
        "`with` runs setup before its block and cleanup after, even if the block fails. "
        "`@contextmanager` turns a generator into one: code before `yield` is setup, after is cleanup.",
        "from contextlib import contextmanager\n\n@contextmanager\ndef tag(name):\n"
        '    print(f"<{name}>")\n    yield\n    print(f"</{name}>")\n\nwith tag("p"):\n    print("text")',
        "<p>\ntext\n</p>",
    ),
    Lesson(
        "py-async",
        "Async and await",
        "advanced",
        "`async def` defines a coroutine and `await` pauses it while something slow finishes, so "
        "other work can run. `asyncio.gather` runs several at once and keeps their order.",
        "import asyncio\n\nasync def fetch(n):\n    await asyncio.sleep(0.01)\n    return n * 10\n\n"
        "async def main():\n    results = await asyncio.gather(fetch(1), fetch(2))\n    print(results)\n\n"
        "asyncio.run(main())",
        "[10, 20]",
    ),
)

_SQL = (
    Lesson(
        "sql-select",
        "Reading a whole table",
        "basics",
        "`SELECT *` asks for every column and `FROM` names the table. The semicolon ends the "
        "statement. This course's database has a `people` table and an `orders` table.",
        "SELECT * FROM people;",
        "id | name | city | age\n1 | Ada | London | 36\n2 | Ben | Paris | 25\n3 | Cy | London | 41\n4 | Di | Rome | 29",
    ),
    Lesson(
        "sql-where",
        "Choosing columns and rows",
        "basics",
        "List the columns you want after `SELECT`. `WHERE` keeps only the rows where its "
        "condition is true. Text values go in single quotes.",
        "SELECT name, age FROM people WHERE city = 'London';",
        "name | age\nAda | 36\nCy | 41",
    ),
    Lesson(
        "sql-order",
        "Sorting and limiting",
        "basics",
        "`ORDER BY` sorts the result, `DESC` from largest down, and `LIMIT` keeps only the first few rows.",
        "SELECT name, age FROM people ORDER BY age DESC LIMIT 2;",
        "name | age\nCy | 41\nAda | 36",
    ),
    Lesson(
        "sql-like",
        "Combining conditions",
        "basics",
        "`AND` needs both conditions, `OR` either. `LIKE 'D%'` matches text starting with D: "
        "`%` stands for any run of characters.",
        "SELECT name FROM people WHERE age > 28 AND name LIKE 'D%';",
        "name\nDi",
    ),
    Lesson(
        "sql-aggregate",
        "Counting and averaging",
        "basics",
        "Aggregate functions fold many rows into one value: `COUNT(*)` counts rows and `AVG` "
        "averages a column. `AS` names the result column.",
        "SELECT COUNT(*) AS people, AVG(age) AS avg_age FROM people;",
        "people | avg_age\n4 | 32.75",
    ),
    Lesson(
        "sql-group",
        "Grouping",
        "intermediate",
        "`GROUP BY` makes one row per distinct value, and an aggregate then works within each "
        "group. You can sort by the aggregate's name.",
        "SELECT city, COUNT(*) AS n\nFROM people\nGROUP BY city\nORDER BY n DESC, city;",
        "city | n\nLondon | 2\nParis | 1\nRome | 1",
    ),
    Lesson(
        "sql-join",
        "Joining tables",
        "intermediate",
        "`JOIN ... ON` pairs rows from two tables where the condition holds: here each order with "
        "the person who placed it. `AS p` gives a table a short alias.",
        "SELECT p.name, o.item, o.amount\nFROM people AS p\nJOIN orders AS o ON o.person_id = p.id\nORDER BY o.id;",
        "name | item | amount\nAda | book | 12.5\nAda | pen | 2.0\nBen | lamp | 30.0\nCy | book | 12.5",
    ),
    Lesson(
        "sql-left-join",
        "Keeping rows with no match",
        "intermediate",
        "`LEFT JOIN` keeps every person even with no orders; their order columns are NULL. "
        "`COALESCE` swaps a NULL for a default, here 0.",
        "SELECT p.name, COALESCE(SUM(o.amount), 0) AS spent\nFROM people AS p\n"
        "LEFT JOIN orders AS o ON o.person_id = p.id\nGROUP BY p.id\nORDER BY spent DESC;",
        "name | spent\nBen | 30.0\nAda | 14.5\nCy | 12.5\nDi | 0",
    ),
    Lesson(
        "sql-having",
        "Filtering groups",
        "intermediate",
        "`WHERE` filters rows before grouping; `HAVING` filters the groups after, so it can test an aggregate.",
        "SELECT city, COUNT(*) AS n\nFROM people\nGROUP BY city\nHAVING COUNT(*) > 1;",
        "city | n\nLondon | 2",
    ),
    Lesson(
        "sql-modify",
        "Changing data",
        "intermediate",
        "`INSERT` adds a row, `UPDATE ... SET` changes the rows `WHERE` picks, and `DELETE` "
        "removes them. Without a `WHERE`, UPDATE and DELETE touch every row.",
        "INSERT INTO people (name, city, age) VALUES ('Eve', 'Oslo', 22);\n"
        "UPDATE people SET age = age + 1 WHERE name = 'Ben';\nDELETE FROM people WHERE city = 'Rome';\n"
        "SELECT name, age FROM people ORDER BY id;",
        "name | age\nAda | 36\nBen | 26\nCy | 41\nEve | 22",
    ),
    Lesson(
        "sql-subquery",
        "Subqueries",
        "advanced",
        "A query inside parentheses can feed another. `IN (...)` keeps the people whose id "
        "appears among the inner query's results.",
        "SELECT name FROM people\nWHERE id IN (SELECT person_id FROM orders WHERE amount > 10)\nORDER BY name;",
        "name\nAda\nBen\nCy",
    ),
    Lesson(
        "sql-cte",
        "Common table expressions",
        "advanced",
        "`WITH name AS (...)` defines a temporary result you can query by name, which keeps a "
        "long query readable step by step.",
        "WITH spend AS (\n  SELECT person_id, SUM(amount) AS total\n  FROM orders\n  GROUP BY person_id\n)\n"
        "SELECT p.name, s.total\nFROM spend AS s\nJOIN people AS p ON p.id = s.person_id\n"
        "WHERE s.total > 13\nORDER BY s.total DESC;",
        "name | total\nBen | 30.0\nAda | 14.5",
    ),
    Lesson(
        "sql-window",
        "Window functions",
        "advanced",
        "A window function computes over related rows without merging them. `RANK() OVER "
        "(PARTITION BY city ORDER BY age DESC)` ranks people by age within their own city.",
        "SELECT name, city,\n  RANK() OVER (PARTITION BY city ORDER BY age DESC) AS r\nFROM people\nORDER BY city, r;",
        "name | city | r\nCy | London | 1\nAda | London | 2\nBen | Paris | 1\nDi | Rome | 1",
    ),
    Lesson(
        "sql-case",
        "CASE expressions",
        "advanced",
        "`CASE` is SQL's if/else: the first `WHEN` that is true gives the value, `ELSE` covers "
        "the rest, and `END` closes it.",
        "SELECT name,\n  CASE WHEN age >= 35 THEN 'senior'\n       WHEN age >= 28 THEN 'mid'\n"
        "       ELSE 'junior' END AS band\nFROM people\nORDER BY id;",
        "name | band\nAda | senior\nBen | junior\nCy | senior\nDi | mid",
    ),
    Lesson(
        "sql-schema",
        "Designing a table",
        "advanced",
        "`CREATE TABLE` declares columns and rules: `NOT NULL` forbids missing values and `UNIQUE` "
        "forbids duplicates. An index makes lookups by a column fast.",
        "CREATE TABLE tags (\n  id INTEGER PRIMARY KEY,\n  label TEXT NOT NULL UNIQUE\n);\n"
        "CREATE INDEX idx_people_city ON people(city);\nINSERT INTO tags (label) VALUES ('new'), ('sale');\n"
        "SELECT id, label FROM tags;",
        "id | label\n1 | new\n2 | sale",
    ),
)

_RUST = (
    Lesson(
        "rs-hello",
        "Hello, Rust",
        "basics",
        "Every program starts at `fn main`. `println!` is a macro (the `!` says so) that prints "
        "a line, and each statement ends with a semicolon.",
        'fn main() {\n    println!("Hello, world!");\n}',
        "Hello, world!",
    ),
    Lesson(
        "rs-variables",
        "Variables and mutability",
        "basics",
        "`let` binds a name, and a binding cannot change unless it is `let mut`. `{x}` inside the "
        "string prints the variable x.",
        'fn main() {\n    let x = 5;\n    let mut y = x + 1;\n    y *= 2;\n    println!("x = {x}, y = {y}");\n}',
        "x = 5, y = 12",
    ),
    Lesson(
        "rs-functions",
        "Functions and types",
        "basics",
        "Parameters need types (`u32` is an unsigned 32-bit integer) and `-> u32` is the return "
        "type. The last expression without a semicolon is the returned value.",
        'fn area(w: u32, h: u32) -> u32 {\n    w * h\n}\n\nfn main() {\n    println!("{}", area(3, 4));\n}',
        "12",
    ),
    Lesson(
        "rs-control",
        "Conditions and loops",
        "basics",
        "`1..=3` is a range that includes 3. `if` needs no parentheses around its condition, but "
        "always braces around its block.",
        "fn main() {\n    for n in 1..=3 {\n        if n % 2 == 0 {\n"
        '            println!("{n} is even");\n        } else {\n            println!("{n} is odd");\n'
        "        }\n    }\n}",
        "1 is odd\n2 is even\n3 is odd",
    ),
    Lesson(
        "rs-vec",
        "Vectors and Strings",
        "basics",
        "`vec![...]` makes a growable list and `push` adds to it. `String` is owned, growable "
        "text; `{:?}` prints a value in its debug form.",
        'fn main() {\n    let mut names = vec![String::from("ada")];\n    names.push("ben".to_string());\n'
        '    println!("{:?} {}", names, names.len());\n}',
        '["ada", "ben"] 2',
    ),
    Lesson(
        "rs-borrowing",
        "Ownership and borrowing",
        "intermediate",
        "Each value has one owner. `&word` lends it without giving it away, so `word` is still "
        "usable after the call. `&str` is a borrowed piece of text.",
        "fn shout(s: &str) -> String {\n    s.to_uppercase()\n}\n\nfn main() {\n"
        '    let word = String::from("hi");\n    let loud = shout(&word);\n    println!("{word} {loud}");\n}',
        "hi HI",
    ),
    Lesson(
        "rs-structs",
        "Structs and methods",
        "intermediate",
        "A `struct` groups named fields. An `impl` block adds methods; `&self` lets a method read "
        "the struct it is called on.",
        "struct Rect {\n    w: f64,\n    h: f64,\n}\n\nimpl Rect {\n    fn area(&self) -> f64 {\n"
        "        self.w * self.h\n    }\n}\n\nfn main() {\n    let r = Rect { w: 2.0, h: 3.5 };\n"
        '    println!("{}", r.area());\n}',
        "7",
    ),
    Lesson(
        "rs-enums",
        "Enums and match",
        "intermediate",
        "An `enum` is one of several variants, each able to carry data. `match` must handle "
        "every variant, and `=>` gives the value for each.",
        "enum Shape {\n    Circle(f64),\n    Square(f64),\n}\n\nfn area(s: &Shape) -> f64 {\n    match s {\n"
        "        Shape::Circle(r) => 3.14 * r * r,\n        Shape::Square(a) => a * a,\n    }\n}\n\n"
        'fn main() {\n    println!("{}", area(&Shape::Square(3.0)));\n}',
        "9",
    ),
    Lesson(
        "rs-option",
        "Option",
        "intermediate",
        "Rust has no null. A value that may be missing is an `Option`: `Some(value)` or `None`, "
        "and `match` makes you handle both.",
        "fn first_even(v: &[i32]) -> Option<i32> {\n    v.iter().copied().find(|n| n % 2 == 0)\n}\n\n"
        'fn main() {\n    match first_even(&[3, 5, 8]) {\n        Some(n) => println!("found {n}"),\n'
        '        None => println!("none"),\n    }\n}',
        "found 8",
    ),
    Lesson(
        "rs-result",
        "Result and the ? operator",
        "intermediate",
        "A call that can fail returns `Result`: `Ok(value)` or `Err(error)`. `?` returns the "
        "error early and otherwise unwraps the value.",
        "fn parse_sum(a: &str, b: &str) -> Result<i32, std::num::ParseIntError> {\n"
        "    Ok(a.parse::<i32>()? + b.parse::<i32>()?)\n}\n\nfn main() {\n"
        '    println!("{:?}", parse_sum("2", "40"));\n    println!("{}", parse_sum("2", "x").is_err());\n}',
        "Ok(42)\ntrue",
    ),
    Lesson(
        "rs-traits",
        "Traits",
        "advanced",
        "A trait names behaviour a type can promise. `impl Speak for Dog` keeps that promise, so "
        "any `Dog` can `speak`.",
        "trait Speak {\n    fn speak(&self) -> String;\n}\n\nstruct Dog;\n\nimpl Speak for Dog {\n"
        '    fn speak(&self) -> String {\n        "woof".to_string()\n    }\n}\n\nfn main() {\n'
        '    println!("{}", Dog.speak());\n}',
        "woof",
    ),
    Lesson(
        "rs-iterators",
        "Iterators and closures",
        "advanced",
        "Iterators chain steps lazily. `|n| ...` is a closure, a small inline function, and "
        "nothing runs until `sum` pulls the values through.",
        "fn main() {\n    let total: i32 = (1..=10)\n        .filter(|n| n % 2 == 0)\n        .map(|n| n * n)\n"
        '        .sum();\n    println!("{total}");\n}',
        "220",
    ),
    Lesson(
        "rs-generics",
        "Generics",
        "advanced",
        "`<T: PartialOrd + Copy>` makes one function work for any type that can be compared and "
        "copied, here both integers and floats.",
        "fn largest<T: PartialOrd + Copy>(items: &[T]) -> T {\n    let mut best = items[0];\n"
        "    for &item in items {\n        if item > best {\n            best = item;\n        }\n    }\n"
        '    best\n}\n\nfn main() {\n    println!("{} {}", largest(&[3, 9, 2]), largest(&[1.5, 0.5]));\n}',
        "9 1.5",
    ),
    Lesson(
        "rs-lifetimes",
        "Lifetimes",
        "advanced",
        "`'a` is a lifetime: it tells the compiler the returned reference lives no longer than "
        "both inputs, so it can never point at freed memory.",
        "fn longer<'a>(a: &'a str, b: &'a str) -> &'a str {\n    if a.len() >= b.len() { a } else { b }\n}\n\n"
        'fn main() {\n    println!("{}", longer("rust", "go"));\n}',
        "rust",
    ),
    Lesson(
        "rs-hashmap",
        "HashMap and entry",
        "advanced",
        "`use` brings a name into scope. `entry(key).or_insert(0)` gives the count for a word, "
        "inserting 0 first if it is new, and `*` writes through that reference.",
        "use std::collections::HashMap;\n\nfn main() {\n    let mut counts = HashMap::new();\n"
        '    for word in "a b a c a".split_whitespace() {\n        *counts.entry(word).or_insert(0) += 1;\n'
        '    }\n    println!("{}", counts["a"]);\n}',
        "3",
    ),
    Lesson(
        "rs-threads",
        "Threads",
        "advanced",
        "`thread::spawn` runs a closure on another thread; `move` gives it its own copy of `i`. "
        "`join` waits for each thread and returns what it produced.",
        "use std::thread;\n\nfn main() {\n    let handles: Vec<_> = (1..=3)\n"
        "        .map(|i| thread::spawn(move || i * 10))\n        .collect();\n"
        "    let sum: i32 = handles.into_iter().map(|h| h.join().unwrap()).sum();\n"
        '    println!("{sum}");\n}',
        "60",
    ),
)

_JAVASCRIPT = (
    Lesson(
        "js-log",
        "Your first line",
        "basics",
        "`console.log` prints whatever you pass it. Text goes in quotes, and the semicolon ends the statement.",
        'console.log("Hello, world!");',
        "Hello, world!",
    ),
    Lesson(
        "js-variables",
        "const and let",
        "basics",
        "`const` names a value that will not be reassigned; `let` one that will. A template "
        "string in backticks fills `${...}` with a value.",
        'const name = "Ada";\nlet age = 36;\nage += 1;\nconsole.log(`${name} is ${age}`);',
        "Ada is 37",
    ),
    Lesson(
        "js-conditions",
        "Conditions",
        "basics",
        "`===` compares without converting types. `test ? a : b` is a one-line if/else that "
        "gives `a` when the test is true.",
        'const n = 7;\nconsole.log(n % 2 === 0 ? "even" : "odd");',
        "odd",
    ),
    Lesson(
        "js-loops",
        "Arrays and loops",
        "basics",
        "An array lists values in square brackets. `for (const n of nums)` visits each value in order.",
        "const nums = [3, 1, 2];\nfor (const n of nums) {\n  console.log(n * 2);\n}",
        "6\n2\n4",
    ),
    Lesson(
        "js-functions",
        "Functions",
        "basics",
        "`function` declares a named function and `return` gives back its result. `(x) => x * 2` "
        "is an arrow function, a shorter way to write a small one.",
        "function add(a, b) {\n  return a + b;\n}\nconst double = (x) => x * 2;\nconsole.log(add(2, 3), double(4));",
        "5 8",
    ),
    Lesson(
        "js-objects",
        "Objects",
        "intermediate",
        "An object maps names to values in braces. Dot notation reads or adds a property, and "
        "`Object.keys` lists the names.",
        'const user = { name: "Kim", langs: ["js", "rust"] };\nuser.age = 30;\n'
        "console.log(user.name, user.langs.length, Object.keys(user).length);",
        "Kim 2 3",
    ),
    Lesson(
        "js-array-methods",
        "map, filter and reduce",
        "intermediate",
        "`filter` keeps items that pass a test, `map` transforms each one, and `reduce` folds "
        "them into one value, starting from the second argument.",
        "const nums = [1, 2, 3, 4];\nconst evens = nums.filter((n) => n % 2 === 0);\n"
        "const total = nums.map((n) => n * 10).reduce((a, b) => a + b, 0);\n"
        "console.log(JSON.stringify(evens), total);",
        "[2,4] 100",
    ),
    Lesson(
        "js-destructuring",
        "Destructuring and spread",
        "intermediate",
        "`const { x, y } = point` copies properties into variables of the same name. `...point` "
        "spreads its properties into a new object, and later ones win.",
        "const point = { x: 1, y: 2 };\nconst { x, y } = point;\nconst moved = { ...point, x: x + 5 };\n"
        "console.log(x, y, JSON.stringify(moved));",
        '1 2 {"x":6,"y":2}',
    ),
    Lesson(
        "js-classes",
        "Classes",
        "intermediate",
        "A class bundles data with methods. A field starting with `#` is private, so only the "
        "class's own methods can touch it.",
        "class Counter {\n  #count = 0;\n  tick() {\n    this.#count += 1;\n    return this.#count;\n  }\n}\n"
        "const c = new Counter();\nc.tick();\nconsole.log(c.tick());",
        "2",
    ),
    Lesson(
        "js-closures",
        "Closures",
        "advanced",
        "A function keeps access to the variables around where it was made. Each counter has its "
        "own `count`, still alive after `makeCounter` returned.",
        "function makeCounter() {\n  let count = 0;\n  return () => ++count;\n}\nconst next = makeCounter();\n"
        "next();\nconsole.log(next(), next());",
        "2 3",
    ),
    Lesson(
        "js-async",
        "Promises and async",
        "advanced",
        "A Promise is a value that arrives later. `await` inside an `async` function pauses until "
        "it does, without blocking the page.",
        "const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));\n\nasync function main() {\n"
        '  await wait(10);\n  console.log("done waiting");\n}\n\nmain();',
        "done waiting",
    ),
    Lesson(
        "js-errors",
        "Handling errors",
        "advanced",
        "`throw` stops the code and `catch` receives the error. `JSON.parse` throws a "
        "`SyntaxError` on text that is not valid JSON.",
        'try {\n  JSON.parse("{bad json}");\n} catch (err) {\n  console.log(err.name);\n}',
        "SyntaxError",
    ),
    Lesson(
        "js-generators",
        "Generators",
        "advanced",
        "`function*` makes a generator: each `yield` hands out the next value, and the function "
        "pauses there until `next()` asks again.",
        "function* ids() {\n  let id = 1;\n  while (true) yield id++;\n}\nconst gen = ids();\n"
        "console.log(gen.next().value, gen.next().value);",
        "1 2",
    ),
)

COURSE: dict[str, tuple[Lesson, ...]] = {
    "python": _PYTHON,
    "sql": _SQL,
    "rust": _RUST,
    "javascript": _JAVASCRIPT,
}

# What a character means, said when the learner has missed it three times.
_SYMBOLS: dict[str, str] = {
    "(": "An opening parenthesis starts a call's arguments, a group, or a parameter list.",
    ")": "A closing parenthesis ends what the matching ( opened.",
    "[": "A square bracket starts a list or array, or picks an item by position.",
    "]": "A closing square bracket ends what [ opened.",
    "{": "A brace opens a block or an object.",
    "}": "A closing brace ends the block or object { opened.",
    '"': "Double quotes start and end a piece of text.",
    "'": "A single quote starts and ends text.",
    ",": "A comma separates items: arguments, list entries, columns.",
    ".": "A dot reaches into a value: a method, a property, or a field.",
    "=": "One = stores a value under a name; == or === compares two values.",
    " ": "A space separates words and keeps the code readable.",
    "_": "Names may use underscores to join words, like first_name.",
    "+": "+ adds numbers, or joins text in some languages.",
    "-": "- subtracts; -> before a type marks what a function returns.",
    "*": "* multiplies; in some places it also means 'everything' or dereferences.",
    "/": "/ divides.",
    "%": "% gives the remainder of a division, or in SQL's LIKE matches any run of characters.",
    ">": "> means greater than.",
    "<": "< means less than, or opens a generic type list.",
    "\n": "This line is finished: press Enter to start the next one.",
}
_LANGUAGE_SYMBOLS: dict[str, dict[str, str]] = {
    "python": {
        ":": "In Python a colon ends the header of a block (def, if, for, while, class, try); "
        "the indented lines under it belong to it.",
        "f": "An f right before a quote makes an f-string, which fills {name} with values.",
        "@": "@ puts a decorator on the function below it.",
    },
    "sql": {
        ";": "A semicolon ends one SQL statement.",
        "'": "SQL text values go inside single quotes, like 'London'.",
        "*": "SELECT * means every column; COUNT(*) counts every row.",
    },
    "rust": {
        ";": "In Rust a semicolon ends a statement. The last line of a block has none when it is "
        "the value the block returns.",
        "!": "A ! after a name marks a macro call, like println!.",
        ":": "A colon gives a type (x: u32); a double colon :: reaches into a module or enum.",
        "&": "& borrows a value instead of taking ownership of it.",
        "|": "|args| opens a closure, a small inline function.",
        "'": "'a names a lifetime: how long a reference stays valid.",
    },
    "javascript": {
        ";": "A semicolon ends a JavaScript statement.",
        "`": "Backticks make a template string, which can hold ${...} values.",
        "$": "${...} inside a template string inserts a value.",
        "#": "A # before a class field makes it private.",
        ":": "A colon separates a property name from its value, or the two answers of ? :.",
    },
}
# What a word does, said when the missed character is inside it.
_KEYWORDS: dict[str, dict[str, str]] = {
    "python": {
        "print": "print writes values to the screen.",
        "def": "def defines a function.",
        "return": "return hands a value back from a function.",
        "if": "if runs its block only when the condition is true.",
        "elif": "elif tries another condition when the ones before were false.",
        "else": "else runs when no condition before it was true.",
        "for": "for runs its block once per item.",
        "in": "in takes items from a sequence, or tests membership.",
        "range": "range counts numbers, stopping before the end value.",
        "while": "while repeats its block as long as the condition stays true.",
        "class": "class defines a blueprint for objects.",
        "self": "self is the object a method was called on.",
        "import": "import brings in a module.",
        "from": "from ... import takes a name out of a module.",
        "try": "try runs code that might raise an error.",
        "except": "except handles an error raised in the try block.",
        "yield": "yield hands back one value and pauses the generator.",
        "async": "async def defines a coroutine.",
        "await": "await pauses the coroutine until the result is ready.",
        "with": "with runs setup before the block and cleanup after.",
        "append": "append adds an item to the end of a list.",
        "len": "len counts the items or characters in a value.",
    },
    "sql": {
        "SELECT": "SELECT names the columns to return.",
        "FROM": "FROM names the table to read.",
        "WHERE": "WHERE keeps only the rows matching its condition.",
        "ORDER": "ORDER BY sorts the result.",
        "BY": "BY follows ORDER or GROUP and names the column.",
        "GROUP": "GROUP BY makes one row per distinct value.",
        "HAVING": "HAVING filters groups after GROUP BY.",
        "JOIN": "JOIN pairs rows from two tables.",
        "LEFT": "LEFT JOIN keeps every row of the left table.",
        "ON": "ON gives the condition that pairs rows in a JOIN.",
        "AS": "AS gives a column or table a new name.",
        "COUNT": "COUNT counts rows.",
        "SUM": "SUM adds a column's values.",
        "AVG": "AVG averages a column's values.",
        "LIMIT": "LIMIT keeps only the first few rows.",
        "DESC": "DESC sorts from largest to smallest.",
        "INSERT": "INSERT INTO adds rows.",
        "UPDATE": "UPDATE changes existing rows.",
        "DELETE": "DELETE removes rows.",
        "CREATE": "CREATE makes a new table or index.",
        "WITH": "WITH defines a named temporary result.",
        "CASE": "CASE chooses a value by conditions.",
        "LIKE": "LIKE matches text against a pattern.",
    },
    "rust": {
        "fn": "fn defines a function.",
        "let": "let binds a value to a name.",
        "mut": "mut lets a binding change.",
        "println": "println! prints a line.",
        "struct": "struct defines a type with named fields.",
        "impl": "impl adds methods to a type.",
        "enum": "enum defines a type that is one of several variants.",
        "match": "match compares a value against patterns.",
        "trait": "trait names behaviour types can implement.",
        "use": "use brings a path into scope.",
        "for": "for loops over an iterator.",
        "if": "if runs its block when the condition is true.",
        "Some": "Some wraps a value that is present.",
        "None": "None means no value.",
        "Ok": "Ok wraps a successful result.",
        "String": "String is owned, growable text.",
        "move": "move gives a closure ownership of what it uses.",
        "self": "self is the value a method was called on.",
    },
    "javascript": {
        "console": "console.log prints to the output.",
        "log": "console.log prints to the output.",
        "const": "const declares a name that is not reassigned.",
        "let": "let declares a name that can change.",
        "function": "function declares a function.",
        "return": "return gives back the function's result.",
        "for": "for loops over values.",
        "of": "for ... of visits each value of an array.",
        "class": "class defines a blueprint for objects.",
        "new": "new creates an object from a class.",
        "this": "this is the object a method was called on.",
        "async": "async marks a function that can await.",
        "await": "await pauses until a promise settles.",
        "try": "try runs code that might throw.",
        "catch": "catch receives an error thrown in try.",
        "yield": "yield hands out the next value of a generator.",
    },
}


def _lesson(lesson: Lesson) -> dict[str, object]:
    """A lesson as the page gets it: the challenge without its solution."""
    from laptop_agent.course_practice import CHALLENGES, TEACH
    from laptop_agent.course_visuals import run_learner_sql

    challenge = CHALLENGES[lesson.id]
    expected: dict[str, object] = {"output": challenge.output}
    if lesson.id.startswith("sql-"):
        run = run_learner_sql(challenge.solution)
        expected = {"cols": run.get("cols", []), "rows": run.get("rows", [])}
    return {
        **asdict(lesson),
        "teach": TEACH[lesson.id],
        "challenge": {
            "task": challenge.task,
            "goals": [list(goal) for goal in challenge.goals],
            "hints": list(challenge.hints),
            "expected": expected,
        },
    }


@functools.cache
def course_payload() -> dict[str, object]:
    """Everything the Code page's course needs, in one response. Built once: nothing in it changes."""
    from laptop_agent.course_visuals import lesson_visuals, sql_start_tables

    return {
        "levels": list(LEVELS),
        "languages": [
            {"id": key, "name": name, "lessons": [_lesson(lesson) for lesson in COURSE[key]]}
            for key, name in LANGUAGES.items()
        ],
        "sql_setup": SQL_SETUP,
        "sql_tables": sql_start_tables(),
        "visuals": lesson_visuals(),
        "symbols": _SYMBOLS,
        "language_symbols": _LANGUAGE_SYMBOLS,
        "keywords": _KEYWORDS,
    }
