"""Each course lesson's teaching text and its practice challenge.

A lesson runs in three steps on the Code page: **Learn** (``TEACH``: the idea, small worked
examples, the usual mistake), **Example** (the lesson's program, played line by line), and
**Try it** (``CHALLENGES``: a task on a blank editor). The challenge's solution never reaches
the page; it is how the expected output is known and how the tests prove the task can be
done. Python and SQL solutions are run by the tests; JavaScript and Rust ones where node and
rustc are installed. ``goals`` are the checklist the page ticks live as the learner types:
each is a label and a pattern the learner's code should contain. ``hints`` are given one at a
time, the last being the line that solves the step.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Challenge:
    task: str
    solution: str
    output: str  # empty for SQL: the expected rows come from running the solution
    goals: tuple[tuple[str, str], ...]
    hints: tuple[str, ...]


TEACH: dict[str, str] = {
    # ------------------------------------------------------------------ Python
    "py-print": """A program is a list of instructions the computer runs **top to bottom**. The first one to learn is `print`: it shows a value on the screen.

```python
print("Hi there")     # Hi there
print(3 + 4)          # 7
print("Age:", 30)     # Age: 30
```

- Text (a **string**) goes inside quotes. The quotes are not shown.
- Numbers need no quotes, and Python works the sum out first.
- Commas print several values with a space between them.

**Watch out:** `Print` with a capital P is a different name Python does not know, and every `(` needs its `)`.""",
    "py-variables": """A **variable** is a name stuck on a value, like a label on a box. `=` means *store*: the value on the right goes into the name on the left.

```python
score = 10
score = score + 5     # read 10, add 5, store 15
print(score)          # 15
```

- Names use letters, digits and `_`, and cannot start with a digit: `total_2` works, `2total` does not.
- Case matters: `Score` and `score` are two different boxes.
- A name must be given a value before you use it, or Python stops with a `NameError`.""",
    "py-math": """Python is a calculator with rules you already know: `*` and `/` happen before `+` and `-`, and brackets go first.

```python
print(2 + 3 * 4)      # 14
print((2 + 3) * 4)    # 20
print(7 / 2)          # 3.5  (always a decimal)
print(7 // 2)         # 3    (whole number part)
print(7 % 2)          # 1    (the remainder)
print(3 ** 2)         # 9    (power)
```

`//` and `%` are a pair: 7 sweets shared by 2 people is `7 // 2 = 3` each with `7 % 2 = 1` left over. `%` is also how you test *even or odd*: `n % 2` is 0 for even numbers.""",
    "py-strings": """Strings are text. You can glue them, measure them and change them.

```python
first = "Ada"
print("Hi " + first)        # Hi Ada
print(len(first))           # 3
print(first.upper())        # ADA
print(f"{first} is {36}")   # Ada is 36
```

- `+` joins strings; `len` counts characters.
- A **method** is a function that belongs to a value: `.upper()`, `.lower()`, `.title()`.
- An **f-string** (`f` before the quote) swaps each `{...}` for its value. It is the cleanest way to build a sentence from variables.

**Watch out:** `"Age: " + 30` fails, because text and a number cannot be added. Use an f-string instead.""",
    "py-if": """`if` lets a program choose. Python checks the condition; if it is `True` it runs the indented block under it.

```python
age = 15
if age >= 18:
    print("adult")
else:
    print("not yet")       # this one runs
```

- Comparisons: `==` equal, `!=` not equal, `<`, `>`, `<=`, `>=`.
- `elif` tries another condition, in order. The **first** true one wins and the rest are skipped.
- The colon `:` opens the block, and the indentation (4 spaces) is what puts lines inside it.

**Watch out:** `=` stores a value and `==` compares, so `if age = 18:` is an error.""",
    "py-lists": """A **list** keeps many values in order, inside square brackets.

```python
days = ["mon", "tue", "wed"]
print(days[0])        # mon    (counting starts at 0)
print(days[-1])       # wed    (-1 is the last)
days.append("thu")    # add to the end
print(len(days))      # 4
print(days)           # ['mon', 'tue', 'wed', 'thu']
```

Think of numbered lockers: the number is the **index**, and the first locker is 0, not 1. Asking for a locker that does not exist (`days[10]`) stops the program with an `IndexError`.""",
    "py-for": """A `for` loop repeats a block once for **each item**, giving it a name each time round.

```python
for day in ["mon", "tue"]:
    print("Today is", day)
# Today is mon
# Today is tue

for i in range(3):
    print(i)            # 0, 1, 2
```

- `range(3)` counts 0, 1, 2: it stops **before** the end number.
- `range(1, 4)` counts 1, 2, 3.
- Everything indented under the `for` line runs on every pass.""",
    "py-functions": """A **function** is a named recipe: you write it once with `def`, then call it whenever you need it.

```python
def add(a, b):
    return a + b

total = add(2, 3)     # a is 2, b is 3
print(total)          # 5
```

- The names in brackets are **parameters**: the inputs.
- `return` hands a value back to whoever called the function and ends it.
- A default (`def greet(name, greeting="Hi")`) is used when the caller leaves that input out.

**Watch out:** `print` inside a function shows something, but `return` is what gives the value back to use.""",
    "py-dicts": """A **dictionary** stores pairs: a **key** you look up and its **value**, like a word and its meaning.

```python
phone = {"ana": "555-1", "ben": "555-2"}
print(phone["ana"])        # 555-1
phone["cy"] = "555-3"      # add a new pair
for name, number in phone.items():
    print(name, number)
```

- Keys are usually strings and must be unique.
- Looking up a key that is not there raises a `KeyError`; `phone.get("zed")` gives `None` instead.
- `.items()` gives each key with its value, so a `for` loop can take both.""",
    "py-comprehensions": """A **list comprehension** builds a new list from an old one in a single line. Read it as English: *give me X for each item, if it passes a test*.

```python
nums = [1, 2, 3, 4]
doubled = [n * 2 for n in nums]          # [2, 4, 6, 8]
big = [n for n in nums if n > 2]          # [3, 4]
```

It is the same as a `for` loop that appends to an empty list, only shorter:

```python
doubled = []
for n in nums:
    doubled.append(n * 2)
```""",
    "py-errors": """When something goes wrong, Python **raises** an error and the program stops. `try` / `except` lets you catch it and carry on.

```python
try:
    number = int("12a")
except ValueError:
    print("That is not a whole number")
```

- Only the error type you name is caught: `ValueError`, `ZeroDivisionError`, `KeyError`, ...
- `except ValueError as err:` keeps the error, so you can print its message.
- Put as little as possible inside `try`, so you only catch the failure you expect.""",
    "py-classes": """A **class** is a blueprint; an **object** is one thing made from it. Each object carries its own data.

```python
class Cat:
    def __init__(self, name):
        self.name = name          # stored on this cat

    def meow(self):
        return f"{self.name}: meow"

tom = Cat("Tom")
print(tom.meow())                  # Tom: meow
```

- `__init__` runs when an object is made, to set it up.
- `self` means *this object*: `self.name` is this cat's name.
- A method is a function inside a class; call it with a dot: `tom.meow()`.""",
    "py-generators": """A **generator** hands out values one at a time instead of building them all at once. `yield` gives one value and pauses the function right there; asking for the next value resumes it.

```python
def numbers():
    yield 1
    yield 2

for n in numbers():
    print(n)          # 1, then 2
```

This matters for big or endless sequences: a generator of a million numbers costs almost no memory, because only one number exists at a time. `list(...)` collects every value when you do want them all.""",
    "py-decorators": """Functions are values too: you can pass one to another function and get a new one back. A **decorator** does exactly that, to add behaviour around a function without changing its code.

```python
def loud(func):
    def wrapper():
        return func().upper() + "!"
    return wrapper

@loud
def hi():
    return "hi"

print(hi())       # HI!
```

`@loud` above `def hi` means `hi = loud(hi)`. Real uses: timing a function, logging every call, checking permissions.""",
    "py-dataclasses": """`@dataclass` writes the boring parts of a class for you. List the fields with their types and you get `__init__` and a readable print for free.

```python
from dataclasses import dataclass

@dataclass
class Book:
    title: str
    pages: int

b = Book("Dune", 412)
print(b)            # Book(title='Dune', pages=412)
print(b.pages)      # 412
```

`title: str` is a **type hint**: it says what kind of value belongs there. Python does not enforce it while running, but editors and tools use it to catch mistakes early.""",
    "py-context": """Some work needs a clean start and a guaranteed finish: open a file and close it, take a lock and release it. A **context manager** does both with `with`.

```python
with open("notes.txt") as f:
    text = f.read()
# the file is closed here, even if read() failed
```

You can write your own with `@contextmanager`: the code before `yield` runs on the way in, the code after it on the way out.""",
    "py-async": """**Async** code waits without blocking. While one task waits (for the network, a timer), another can run.

```python
import asyncio

async def slow(n):
    await asyncio.sleep(1)     # wait 1 second, letting others run
    return n

async def main():
    a, b = await asyncio.gather(slow(1), slow(2))
    print(a, b)                # takes about 1 second, not 2

asyncio.run(main())
```

- `async def` makes a **coroutine**; calling it does nothing until it is awaited.
- `await` can only be used inside an `async def`.
- `asyncio.run(main())` starts the whole thing.""",
    # ------------------------------------------------------------------ SQL
    "sql-select": """A database keeps data in **tables**: rows are records, columns are their fields. SQL asks questions of those tables.

```sql
SELECT * FROM people;          -- every column, every row
SELECT name FROM people;       -- just one column
```

- `SELECT` says *which columns*; `*` means all of them.
- `FROM` says *which table*.
- The `;` ends the statement. Keywords are usually written in CAPITALS so they stand out, though SQL itself does not mind.

Our practice database has `people (id, name, city, age)` and `orders (id, person_id, item, amount)`.""",
    "sql-where": """`WHERE` filters rows: only the rows where its condition is true come back.

```sql
SELECT name FROM people WHERE age >= 30;
SELECT * FROM people WHERE city = 'Paris';
SELECT * FROM people WHERE city <> 'Paris';   -- not Paris
```

- Text values go in **single quotes**: `'Paris'`.
- `=` compares (SQL has no `==`), and `<>` means *not equal*.
- Numbers need no quotes.""",
    "sql-order": """Rows come back in no promised order unless you ask with `ORDER BY`.

```sql
SELECT name, age FROM people ORDER BY age;          -- youngest first
SELECT name, age FROM people ORDER BY age DESC;     -- oldest first
SELECT name FROM people ORDER BY city, name;        -- by city, then name
SELECT name FROM people ORDER BY age DESC LIMIT 1;  -- just the oldest
```

`ASC` (smallest first) is the default; `DESC` reverses it. `LIMIT n` keeps only the first n rows *after* sorting, so together they answer "top 3" questions.""",
    "sql-like": """Conditions combine with `AND` (both must be true) and `OR` (either). Brackets make the meaning clear.

```sql
SELECT name FROM people WHERE city = 'London' AND age > 40;
SELECT name FROM people WHERE city = 'Rome' OR city = 'Paris';
SELECT name FROM people WHERE name LIKE 'B%';    -- starts with B
SELECT name FROM people WHERE name LIKE '%a';    -- ends with a
```

In `LIKE`, `%` stands for *any run of characters* and `_` for exactly one.""",
    "sql-aggregate": """**Aggregate** functions squash many rows into one answer.

```sql
SELECT COUNT(*) FROM people;           -- how many rows
SELECT AVG(age) FROM people;           -- average
SELECT MIN(age), MAX(age) FROM people; -- smallest, largest
SELECT SUM(amount) FROM orders;        -- total
```

`AS` gives the answer column a readable name: `SELECT COUNT(*) AS total FROM people;`.""",
    "sql-group": """`GROUP BY` sorts rows into buckets that share a value, then an aggregate runs **once per bucket**.

```sql
SELECT city, COUNT(*) AS people
FROM people
GROUP BY city;
-- London 2, Paris 1, Rome 1
```

Picture the rows being dealt into piles by city, then each pile counted. Every column you SELECT must either be in the `GROUP BY` or be inside an aggregate, because one pile can only show one value per column.""",
    "sql-join": """Data is split across tables to avoid repeating it: an order stores `person_id`, not the person's whole name and city. A `JOIN` puts them back together.

```sql
SELECT people.name, orders.item
FROM orders
JOIN people ON people.id = orders.person_id;
```

`ON` says which rows belong together. Short **aliases** keep it readable: `FROM orders AS o JOIN people AS p ON p.id = o.person_id`, then write `p.name`, `o.item`.""",
    "sql-left-join": """A plain `JOIN` drops rows with no partner: someone with no orders vanishes. `LEFT JOIN` keeps **every row of the left table**, and fills the missing side with `NULL`.

```sql
SELECT p.name, o.item
FROM people AS p
LEFT JOIN orders AS o ON o.person_id = p.id;
-- Di appears, with NULL as the item
```

`COUNT(o.id)` counts only real matches (NULLs are skipped), so it gives 0 for someone with no orders. `COALESCE(x, 0)` swaps a NULL for 0.""",
    "sql-having": """`WHERE` and `HAVING` both filter, at different moments:

- `WHERE` filters **rows**, before grouping.
- `HAVING` filters **groups**, after grouping, so it can use `COUNT`, `SUM`, ...

```sql
SELECT city, COUNT(*) AS n
FROM people
WHERE age > 20          -- rows first
GROUP BY city
HAVING COUNT(*) >= 2;   -- then groups
```""",
    "sql-modify": """SQL changes data as well as reading it.

```sql
INSERT INTO people (name, city, age) VALUES ('Zoe', 'Oslo', 30);
UPDATE people SET city = 'Berlin' WHERE name = 'Zoe';
DELETE FROM people WHERE name = 'Zoe';
```

**Watch out:** `UPDATE` and `DELETE` without a `WHERE` change **every row**. Write the `WHERE` first, and test it with a `SELECT` before you run the change.""",
    "sql-subquery": """A **subquery** is a query inside brackets whose answer feeds the outer query.

```sql
-- people who ordered a book
SELECT name FROM people
WHERE id IN (SELECT person_id FROM orders WHERE item = 'book');

-- people older than the average
SELECT name FROM people
WHERE age > (SELECT AVG(age) FROM people);
```

`IN (...)` checks membership in a list of values; `NOT IN (...)` the opposite.""",
    "sql-cte": """A **CTE** (common table expression) names a step with `WITH`, so a long query reads top to bottom like a recipe.

```sql
WITH adults AS (
  SELECT * FROM people WHERE age >= 30
)
SELECT city, COUNT(*) FROM adults GROUP BY city;
```

The named result (`adults`) exists only for that one statement. You can chain several: `WITH a AS (...), b AS (... FROM a ...) SELECT ... FROM b;`.""",
    "sql-window": """A **window function** computes across related rows but, unlike `GROUP BY`, keeps every row.

```sql
SELECT name, city, age,
  AVG(age) OVER (PARTITION BY city) AS city_avg
FROM people;
```

- `OVER (...)` turns an aggregate or ranking into a window function.
- `PARTITION BY` splits rows into groups that do not see each other.
- `ORDER BY` inside `OVER` orders each group, for `ROW_NUMBER()`, `RANK()` and running totals.""",
    "sql-case": """`CASE` is SQL's if / else, used inside a query to compute a value per row.

```sql
SELECT name,
  CASE
    WHEN age < 30 THEN 'young'
    WHEN age < 40 THEN 'middle'
    ELSE 'older'
  END AS band
FROM people;
```

The first `WHEN` that is true decides the value; `ELSE` covers everything else; `END` closes it, and `AS` names the new column.""",
    "sql-schema": """Tables are designed with `CREATE TABLE`: each column gets a name, a type and rules.

```sql
CREATE TABLE pets (
  id INTEGER PRIMARY KEY,      -- a unique number for each row
  name TEXT NOT NULL,          -- must always be given
  owner_id INTEGER
);
```

- `PRIMARY KEY` identifies each row; SQLite fills it in for you.
- `NOT NULL` refuses missing values; `UNIQUE` refuses duplicates.
- `CREATE INDEX` speeds up searching by a column, like the index at the back of a book.""",
    # ------------------------------------------------------------------ JavaScript
    "js-log": """JavaScript runs in every web browser. `console.log` prints a value to the console, the developer's output window.

```js
console.log("Hi there");   // Hi there
console.log(3 + 4);        // 7
console.log("Age:", 30);   // Age: 30
```

- Text goes in quotes: `"double"` or `'single'`, as long as they match.
- A statement ends with `;`.
- `//` starts a comment, which JavaScript ignores.""",
    "js-variables": """Variables are declared with `const` or `let`.

```js
const name = "Sam";   // never reassigned
let score = 0;        // will change
score = score + 5;
score += 5;           // the same, shorter
console.log(`${name} has ${score}`);   // Sam has 10
```

- Prefer `const`; use `let` only when the value must change.
- A **template string** uses backticks and fills each `${...}`.

**Watch out:** reassigning a `const` throws a `TypeError`.""",
    "js-conditions": """`if` / `else` chooses which code runs.

```js
const temp = 25;
if (temp > 30) {
  console.log("hot");
} else if (temp > 15) {
  console.log("warm");     // this one
} else {
  console.log("cold");
}
```

- Use `===` to compare: it checks the value **and** the type. `==` converts types first and surprises people (`"1" == 1` is true).
- The **ternary** `test ? a : b` picks a value in one line.""",
    "js-loops": """Loops repeat work.

```js
for (const fruit of ["apple", "pear"]) {
  console.log(fruit);
}

for (let i = 0; i < 3; i++) {
  console.log(i);          // 0, 1, 2
}
```

- `for ... of` visits each **value** of an array: the one you will use most.
- The classic `for (start; test; step)` counts: start at 0, keep going while `i < 3`, add 1 each time.""",
    "js-functions": """Functions package code to reuse.

```js
function area(w, h) {
  return w * h;
}
const half = (n) => n / 2;      // arrow function
console.log(area(3, 4), half(10));   // 12 5
```

- `return` sends the result back. Without it the function gives `undefined`.
- An arrow function with no braces returns its expression automatically.""",
    "js-objects": """An **object** groups named values (properties).

```js
const car = { brand: "Kia", year: 2020 };
console.log(car.brand);       // Kia
car.color = "red";            // add a property
console.log(car["year"]);     // 2020
console.log(Object.keys(car)); // [ 'brand', 'year', 'color' ]
```

Dot notation (`car.brand`) is the usual way; square brackets work when the name is in a variable.""",
    "js-array-methods": """Arrays have methods that take a function and apply it to every item.

```js
const nums = [1, 2, 3, 4];
nums.map((n) => n * 2);             // [2, 4, 6, 8]
nums.filter((n) => n > 2);          // [3, 4]
nums.reduce((sum, n) => sum + n, 0); // 10
```

- `map` transforms each item; the new array has the same length.
- `filter` keeps the items whose test is true.
- `reduce` folds everything into one value. Its second argument is the starting value.""",
    "js-destructuring": """**Destructuring** unpacks values into variables; **spread** (`...`) copies them out.

```js
const [a, b] = [10, 20];              // a = 10, b = 20
const { name, age } = { name: "Li", age: 9 };
const more = [...[1, 2], 3];          // [1, 2, 3]
const merged = { ...{ x: 1 }, y: 2 }; // { x: 1, y: 2 }
```

Spread makes copies, so you can build a new object or array without changing the original.""",
    "js-classes": """A **class** is a blueprint for objects with data and behaviour.

```js
class Dog {
  constructor(name) {
    this.name = name;
  }
  bark() {
    return `${this.name}: woof`;
  }
}
const rex = new Dog("Rex");
console.log(rex.bark());   // Rex: woof
```

`constructor` runs on `new`; `this` is the object being made. A field starting with `#` is private to the class.""",
    "js-closures": """A function remembers the variables around where it was **created**, even after that outer function has finished. That memory is a **closure**.

```js
function makeGreeter(greeting) {
  return (name) => `${greeting}, ${name}`;
}
const hi = makeGreeter("Hi");
console.log(hi("Ana"));     // Hi, Ana
```

`hi` keeps its own `greeting`. Closures are how JavaScript gives functions private state.""",
    "js-async": """Slow work (network, timers) returns a **Promise**: a value that arrives later. `await` waits for it without freezing the page.

```js
async function load() {
  const res = await fetch("/data.json");
  const data = await res.json();
  console.log(data);
}
```

- `await` only works inside an `async` function.
- An `async` function always returns a Promise.""",
    "js-errors": """Errors are **thrown**, and `try` / `catch` handles them.

```js
try {
  undefinedFunction();
} catch (err) {
  console.log(err.name);      // ReferenceError
  console.log(err.message);
}
```

- `err.name` is the kind of error, `err.message` the details.
- You can `throw new Error("bad input")` yourself.
- `finally { ... }` runs whether or not something failed.""",
    "js-generators": """A **generator** (`function*`) can pause with `yield` and resume later, producing values on demand.

```js
function* letters() {
  yield "a";
  yield "b";
}
const it = letters();
it.next().value;   // "a"
it.next().value;   // "b"
[...letters()];    // ["a", "b"]
```

Spread (`[...]`) or `for ... of` pulls every value out until the generator finishes.""",
    # ------------------------------------------------------------------ Rust
    "rs-hello": """Rust is a fast, safe language: its compiler checks your program thoroughly **before** it runs. Every program starts in `fn main`.

```rust
fn main() {
    println!("Hi there");
    println!("{}", 3 + 4);        // 7
    println!("{} and {}", 1, 2);  // 1 and 2
}
```

- `println!` is a **macro** (the `!` says so) that prints a line.
- `{}` in the text is filled by the values after the comma, in order.
- Statements end with `;`, and code blocks live in `{ }`.""",
    "rs-variables": """`let` makes a variable, and it **cannot change** unless you say `mut`.

```rust
let name = "Ferris";
let mut count = 1;
count += 1;          // fine: count is mut
// name = "Bob";     // error: name is not mut
println!("{name} {count}");
```

Rust is strict on purpose: a value that cannot change cannot be changed by mistake. Write `{name}` inside the text to print a variable directly.""",
    "rs-functions": """Functions declare the **type** of every input and of the output.

```rust
fn add(a: i32, b: i32) -> i32 {
    a + b          // no semicolon: this is the returned value
}

fn main() {
    println!("{}", add(2, 3));   // 5
}
```

- `i32` is a 32-bit whole number; `f64` a decimal; `&str` a piece of text; `bool` true/false.
- `-> i32` is the return type.
- The **last line without a semicolon** is the result. Adding `;` there turns it into a statement and the compiler complains.""",
    "rs-control": """Rust's `if` and loops look familiar, with braces always required.

```rust
let n = 7;
if n > 5 {
    println!("big");
} else {
    println!("small");
}

for i in 0..3 {        // 0, 1, 2
    println!("{i}");
}
for i in 1..=3 {       // 1, 2, 3  (=3 includes the end)
    println!("{i}");
}
```

No brackets around the condition, but the `{ }` block is never optional.""",
    "rs-vec": """A `Vec` is a list that can grow; a `String` is text you own and can change.

```rust
let mut v = vec![10, 20];
v.push(30);
println!("{:?}", v);        // [10, 20, 30]
println!("{}", v[0]);       // 10
println!("{}", v.len());    // 3

let mut s = String::from("hi");
s.push_str(" there");
```

`{:?}` is the **debug** format: it prints things like lists that `{}` cannot.""",
    "rs-borrowing": """**Ownership** is Rust's big idea. Every value has one owner, and when the owner ends, the value is freed. No garbage collector, no leaks.

```rust
let a = String::from("hi");
let b = a;              // ownership MOVES to b
// println!("{a}");     // error: a gave its value away

let c = String::from("yo");
show(&c);               // & lends c, it is not moved
println!("{c}");        // still fine
```

`&` creates a **reference** (a borrow): the function can read it, but the owner keeps it.""",
    "rs-structs": """A `struct` defines your own type with named fields; `impl` gives it methods.

```rust
struct User {
    name: String,
    age: u32,
}

impl User {
    fn greet(&self) -> String {
        format!("Hi, {}", self.name)
    }
}

let u = User { name: String::from("Ana"), age: 30 };
println!("{}", u.greet());   // Hi, Ana
```

`&self` means the method borrows the struct it is called on.""",
    "rs-enums": """An `enum` is a value that is **one of** a fixed set of variants, and each variant can carry data.

```rust
enum Coin {
    Penny,
    Euro(u32),
}

fn value(c: Coin) -> u32 {
    match c {
        Coin::Penny => 1,
        Coin::Euro(n) => n * 100,
    }
}
```

`match` must handle **every** variant, so the compiler catches the case you forgot.""",
    "rs-option": """Rust has no `null`. A value that might be missing is an `Option`:

```rust
let maybe: Option<i32> = Some(5);
let nothing: Option<i32> = None;

match maybe {
    Some(n) => println!("got {n}"),
    None => println!("empty"),
}
```

Because the type says *might be missing*, you are forced to handle `None`. The famous "null pointer" crash cannot happen.""",
    "rs-result": """Operations that can fail return `Result`: `Ok(value)` or `Err(error)`.

```rust
let good = "42".parse::<i32>();   // Ok(42)
let bad = "x".parse::<i32>();     // Err(...)

fn double(s: &str) -> Result<i32, std::num::ParseIntError> {
    let n = s.parse::<i32>()?;   // ? = return the error now if it failed
    Ok(n * 2)
}
```

`?` keeps error handling short: on `Err` it returns straight away, on `Ok` it unwraps the value.""",
    "rs-traits": """A **trait** describes behaviour a type promises to have, like an interface.

```rust
trait Describe {
    fn describe(&self) -> String;
}

struct Cat;

impl Describe for Cat {
    fn describe(&self) -> String {
        "a cat".to_string()
    }
}
```

Functions can then accept *anything that implements Describe*, whatever its type.""",
    "rs-iterators": """Iterators process sequences step by step, and **closures** (`|x| ...`) say what to do with each item.

```rust
let v = vec![1, 2, 3, 4];
let doubled: Vec<i32> = v.iter().map(|x| x * 2).collect();   // [2, 4, 6, 8]
let total: i32 = v.iter().sum();                             // 10
```

Iterators are **lazy**: nothing happens until something like `collect` or `sum` asks for the values.""",
    "rs-generics": """**Generics** let one function work for many types. `T` is a placeholder type, and **trait bounds** say what T must be able to do.

```rust
fn show_twice<T: std::fmt::Display>(x: T) {
    println!("{x} {x}");
}

show_twice(5);       // 5 5
show_twice("hi");    // hi hi
```

`T: Display` means *any type that can be printed with {}*. The compiler makes a fast version for each type you use.""",
    "rs-lifetimes": """A reference must never outlive the value it points at. **Lifetimes** (`'a`) tell the compiler how long references live, when it cannot work it out alone.

```rust
fn pick<'a>(x: &'a str, y: &'a str) -> &'a str {
    if x.len() > y.len() { x } else { y }
}
```

`'a` says: the returned reference lives no longer than both inputs. Most of the time Rust infers lifetimes and you never write them; you need them when a function returns one of several references.""",
    "rs-hashmap": """A `HashMap` stores key → value pairs, like a Python dictionary.

```rust
use std::collections::HashMap;

let mut scores = HashMap::new();
scores.insert("ana", 10);
scores.insert("ben", 7);
println!("{}", scores["ana"]);                 // 10
*scores.entry("cy").or_insert(0) += 5;         // add or update
```

`entry(key).or_insert(default)` is the idiom for counting: it gives you the current value, creating it first if it is missing.""",
    "rs-threads": """Threads run code **at the same time**. Rust's ownership rules make threads safe: the compiler refuses code where two threads could fight over the same data.

```rust
use std::thread;

let handle = thread::spawn(|| {
    1 + 2
});
let result = handle.join().unwrap();   // wait for the thread
println!("{result}");                  // 3
```

`move` before a closure hands it ownership of the values it uses, so the new thread has its own copy.""",
}


def _c(task: str, solution: str, output: str, goals: tuple[tuple[str, str], ...], hints: tuple[str, ...]) -> Challenge:
    return Challenge(task, solution, output, goals, hints)


CHALLENGES: dict[str, Challenge] = {
    # ------------------------------------------------------------------ Python
    "py-print": _c(
        "Make the program print two lines: `I am learning Python`, then the answer to 6 times 7. "
        "Let Python do the maths: do not type 42 yourself.",
        'print("I am learning Python")\nprint(6 * 7)',
        "I am learning Python\n42",
        (
            ("prints the sentence", r"print\s*\(\s*[\"']I am learning Python[\"']\s*\)"),
            ("multiplies 6 by 7", r"6\s*\*\s*7"),
        ),
        (
            "Use print twice, one per line.",
            "Text needs quotes; maths does not.",
            'print("I am learning Python") then print(6 * 7)',
        ),
    ),
    "py-variables": _c(
        "Store `Tokyo` in a variable called `city` and the number `14` in a variable called `millions`. Then print "
        "`Tokyo has 14 million people` using the two variables, not by typing Tokyo or 14 again.",
        'city = "Tokyo"\nmillions = 14\nprint(city, "has", millions, "million people")',
        "Tokyo has 14 million people",
        (
            ("makes city", r"\bcity\s*=\s*[\"']Tokyo[\"']"),
            ("makes millions", r"\bmillions\s*=\s*14\b"),
            ("prints using them", r"print\s*\(.*city.*millions"),
        ),
        (
            "Two lines with = come first.",
            "print can take several values separated by commas.",
            'print(city, "has", millions, "million people")',
        ),
    ),
    "py-math": _c(
        "Two pizzas have 8 slices each and 3 friends share them equally. Store the total slices in `slices`, then "
        "print how many whole slices each friend gets, then how many are left over.",
        "slices = 2 * 8\nprint(slices // 3)\nprint(slices % 3)",
        "5\n1",
        (("works out the total", r"\bslices\s*=\s*"), ("whole slices each", r"//\s*3"), ("the leftovers", r"%\s*3")),
        ("Total slices is 2 * 8.", "// gives the whole part of a division.", "% gives the remainder: slices % 3"),
    ),
    "py-strings": _c(
        'Set `name = "ada"`. Print `Hello, ADA! Your name has 3 letters.` using an f-string, `.upper()` and `len`, so '
        "it would still be right for any other name.",
        'name = "ada"\nprint(f"Hello, {name.upper()}! Your name has {len(name)} letters.")',
        "Hello, ADA! Your name has 3 letters.",
        (
            ("uses an f-string", r"f[\"']"),
            ("upper-cases the name", r"name\.upper\(\)"),
            ("counts with len", r"len\(\s*name\s*\)"),
        ),
        (
            "Start with f before the opening quote.",
            "Inside {} you can call methods: {name.upper()}",
            "{len(name)} gives the letter count",
        ),
    ),
    "py-if": _c(
        "Set `score = 72`. Print `A` for 90 or more, `B` for 70 or more, and `C` otherwise. Use if, elif and else.",
        'score = 72\nif score >= 90:\n    print("A")\nelif score >= 70:\n    print("B")\nelse:\n    print("C")',
        "B",
        (("an if", r"(?m)^\s*if\s+score"), ("an elif", r"(?m)^\s*elif\s+score"), ("an else", r"(?m)^\s*else\s*:")),
        (
            "Check the biggest grade first.",
            "Each header line ends with a colon, and the print under it is indented.",
            "elif score >= 70:",
        ),
    ),
    "py-lists": _c(
        "Make a list `nums` holding 4, 8 and 15. Append 16. Print the second item, then the whole list.",
        "nums = [4, 8, 15]\nnums.append(16)\nprint(nums[1])\nprint(nums)",
        "8\n[4, 8, 15, 16]",
        (
            ("makes the list", r"\bnums\s*=\s*\["),
            ("appends 16", r"nums\.append\(\s*16\s*\)"),
            ("reads an item", r"nums\[\s*1\s*\]"),
        ),
        (
            "Square brackets make a list.",
            "The second item is index 1, because counting starts at 0.",
            "nums.append(16)",
        ),
    ),
    "py-for": _c(
        "Print the 3 times table from 1 to 4, one line each, like `3 x 1 = 3`. Use a for loop with range.",
        'for n in range(1, 5):\n    print(f"3 x {n} = {3 * n}")',
        "3 x 1 = 3\n3 x 2 = 6\n3 x 3 = 9\n3 x 4 = 12",
        (("a for loop", r"(?m)^\s*for\s+\w+\s+in\s+range"), ("prints inside it", r"(?m)^\s+print")),
        ("range(1, 5) counts 1 to 4.", "An f-string can do maths: {3 * n}", 'print(f"3 x {n} = {3 * n}")'),
    ),
    "py-functions": _c(
        "Write `area(width, height=1)` that returns width times height. Print `area(3, 4)`, then `area(5)`.",
        "def area(width, height=1):\n    return width * height\n\nprint(area(3, 4))\nprint(area(5))",
        "12\n5",
        (
            ("defines area", r"(?m)^\s*def\s+area\s*\("),
            ("height defaults to 1", r"height\s*=\s*1"),
            ("returns", r"(?m)^\s+return\b"),
        ),
        ("Start with def area(width, height=1):", "Inside, return the product.", "return width * height"),
    ),
    "py-dicts": _c(
        'Make `prices = {"tea": 2, "cake": 4}`, add `"juice"` costing 3, print the price of cake, then loop and print '
        "each item like `tea costs 2`.",
        'prices = {"tea": 2, "cake": 4}\nprices["juice"] = 3\nprint(prices["cake"])\nfor item, cost in prices.items():\n'
        '    print(item, "costs", cost)',
        "4\ntea costs 2\ncake costs 4\njuice costs 3",
        (
            ("adds juice", r"prices\[\s*[\"']juice[\"']\s*\]\s*="),
            ("looks up cake", r"prices\[\s*[\"']cake[\"']\s*\]"),
            ("loops over items", r"\.items\(\)"),
        ),
        (
            'prices["juice"] = 3 adds a pair.',
            "for item, cost in prices.items(): gives both.",
            'print(item, "costs", cost)',
        ),
    ),
    "py-comprehensions": _c(
        'Given `words = ["hi", "hello", "hey", "greetings"]`, build `lengths` (each word\'s length) and `long` (words '
        "longer than 3 letters) with comprehensions, then print both.",
        'words = ["hi", "hello", "hey", "greetings"]\nlengths = [len(w) for w in words]\n'
        "long = [w for w in words if len(w) > 3]\nprint(lengths)\nprint(long)",
        "[2, 5, 3, 9]\n['hello', 'greetings']",
        (("builds lengths", r"lengths\s*=\s*\[\s*len\("), ("filters with if", r"\bif\s+len\(")),
        ("[len(w) for w in words]", "Add if at the end to filter.", "[w for w in words if len(w) > 3]"),
    ),
    "py-errors": _c(
        "Divide 10 by 0 inside `try`. Catch the `ZeroDivisionError` and print `Can't divide by zero`.",
        'try:\n    print(10 / 0)\nexcept ZeroDivisionError:\n    print("Can\'t divide by zero")',
        "Can't divide by zero",
        (("a try", r"(?m)^\s*try\s*:"), ("catches ZeroDivisionError", r"except\s+ZeroDivisionError")),
        (
            "try: then the risky line indented.",
            "except ZeroDivisionError:",
            "Use double quotes so the apostrophe in Can't is fine.",
        ),
    ),
    "py-classes": _c(
        "Write a class `Dog` whose `__init__` stores a name, with a method `speak` returning `<name> says woof`. "
        'Print `Dog("Rex").speak()`.',
        "class Dog:\n    def __init__(self, name):\n        self.name = name\n\n    def speak(self):\n"
        '        return f"{self.name} says woof"\n\nprint(Dog("Rex").speak())',
        "Rex says woof",
        (
            ("a Dog class", r"(?m)^\s*class\s+Dog"),
            ("an __init__", r"def\s+__init__\s*\(\s*self"),
            ("stores the name", r"self\.name\s*="),
        ),
        ("def __init__(self, name):", "self.name = name keeps it.", 'return f"{self.name} says woof"'),
    ),
    "py-generators": _c(
        "Write a generator `evens(limit)` that yields 0, 2, 4, ... below `limit`. Print `list(evens(7))`.",
        "def evens(limit):\n    n = 0\n    while n < limit:\n        yield n\n        n += 2\n\nprint(list(evens(7)))",
        "[0, 2, 4, 6]",
        (("defines evens", r"def\s+evens\s*\("), ("yields", r"\byield\b")),
        (
            "Start a counter at 0 and loop while it is below limit.",
            "yield the counter, then add 2.",
            "print(list(evens(7)))",
        ),
    ),
    "py-decorators": _c(
        "Write a decorator `twice` whose wrapper calls the function two times. Decorate `hello()`, which prints `hi`, "
        "and call it once.",
        "def twice(func):\n    def wrapper():\n        func()\n        func()\n    return wrapper\n\n@twice\ndef hello():\n"
        '    print("hi")\n\nhello()',
        "hi\nhi",
        (
            ("defines twice", r"def\s+twice\s*\(\s*func"),
            ("uses @twice", r"(?m)^\s*@twice"),
            ("returns the wrapper", r"return\s+wrapper"),
        ),
        (
            "The wrapper calls func() two times.",
            "twice returns wrapper (no brackets).",
            "Put @twice right above def hello():",
        ),
    ),
    "py-dataclasses": _c(
        "Make a dataclass `Item` with `name: str` and `price: float`, and a method `total(qty: int) -> float` returning "
        'price times qty. Print `Item("pen", 1.5).total(4)`.',
        "from dataclasses import dataclass\n\n@dataclass\nclass Item:\n    name: str\n    price: float\n\n"
        '    def total(self, qty: int) -> float:\n        return self.price * qty\n\nprint(Item("pen", 1.5).total(4))',
        "6.0",
        (
            ("imports dataclass", r"from\s+dataclasses\s+import\s+dataclass"),
            ("uses @dataclass", r"(?m)^\s*@dataclass"),
            ("typed fields", r"price\s*:\s*float"),
        ),
        (
            "from dataclasses import dataclass, then @dataclass above the class.",
            "Fields are name: type lines.",
            "return self.price * qty",
        ),
    ),
    "py-context": _c(
        "With `@contextmanager`, write `box()` that prints `start`, yields, then prints `end`. Use it in a `with` block "
        "that prints `middle`.",
        'from contextlib import contextmanager\n\n@contextmanager\ndef box():\n    print("start")\n    yield\n    print("end")\n\n'
        'with box():\n    print("middle")',
        "start\nmiddle\nend",
        (
            ("imports contextmanager", r"import\s+contextmanager"),
            ("yields", r"(?m)^\s+yield\s*$"),
            ("a with block", r"(?m)^\s*with\s+box\(\)"),
        ),
        (
            "Code before yield runs first.",
            "with box(): then the indented print.",
            "The body of with runs at the yield.",
        ),
    ),
    "py-async": _c(
        "Write `async def double(n)` that awaits `asyncio.sleep(0)` and returns n * 2. In `main`, gather `double(3)` and "
        "`double(4)` and print their sum. Run it with `asyncio.run`.",
        "import asyncio\n\nasync def double(n):\n    await asyncio.sleep(0)\n    return n * 2\n\nasync def main():\n"
        "    a, b = await asyncio.gather(double(3), double(4))\n    print(a + b)\n\nasyncio.run(main())",
        "14",
        (
            ("async def double", r"async\s+def\s+double"),
            ("gathers", r"asyncio\.gather\("),
            ("runs main", r"asyncio\.run\(\s*main\(\)\s*\)"),
        ),
        (
            "Both functions are async def.",
            "a, b = await asyncio.gather(double(3), double(4))",
            "asyncio.run(main()) at the end",
        ),
    ),
    # ------------------------------------------------------------------ SQL
    "sql-select": _c(
        "Show every column of every row in the `orders` table.",
        "SELECT * FROM orders;",
        "",
        (("a SELECT", r"\bSELECT\b"), ("from orders", r"\bFROM\s+orders\b")),
        ("Same shape as the example, another table.", "* means every column.", "SELECT * FROM orders;"),
    ),
    "sql-where": _c(
        "Show the `name` and `city` of everyone older than 30.",
        "SELECT name, city FROM people WHERE age > 30;",
        "",
        (("two columns", r"SELECT\s+name\s*,\s*city"), ("a WHERE", r"\bWHERE\b"), ("older than 30", r"age\s*>\s*30")),
        ("SELECT name, city FROM people", "Add WHERE and a comparison.", "WHERE age > 30;"),
    ),
    "sql-order": _c(
        "List every name from youngest to oldest.",
        "SELECT name FROM people ORDER BY age;",
        "",
        (("ORDER BY", r"\bORDER\s+BY\b"), ("by age", r"ORDER\s+BY\s+age")),
        (
            "Youngest first is the default direction.",
            "ORDER BY goes after FROM.",
            "SELECT name FROM people ORDER BY age;",
        ),
    ),
    "sql-like": _c(
        "Find the names that start with `A` or with `C`, in alphabetical order.",
        "SELECT name FROM people WHERE name LIKE 'A%' OR name LIKE 'C%' ORDER BY name;",
        "",
        (("LIKE", r"\bLIKE\b"), ("OR", r"\bOR\b"), ("sorted", r"ORDER\s+BY\s+name")),
        ("'A%' means starts with A.", "Join two LIKE tests with OR.", "... OR name LIKE 'C%' ORDER BY name;"),
    ),
    "sql-aggregate": _c(
        "Find the oldest age and the total of all ages, in columns named `oldest` and `total`.",
        "SELECT MAX(age) AS oldest, SUM(age) AS total FROM people;",
        "",
        (("MAX", r"\bMAX\s*\("), ("SUM", r"\bSUM\s*\("), ("named columns", r"\bAS\s+oldest\b")),
        ("MAX finds the largest.", "SUM adds them up.", "SELECT MAX(age) AS oldest, SUM(age) AS total FROM people;"),
    ),
    "sql-group": _c(
        "How many orders did each item get? Show `item` and the count as `n`, sorted by item.",
        "SELECT item, COUNT(*) AS n FROM orders GROUP BY item ORDER BY item;",
        "",
        (("GROUP BY item", r"GROUP\s+BY\s+item"), ("COUNT", r"\bCOUNT\s*\("), ("sorted", r"ORDER\s+BY\s+item")),
        ("Group the orders by item.", "COUNT(*) AS n counts each group.", "... GROUP BY item ORDER BY item;"),
    ),
    "sql-join": _c(
        "Show each order's `item` next to the buyer's `city`, in order id order.",
        "SELECT o.item, p.city FROM orders AS o JOIN people AS p ON p.id = o.person_id ORDER BY o.id;",
        "",
        (
            ("a JOIN", r"\bJOIN\b"),
            ("joined on person_id", r"person_id"),
            ("sorted by order id", r"ORDER\s+BY\s+(\w+\.)?id\b"),
        ),
        (
            "orders and people are joined on person_id.",
            "Aliases keep it short: orders AS o, people AS p.",
            "ON p.id = o.person_id ORDER BY o.id;",
        ),
    ),
    "sql-left-join": _c(
        "Show every person's name with how many orders they placed (as `orders`), including people with none, in id order.",
        "SELECT p.name, COUNT(o.id) AS orders FROM people AS p LEFT JOIN orders AS o ON o.person_id = p.id "
        "GROUP BY p.id ORDER BY p.id;",
        "",
        (
            ("a LEFT JOIN", r"\bLEFT\s+JOIN\b"),
            ("counts orders", r"COUNT\s*\(\s*\w+\.id\s*\)"),
            ("grouped", r"\bGROUP\s+BY\b"),
        ),
        (
            "Everyone must stay: LEFT JOIN from people.",
            "COUNT(o.id) gives 0 when there is no match.",
            "GROUP BY p.id ORDER BY p.id;",
        ),
    ),
    "sql-having": _c(
        "Which items were ordered more than once? Show `item` and the count as `n`.",
        "SELECT item, COUNT(*) AS n FROM orders GROUP BY item HAVING COUNT(*) > 1;",
        "",
        (("GROUP BY", r"GROUP\s+BY\s+item"), ("HAVING", r"\bHAVING\b")),
        ("Group by item first.", "Filter the groups with HAVING.", "HAVING COUNT(*) > 1;"),
    ),
    "sql-modify": _c(
        "Add Fay (Lima, 33). Then add one year to everyone in London. Then show every name and age in id order.",
        "INSERT INTO people (name, city, age) VALUES ('Fay', 'Lima', 33);\nUPDATE people SET age = age + 1 WHERE city = 'London';\n"
        "SELECT name, age FROM people ORDER BY id;",
        "",
        (
            ("an INSERT", r"\bINSERT\s+INTO\b"),
            ("an UPDATE with WHERE", r"\bUPDATE\b[\s\S]*\bWHERE\b"),
            ("a final SELECT", r"\bSELECT\b"),
        ),
        (
            "Three statements, each ending with ;",
            "UPDATE people SET age = age + 1 WHERE city = 'London';",
            "Finish with SELECT name, age FROM people ORDER BY id;",
        ),
    ),
    "sql-subquery": _c(
        "Show the names of people who never placed an order.",
        "SELECT name FROM people WHERE id NOT IN (SELECT person_id FROM orders);",
        "",
        (("a subquery", r"\(\s*SELECT\b"), ("NOT IN", r"\bNOT\s+IN\b")),
        (
            "The inner query lists the person_ids that ordered.",
            "NOT IN keeps everyone else.",
            "WHERE id NOT IN (SELECT person_id FROM orders);",
        ),
    ),
    "sql-cte": _c(
        "With a CTE named `ages`, work out each city's average age (as `avg_age`), then show only the cities averaging "
        "over 30.",
        "WITH ages AS (\n  SELECT city, AVG(age) AS avg_age\n  FROM people\n  GROUP BY city\n)\n"
        "SELECT city, avg_age FROM ages WHERE avg_age > 30;",
        "",
        (("a WITH", r"(?m)^\s*WITH\s+ages\s+AS"), ("averages", r"\bAVG\s*\("), ("reads the CTE", r"FROM\s+ages\b")),
        (
            "WITH ages AS ( ... ) first.",
            "Inside: GROUP BY city with AVG(age) AS avg_age.",
            "SELECT city, avg_age FROM ages WHERE avg_age > 30;",
        ),
    ),
    "sql-window": _c(
        "Number each person's orders from biggest amount to smallest, as `rn`. Show `person_id`, `item` and `rn`, sorted "
        "by person_id then rn.",
        "SELECT person_id, item,\n  ROW_NUMBER() OVER (PARTITION BY person_id ORDER BY amount DESC) AS rn\nFROM orders\n"
        "ORDER BY person_id, rn;",
        "",
        (("ROW_NUMBER", r"ROW_NUMBER\s*\(\s*\)"), ("OVER with PARTITION BY", r"OVER\s*\(\s*PARTITION\s+BY")),
        (
            "ROW_NUMBER() OVER (...)",
            "PARTITION BY person_id ORDER BY amount DESC",
            "Finish with ORDER BY person_id, rn;",
        ),
    ),
    "sql-case": _c(
        "Label each order `big` if its amount is over 10, otherwise `small`. Show `item` and the label as `size`, in id "
        "order.",
        "SELECT item,\n  CASE WHEN amount > 10 THEN 'big' ELSE 'small' END AS size\nFROM orders\nORDER BY id;",
        "",
        (("a CASE", r"\bCASE\b"), ("closed with END", r"\bEND\b"), ("named size", r"\bAS\s+size\b")),
        (
            "CASE WHEN ... THEN ... ELSE ... END",
            "WHEN amount > 10 THEN 'big'",
            "... END AS size FROM orders ORDER BY id;",
        ),
    ),
    "sql-schema": _c(
        "Create a table `notes` with `id INTEGER PRIMARY KEY` and `body TEXT NOT NULL`, add the notes `buy milk` and "
        "`call mum`, then show every note.",
        "CREATE TABLE notes (\n  id INTEGER PRIMARY KEY,\n  body TEXT NOT NULL\n);\n"
        "INSERT INTO notes (body) VALUES ('buy milk'), ('call mum');\nSELECT * FROM notes;",
        "",
        (
            ("CREATE TABLE notes", r"CREATE\s+TABLE\s+notes"),
            ("a NOT NULL body", r"body\s+TEXT\s+NOT\s+NULL"),
            ("an INSERT", r"INSERT\s+INTO\s+notes"),
        ),
        (
            "CREATE TABLE notes ( ... );",
            "INSERT INTO notes (body) VALUES ('buy milk'), ('call mum');",
            "SELECT * FROM notes;",
        ),
    ),
    # ------------------------------------------------------------------ JavaScript
    "js-log": _c(
        "Log two lines: `I am learning JavaScript`, then the answer to 6 times 7, worked out by JavaScript.",
        'console.log("I am learning JavaScript");\nconsole.log(6 * 7);',
        "I am learning JavaScript\n42",
        (("logs the sentence", r"console\.log\(\s*[\"'`]I am learning JavaScript"), ("multiplies", r"6\s*\*\s*7")),
        ("console.log twice.", "Text in quotes, maths without.", "console.log(6 * 7);"),
    ),
    "js-variables": _c(
        'Make `const city = "Tokyo"` and `let visits = 1`. Add 2 to visits, then log `Tokyo: 3 visits` with a '
        "template string.",
        'const city = "Tokyo";\nlet visits = 1;\nvisits += 2;\nconsole.log(`${city}: ${visits} visits`);',
        "Tokyo: 3 visits",
        (("a const", r"const\s+city"), ("a let", r"let\s+visits"), ("a template string", r"`[^`]*\$\{")),
        ("visits += 2;", "Template strings use backticks.", "console.log(`${city}: ${visits} visits`);"),
    ),
    "js-conditions": _c(
        "Set `const age = 15`. Log `adult` if age is 18 or more, otherwise `minor`, in one line with `? :`.",
        'const age = 15;\nconsole.log(age >= 18 ? "adult" : "minor");',
        "minor",
        (("a ternary", r"\?[^:]+:"), ("compares with 18", r">=\s*18")),
        ("test ? whenTrue : whenFalse", "age >= 18 is the test.", 'console.log(age >= 18 ? "adult" : "minor");'),
    ),
    "js-loops": _c(
        'Loop over `["a", "b", "c"]` with `for ... of` and log each letter in capitals.',
        'for (const letter of ["a", "b", "c"]) {\n  console.log(letter.toUpperCase());\n}',
        "A\nB\nC",
        (("a for...of", r"for\s*\(\s*(const|let)\s+\w+\s+of"), ("upper case", r"\.toUpperCase\(\)")),
        ("for (const letter of [...]) { }", "Strings have .toUpperCase().", "console.log(letter.toUpperCase());"),
    ),
    "js-functions": _c(
        'Write `function greet(name)` returning `Hi, <name>!` and an arrow function `triple`. Log `greet("Max")` and '
        "`triple(5)` on one line.",
        'function greet(name) {\n  return `Hi, ${name}!`;\n}\nconst triple = (n) => n * 3;\nconsole.log(greet("Max"), triple(5));',
        "Hi, Max! 15",
        (("a function", r"function\s+greet\s*\("), ("an arrow function", r"=>")),
        ("return a template string.", "const triple = (n) => n * 3;", 'console.log(greet("Max"), triple(5));'),
    ),
    "js-objects": _c(
        'Make `const book = { title: "Dune", pages: 412 }`, add `year: 1965`, then log the title and how many keys it has.',
        'const book = { title: "Dune", pages: 412 };\nbook.year = 1965;\nconsole.log(book.title, Object.keys(book).length);',
        "Dune 3",
        (("an object", r"const\s+book\s*=\s*\{"), ("adds year", r"book\.year\s*="), ("counts keys", r"Object\.keys\(")),
        ("book.year = 1965;", "Object.keys(book) lists the names.", ".length counts them"),
    ),
    "js-array-methods": _c(
        "From `const prices = [5, 12, 8, 20]`, make `cheap` (under 10) with filter and `total` with reduce. Log "
        "`JSON.stringify(cheap)` and total.",
        "const prices = [5, 12, 8, 20];\nconst cheap = prices.filter((p) => p < 10);\n"
        "const total = prices.reduce((a, b) => a + b, 0);\nconsole.log(JSON.stringify(cheap), total);",
        "[5,8] 45",
        (("filter", r"\.filter\("), ("reduce", r"\.reduce\(")),
        ("filter((p) => p < 10)", "reduce((a, b) => a + b, 0)", "console.log(JSON.stringify(cheap), total);"),
    ),
    "js-destructuring": _c(
        'Destructure `["gold", "silver", "bronze"]` into `first` and `second`, spread `{ a: 1 }` into a new object with '
        "`b: 2`, and log first, second and the JSON of the new object.",
        'const [first, second] = ["gold", "silver", "bronze"];\nconst both = { ...{ a: 1 }, b: 2 };\n'
        "console.log(first, second, JSON.stringify(both));",
        'gold silver {"a":1,"b":2}',
        (("array destructuring", r"const\s*\[\s*first\s*,\s*second"), ("spread", r"\.\.\.")),
        ("const [first, second] = [...]", "{ ...{ a: 1 }, b: 2 }", "JSON.stringify turns it into text"),
    ),
    "js-classes": _c(
        "Write a class `Light` with a private `#on = false` and `toggle()` that flips it and returns it. Make one, toggle "
        "it twice, and log the second result.",
        "class Light {\n  #on = false;\n  toggle() {\n    this.#on = !this.#on;\n    return this.#on;\n  }\n}\n"
        "const lamp = new Light();\nlamp.toggle();\nconsole.log(lamp.toggle());",
        "false",
        (("a class", r"class\s+Light"), ("a private field", r"#on"), ("new", r"new\s+Light\(")),
        ("! flips true and false.", "this.#on = !this.#on;", "Call toggle once, then log the second call."),
    ),
    "js-closures": _c(
        "Write `makeAdder(n)` returning a function that adds n to its input. Make `add5` and log `add5(1)` and `add5(10)`.",
        "function makeAdder(n) {\n  return (x) => x + n;\n}\nconst add5 = makeAdder(5);\nconsole.log(add5(1), add5(10));",
        "6 15",
        (("makeAdder", r"function\s+makeAdder"), ("returns a function", r"return\s*\(?\s*\w*\s*\)?\s*=>")),
        ("Return an arrow function.", "It uses n from outside.", "return (x) => x + n;"),
    ),
    "js-async": _c(
        "Using a `wait(ms)` promise like the example, write `async function main` that waits, logs `first`, waits again "
        "and logs `second`. Call main.",
        "const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));\n\nasync function main() {\n  await wait(5);\n"
        '  console.log("first");\n  await wait(5);\n  console.log("second");\n}\n\nmain();',
        "first\nsecond",
        (("an async function", r"async\s+function\s+main"), ("awaits", r"\bawait\b")),
        ("Write the wait helper like the example.", "await wait(5); before each log.", "main(); at the end"),
    ),
    "js-errors": _c(
        "Read `.length` of `null` inside try, and log the error's name in catch.",
        "try {\n  null.length;\n} catch (err) {\n  console.log(err.name);\n}",
        "TypeError",
        (("a try", r"\btry\s*\{"), ("a catch", r"catch\s*\(\s*\w+\s*\)")),
        ("null has no properties, so it throws.", "catch (err) { ... }", "console.log(err.name);"),
    ),
    "js-generators": _c(
        'Write a generator `countdown(n)` yielding n down to 1. Log `[...countdown(3)].join(",")`.',
        'function* countdown(n) {\n  while (n > 0) yield n--;\n}\nconsole.log([...countdown(3)].join(","));',
        "3,2,1",
        (("a generator", r"function\s*\*\s*countdown"), ("yields", r"\byield\b")),
        ("function* countdown(n) { }", "while (n > 0) yield n--;", 'console.log([...countdown(3)].join(","));'),
    ),
    # ------------------------------------------------------------------ Rust
    "rs-hello": _c(
        "Print `I am learning Rust`, then 6 times 7 worked out by Rust.",
        'fn main() {\n    println!("I am learning Rust");\n    println!("{}", 6 * 7);\n}',
        "I am learning Rust\n42",
        (("a main", r"fn\s+main\s*\(\s*\)"), ("println!", r"println!\s*\("), ("multiplies", r"6\s*\*\s*7")),
        ("Everything goes inside fn main() { }", "println! needs the !", 'println!("{}", 6 * 7);'),
    ),
    "rs-variables": _c(
        "Make `lives` start at 3 (it must be able to change), take 1 away, and print `lives: 2`.",
        'fn main() {\n    let mut lives = 3;\n    lives -= 1;\n    println!("lives: {lives}");\n}',
        "lives: 2",
        (("let mut", r"let\s+mut\s+lives"), ("subtracts", r"lives\s*-=\s*1|lives\s*=\s*lives\s*-\s*1")),
        ("It changes, so it needs mut.", "lives -= 1;", 'println!("lives: {lives}");'),
    ),
    "rs-functions": _c(
        "Write `fn double(n: i32) -> i32` and print `double(21)`.",
        'fn double(n: i32) -> i32 {\n    n * 2\n}\n\nfn main() {\n    println!("{}", double(21));\n}',
        "42",
        (("a typed function", r"fn\s+double\s*\(\s*n\s*:\s*i32\s*\)\s*->\s*i32"), ("a main", r"fn\s+main")),
        ("The body is just n * 2.", "No semicolon on that last line.", 'println!("{}", double(21));'),
    ),
    "rs-control": _c(
        "Loop over 1 to 4 (including 4) and print only the even numbers.",
        'fn main() {\n    for n in 1..=4 {\n        if n % 2 == 0 {\n            println!("{n}");\n        }\n    }\n}',
        "2\n4",
        (("a for loop to 4", r"for\s+\w+\s+in\s+1\.\.=4"), ("tests for even", r"%\s*2\s*==\s*0")),
        ("1..=4 includes 4.", "if n % 2 == 0 { }", 'println!("{n}");'),
    ),
    "rs-vec": _c(
        "Make a vector of 1 and 2, push 3, then print its length and the vector: `3 [1, 2, 3]`.",
        'fn main() {\n    let mut v = vec![1, 2];\n    v.push(3);\n    println!("{} {:?}", v.len(), v);\n}',
        "3 [1, 2, 3]",
        (("vec!", r"vec!\s*\["), ("pushes 3", r"\.push\(\s*3\s*\)"), ("a debug print", r"\{:\?\}")),
        ("It grows, so let mut.", "v.push(3);", "{:?} prints the whole vector."),
    ),
    "rs-borrowing": _c(
        "Write `fn count(s: &str) -> usize` returning its length. Make a String `ferris`, then print it and its count "
        "(borrow it, so you can still use it).",
        'fn count(s: &str) -> usize {\n    s.len()\n}\n\nfn main() {\n    let w = String::from("ferris");\n'
        '    println!("{} {}", w, count(&w));\n}',
        "ferris 6",
        (("takes &str", r"fn\s+count\s*\(\s*s\s*:\s*&str"), ("borrows with &", r"count\(\s*&\w+")),
        ("s.len() gives the length.", "Pass &w, not w.", 'println!("{} {}", w, count(&w));'),
    ),
    "rs-structs": _c(
        "Make `struct Pet { name: String, age: u32 }` with a method `next_age(&self) -> u32` returning age + 1. Print "
        "`Rex turns 4` for a pet Rex aged 3.",
        "struct Pet {\n    name: String,\n    age: u32,\n}\n\nimpl Pet {\n    fn next_age(&self) -> u32 {\n        self.age + 1\n"
        '    }\n}\n\nfn main() {\n    let p = Pet { name: String::from("Rex"), age: 3 };\n'
        '    println!("{} turns {}", p.name, p.next_age());\n}',
        "Rex turns 4",
        (("a struct", r"struct\s+Pet"), ("an impl", r"impl\s+Pet"), ("&self", r"&self")),
        ("Fields are name: type,", "impl Pet { fn next_age(&self) -> u32 { ... } }", "self.age + 1"),
    ),
    "rs-enums": _c(
        "Make `enum Light { Red, Green }` and `fn action(l: &Light) -> &'static str` returning `stop` or `go` with match. "
        "Print the action for Red then Green on one line.",
        "enum Light {\n    Red,\n    Green,\n}\n\nfn action(l: &Light) -> &'static str {\n    match l {\n"
        '        Light::Red => "stop",\n        Light::Green => "go",\n    }\n}\n\nfn main() {\n'
        '    println!("{} {}", action(&Light::Red), action(&Light::Green));\n}',
        "stop go",
        (("an enum", r"enum\s+Light"), ("a match", r"\bmatch\b")),
        (
            "Each match arm is Variant => value,",
            'Light::Red => "stop",',
            'println!("{} {}", action(&Light::Red), action(&Light::Green));',
        ),
    ),
    "rs-option": _c(
        'Write `fn find(v: &[&str], target: &str) -> Option<usize>` using `.iter().position(...)`. Print `at 1` when "b" '
        'is found in `["a", "b"]`, and `missing` when "z" is not.',
        "fn find(v: &[&str], target: &str) -> Option<usize> {\n    v.iter().position(|x| *x == target)\n}\n\nfn main() {\n"
        '    for t in ["b", "z"] {\n        match find(&["a", "b"], t) {\n            Some(i) => println!("at {i}"),\n'
        '            None => println!("missing"),\n        }\n    }\n}',
        "at 1\nmissing",
        (("returns Option", r"->\s*Option<"), ("handles Some", r"Some\("), ("handles None", r"\bNone\b")),
        (
            "position already returns an Option.",
            "match on it: Some(i) => ..., None => ...",
            'Loop over ["b", "z"] to try both.',
        ),
    ),
    "rs-result": _c(
        "Write `fn half(n: i32) -> Result<i32, String>` returning Ok(n / 2) for even n and an Err like `3 is odd` "
        "otherwise. Print `half(10)` and `half(3)` with `{:?}`.",
        "fn half(n: i32) -> Result<i32, String> {\n    if n % 2 == 0 {\n        Ok(n / 2)\n    } else {\n"
        '        Err(format!("{n} is odd"))\n    }\n}\n\nfn main() {\n    println!("{:?}", half(10));\n    println!("{:?}", half(3));\n}',
        'Ok(5)\nErr("3 is odd")',
        (("returns Result", r"->\s*Result<"), ("an Ok", r"\bOk\("), ("an Err", r"\bErr\(")),
        (
            "if n % 2 == 0 { Ok(...) } else { Err(...) }",
            'format!("{n} is odd") builds the message.',
            '{:?} prints Ok(5) and Err("...")',
        ),
    ),
    "rs-traits": _c(
        "Make a trait `Area` with `fn area(&self) -> f64`, a struct `Square(f64)`, implement Area for it, and print the "
        "area of `Square(1.5)`.",
        "trait Area {\n    fn area(&self) -> f64;\n}\n\nstruct Square(f64);\n\nimpl Area for Square {\n    fn area(&self) -> f64 {\n"
        '        self.0 * self.0\n    }\n}\n\nfn main() {\n    println!("{}", Square(1.5).area());\n}',
        "2.25",
        (("a trait", r"trait\s+Area"), ("implements it", r"impl\s+Area\s+for\s+Square")),
        ("struct Square(f64); has one unnamed field.", "Read it with self.0.", "impl Area for Square { ... }"),
    ),
    "rs-iterators": _c(
        'From `vec!["apple", "kiwi", "banana"]`, collect the words longer than 4 letters into a Vec and print it with '
        "`{:?}`.",
        'fn main() {\n    let words = vec!["apple", "kiwi", "banana"];\n'
        '    let long: Vec<_> = words.iter().filter(|w| w.len() > 4).collect();\n    println!("{:?}", long);\n}',
        '["apple", "banana"]',
        (("filter", r"\.filter\("), ("collect", r"\.collect\(")),
        ("words.iter().filter(...)", "|w| w.len() > 4", "let long: Vec<_> = ... .collect();"),
    ),
    "rs-generics": _c(
        "Write `fn first<T: Copy>(items: &[T]) -> T` returning the first item. Print `first(&[7, 8])` and "
        "`first(&['x', 'y'])`.",
        "fn first<T: Copy>(items: &[T]) -> T {\n    items[0]\n}\n\nfn main() {\n"
        "    println!(\"{} {}\", first(&[7, 8]), first(&['x', 'y']));\n}",
        "7 x",
        (("a generic T", r"fn\s+first\s*<\s*T"), ("a Copy bound", r"T\s*:\s*Copy")),
        (
            "<T: Copy> after the name.",
            "items[0] is the first item.",
            "println!(\"{} {}\", first(&[7, 8]), first(&['x', 'y']));",
        ),
    ),
    "rs-lifetimes": _c(
        "Write `fn first_word<'a>(s: &'a str) -> &'a str` returning the text before the first space. Print "
        '`first_word("hello world")`.',
        "fn first_word<'a>(s: &'a str) -> &'a str {\n    s.split(' ').next().unwrap()\n}\n\nfn main() {\n"
        '    println!("{}", first_word("hello world"));\n}',
        "hello",
        (("a lifetime", r"<\s*'a\s*>"), ("returns &'a str", r"->\s*&'a\s+str")),
        ("s.split(' ') cuts it at spaces.", ".next() takes the first piece.", ".unwrap() takes it out of the Option."),
    ),
    "rs-hashmap": _c(
        "Make a HashMap with `ada` → 36 and `ben` → 25, add 1 to ben's age, and print ben's age.",
        'use std::collections::HashMap;\n\nfn main() {\n    let mut ages = HashMap::new();\n    ages.insert("ada", 36);\n'
        '    ages.insert("ben", 25);\n    *ages.get_mut("ben").unwrap() += 1;\n    println!("{}", ages["ben"]);\n}',
        "26",
        (("imports HashMap", r"use\s+std::collections::HashMap"), ("inserts", r"\.insert\(")),
        (
            "use std::collections::HashMap; at the top.",
            "get_mut gives a changeable reference.",
            '*ages.get_mut("ben").unwrap() += 1;',
        ),
    ),
    "rs-threads": _c(
        "Spawn a thread that returns the sum of 1 to 4, join it, and print the result.",
        "use std::thread;\n\nfn main() {\n    let handle = thread::spawn(|| (1..=4).sum::<i32>());\n"
        '    let total = handle.join().unwrap();\n    println!("{total}");\n}',
        "10",
        (("spawns", r"thread::spawn\("), ("joins", r"\.join\(\)")),
        (
            "thread::spawn(|| ...) returns a handle.",
            "(1..=4).sum::<i32>() adds them.",
            "handle.join().unwrap() waits for it.",
        ),
    ),
}
