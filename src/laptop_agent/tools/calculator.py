"""Exact arithmetic, because a language model is the wrong tool for it.

Reported: `solve - 67458363*37834872` produced a decision framework and never reached a
number. The right answer is 2552278529434536, and no amount of prompting makes token
prediction reliable at 8-digit multiplication. This evaluates the expression instead.

Parsing is a hand-written recursive-descent parser over a tokenizer, not `eval`: `eval`
on user text is arbitrary code execution, and `ast.literal_eval` cannot do operators.
Integers stay exact (Python ints are arbitrary precision) and division falls back to
Fraction so `1/3*3` is 1 rather than 0.9999999999999998.
"""

from __future__ import annotations

import math
import re
from fractions import Fraction

from laptop_agent.tools.base import ToolResult

# Word forms people actually dictate. Voice input arrives as words, not symbols.
# "to the power of" is an operator, not "**2": it was rewritten to "**2", so "2 to the
# power of 10" became "2 **2 10" and failed with "Unexpected '10' at the end".
_WORDS = (
    (r"\bdivided by\b|\bover\b", "/"),
    (r"\bmultiplied by\b|\btimes\b", "*"),
    (r"\bplus\b|\badded to\b", "+"),
    (r"\bminus\b|\bsubtract\b", "-"),
    (r"\bto the (\d+)(?:st|nd|rd|th)(?: power)?\b", r"**\1"),
    (r"\b(?:to the power of|raised to(?: the power of)?)\b", "**"),
    (r"\bsquared\b", "**2"),
    (r"\bcubed\b", "**3"),
    (r"\bmod(?:ulo)?\b", "%"),
)

# Everyday money and percentage phrasings, rewritten into plain arithmetic before parsing.
# A bare "%" stays modulo ("10 % 3" is 1); only these shapes mean a percentage.
_NUMBER = r"(\d+(?:\.\d+)?)"
_MONEY = r"(?:\s+(?:dollars?|bucks|euros?|pounds?|rupees?))?"


def _mean(listed: str) -> str:
    numbers = re.findall(r"\d+(?:\.\d+)?", listed)
    return f"(({'+'.join(numbers)})/{len(numbers)})"


# Followed by a number, % is modulo: "10 - 3 % 2" was read as "10 minus 3 percent" and failed.
_PERCENT = r"\s*(?:%|percent|per\s+cent)(?!\s*[\d(.])"
_PHRASES = (
    # "increase 80 by 15%", "80 plus 15 percent", "decrease 80 by 15%", "80 minus 15%": a change
    # by a share of the number, which reached the chat model.
    (rf"\b(?:increase|raise)\s+{_NUMBER}\s+by\s+{_NUMBER}{_PERCENT}", r"(\1*(1+\2/100))"),
    (rf"\b(?:decrease|reduce|lower|cut)\s+{_NUMBER}\s+by\s+{_NUMBER}{_PERCENT}", r"(\1*(1-\2/100))"),
    (rf"{_NUMBER}\s*(?:plus|\+)\s*{_NUMBER}{_PERCENT}", r"(\1*(1+\2/100))"),
    (rf"{_NUMBER}\s*(?:minus|-)\s*{_NUMBER}{_PERCENT}", r"(\1*(1-\2/100))"),
    # "what percent of 200 is 50", "50 is what percent of 200"
    (rf"\bwhat\s+(?:percent|percentage|%)\s+of\s+{_NUMBER}\s+is\s+{_NUMBER}", r"(\2/\1*100)"),
    (rf"{_NUMBER}\s+is\s+what\s+(?:percent|percentage|%)\s+of\s+{_NUMBER}", r"(\1/\2*100)"),
    # "the remainder of 17 divided by 5", "remainder when 17 is divided by 5"
    (rf"\b(?:the\s+)?remainder\s+(?:of|when)\s+{_NUMBER}\s+(?:is\s+)?divided\s+by\s+{_NUMBER}", r"(\1%\2)"),
    # "sum of 1 to 100", "the sum of the numbers from 1 to 100", "add up 1 to 100"
    (
        rf"\b(?:(?:the\s+)?sum\s+of|add\s+up)\s+(?:(?:all\s+)?the\s+(?:whole\s+)?numbers\s+)?(?:from\s+)?{_NUMBER}\s+"
        rf"(?:to|through|thru)\s+{_NUMBER}",
        lambda m: _range_sum(m.group(1), m.group(2)),
    ),
    # "1/3 as a decimal"
    (rf"{_NUMBER}\s*/\s*{_NUMBER}\s+(?:as|in|to)\s+(?:a\s+)?decimals?", r"(\1/\2)"),
    # "cube root of 27"
    (rf"\b(?:the\s+)?cube\s+root\s+of\s+{_NUMBER}", r"cbrt(\1)"),
    # "15% of 80", "15 percent of 80", "a 20% tip on 45", "20% tip for 45", "7% sales tax on 49.99"
    (
        rf"{_NUMBER}\s*(?:%|percent|per\s+cent)\s*(?:tip\s+|(?:sales\s+)?tax\s+)?(?:of|on|for)\s+{_NUMBER}",
        r"(\1/100*\2)",
    ),
    # "the tip on 64 dollars at 20 percent", "tax on a 50 bill at 8%": the amount said first.
    (
        rf"\b(?:the\s+)?(?:tip|(?:sales\s+)?tax)\s+(?:on|for)\s+(?:an?\s+)?{_NUMBER}{_MONEY}(?:\s+bill)?\s+"
        rf"(?:at|with)\s+(?:an?\s+)?{_NUMBER}{_PERCENT}",
        r"(\2/100*\1)",
    ),
    # "25% off 80" -> the discounted price
    (rf"{_NUMBER}\s*(?:%|percent|per\s+cent)\s*off\s+{_NUMBER}", r"(\2*(1-\1/100))"),
    # "square root of 144", "the square root of 2", "sqrt 2", "sqrt of 2"
    (rf"\b(?:the\s+)?square\s+root\s+of\s+{_NUMBER}", r"sqrt(\1)"),
    (rf"\bsqrt\s+(?:of\s+)?{_NUMBER}", r"sqrt(\1)"),
    # "split 120 between 4 people", "divide 90 among 3", "120 split 4 ways"
    (
        rf"\b(?:split|divide|share)\s+{_NUMBER}{_MONEY}\s+(?:between|among|amongst|by|into|with)\s+{_NUMBER}"
        r"(?:\s+(?:people|persons|friends|ways|of us))?",
        r"(\1/\2)",
    ),
    (rf"{_NUMBER}\s+split\s+{_NUMBER}\s+ways", r"(\1/\2)"),
    # "split 90 dollars three ways" - a currency word, and ways with no "between".
    (rf"\b(?:split|divide|share)\s+{_NUMBER}{_MONEY}\s+{_NUMBER}\s+ways", r"(\1/\2)"),
    # "1/4 of 200", "half of 30", "a third of 90", "3 quarters of 100" (number words are
    # digits by now, so "two thirds" arrives as "2 thirds")
    (rf"{_NUMBER}\s*/\s*{_NUMBER}\s+of\s+{_NUMBER}", r"(\1/\2*\3)"),
    (rf"\b(?:a\s+|1\s+)?half\s+(?:of\s+)?{_NUMBER}", r"(\1/2)"),
    (rf"\b(?:a\s+|1\s+)?third\s+of\s+{_NUMBER}", r"(\1/3)"),
    (rf"\b(?:a\s+|1\s+)?(?:quarter|fourth)\s+of\s+{_NUMBER}", r"(\1/4)"),
    (rf"{_NUMBER}\s+thirds\s+of\s+{_NUMBER}", r"(\1/3*\2)"),
    (rf"{_NUMBER}\s+(?:quarters|fourths)\s+of\s+{_NUMBER}", r"(\1/4*\2)"),
    # "double 25", "twice 40", "triple 12"
    (rf"\b(?:double|twice)\s+{_NUMBER}", r"(2*\1)"),
    (rf"\b(?:triple|thrice)\s+{_NUMBER}", r"(3*\1)"),
    # "the average of 4, 8 and 15", "mean of 3 and 5" - kept exact, so 10/3 stays 10/3.
    (
        rf"\b(?:the\s+)?(?:average|mean)\s+of\s+({_NUMBER[1:-1]}(?:\s*,\s*(?:and\s+)?{_NUMBER[1:-1]}|\s+and\s+{_NUMBER[1:-1]})+)",
        lambda m: _mean(m.group(1)),
    ),
    # "round 3.14159 to 2 decimals", "round 7.5 to the nearest whole number"
    (
        rf"\bround\s+(?:off\s+)?{_NUMBER}\s+to\s+(\d+)\s+(?:decimal\s+places?|decimals?|places?|dp|digits?)",
        r"round(\1, \2)",
    ),
    (
        rf"\bround\s+(?:off\s+)?{_NUMBER}(?:\s+to\s+the\s+nearest\s+(?:whole\s+number|integer|one))?(?=\s*$)",
        r"round(\1)",
    ),
    # "5 factorial", "the factorial of 10"
    (
        rf"\b(?:the\s+)?factorial\s+of\s+{_NUMBER}|{_NUMBER}\s+factorial\b",
        lambda m: f"factorial({m.group(1) or m.group(2)})",
    ),
)


_RANGE_DIGITS = 15


def _range_sum(start: str, end: str) -> str:
    """1 + 2 + ... + 100 as one exact expression, either way round; decimals are left as said."""
    # Bounded before int(): a 5,000-digit end raised ValueError ahead of every guard (Codex's review).
    if "." in start or "." in end or len(start) > _RANGE_DIGITS or len(end) > _RANGE_DIGITS:
        return f"sum of {start} to {end}"
    low, high = sorted((int(start), int(end)))
    return f"(({high}-{low}+1)*({low}+{high})/2)"


def _cbrt(value):
    """The real cube root, negative for a negative number (** would give a complex one)."""
    number = float(value)
    return math.copysign(abs(number) ** (1 / 3), number)


def _round(value, places=0):
    """Half up, on the decimal digits as written: Python's round is the banker's - 6.5 is 6 -
    and works on the binary float, so round(2.675, 2) is 2.67. People expect 7 and 2.68."""
    from decimal import ROUND_HALF_UP, Decimal

    if not float(places).is_integer():
        raise ValueError("the number of places must be whole")
    exact = Decimal(str(value)).quantize(Decimal(1).scaleb(-int(places)), rounding=ROUND_HALF_UP)
    return int(exact) if int(places) <= 0 else float(exact)


def _factorial(n):
    if not float(n).is_integer() or n < 0:
        raise ValueError("factorial needs a whole number that is not negative")
    if n > 3000:  # 3000! has 9,131 digits; past that it only costs time
        raise ValueError("that factorial is too large to compute safely")
    return math.factorial(int(n))


# Dictated numbers: "five plus five", "twelve times twelve", "one hundred and twenty".
_UNITS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_SCALES = {"hundred": 100, "thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
_ANY_NUMBER_WORD = "|".join(sorted(list(_UNITS) + list(_SCALES), key=len, reverse=True))
# "and" joins only after a scale word ("one hundred and five"); "two and three" is two
# numbers, not five.
_NUMBER_WORD = re.compile(
    rf"\b(?:{_ANY_NUMBER_WORD})"
    rf"(?:(?:(?:(?<=hundred)|(?<=thousand)|(?<=million)|(?<=billion))\s+and\s+|[\s-]+)"
    rf"(?:{_ANY_NUMBER_WORD}))*\b",
    re.IGNORECASE,
)


def _words_to_number(words: str) -> str:
    total, current = 0, 0
    for word in re.split(r"[\s-]+", words.lower()):
        if word == "and":
            continue
        if word in _UNITS:
            current += _UNITS[word]
        elif word == "hundred":
            current = (current or 1) * 100
        else:
            total += (current or 1) * _SCALES[word]
            current = 0
    return str(total + current)


_TOKEN = re.compile(
    r"\s*(?:(?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
    r"|(?P<name>[A-Za-z_][A-Za-z_0-9]*)"
    r"|(?P<op>\*\*|//|[-+*/%()^,]))"
)

_FUNCTIONS = {
    "sqrt": math.sqrt,
    "abs": abs,
    "round": _round,
    "floor": math.floor,
    "ceil": math.ceil,
    "log": math.log,
    "log10": math.log10,
    "log2": math.log2,
    "exp": math.exp,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "min": min,
    "max": max,
    "factorial": _factorial,
    "cbrt": _cbrt,
}
_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}
# About 300,000 digits: computes in milliseconds, prints in scientific form.
_MAX_RESULT_BITS = 1_000_000
_MAX_EXPRESSION_CHARS = 500

# An expression is arithmetic only if it has an operator and no stray words. "how much is
# 2+2" is arithmetic; "should I use 2 or 3 replicas" is not, and must not be hijacked.
_LOOKS_ARITHMETIC = re.compile(r"^[\d\s.,()+\-*/%^eE]+$")


class CalculatorError(ValueError):
    """The text is not an expression this can evaluate."""


def _tokenize(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    position = 0
    while position < len(text):
        if text[position].isspace():
            position += 1
            continue
        match = _TOKEN.match(text, position)
        if not match:
            raise CalculatorError(f"I cannot read {text[position]!r} as part of a sum.")
        position = match.end()
        for kind in ("number", "name", "op"):
            value = match.group(kind)
            if value is not None:
                tokens.append((kind, value))
                break
    return tokens


class _Parser:
    """expression := term (('+'|'-') term)*
    term       := unary (('*'|'/'|'//'|'%') unary)*
    unary      := ('+'|'-') unary | power
    power      := atom ('**' unary)?       -- right associative

    atom       := number | name | name '(' args ')' | '(' expression ')'

    Unary minus binds *looser* than exponentiation, so -2**2 is -(2**2) = -4, not
    (-2)**2 = 4. Putting unary above power rather than inside it is what makes that
    come out right, and it also lets the exponent itself be signed: 2**-3.
    """

    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.index = 0

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def take(self) -> tuple[str, str]:
        token = self.peek()
        if token is None:
            raise CalculatorError("The expression ends before it is finished.")
        self.index += 1
        return token

    def expect(self, value: str) -> None:
        token = self.take()
        if token[1] != value:
            raise CalculatorError(f"Expected {value!r} but found {token[1]!r}.")

    def parse(self):
        value = self.expression()
        if self.peek() is not None:
            raise CalculatorError(f"Unexpected {self.peek()[1]!r} at the end.")
        return value

    def expression(self):
        value = self.term()
        while (token := self.peek()) and token[1] in ("+", "-"):
            self.take()
            right = self.term()
            value = value + right if token[1] == "+" else value - right
        return value

    def term(self):
        value = self.unary()
        while (token := self.peek()) and token[1] in ("*", "/", "//", "%"):
            self.take()
            right = self.unary()
            if token[1] == "*":
                value = value * right
            elif token[1] == "/":
                if right == 0:
                    raise CalculatorError("That divides by zero.")
                # Fraction keeps division exact; float only when something already is.
                if isinstance(value, float) or isinstance(right, float):
                    value = value / right
                else:
                    value = Fraction(value) / Fraction(right)
            elif token[1] == "//":
                if right == 0:
                    raise CalculatorError("That divides by zero.")
                value = value // right
            else:
                if right == 0:
                    raise CalculatorError("That divides by zero.")
                value = value % right
        return value

    def unary(self):
        token = self.peek()
        if token and token[1] in ("+", "-"):
            self.take()
            value = self.unary()
            return value if token[1] == "+" else -value
        return self.power()

    def power(self):
        base = self.atom()
        token = self.peek()
        if token and token[1] in ("**", "^"):
            self.take()
            exponent = self.unary()
            if isinstance(exponent, (int, Fraction)) and abs(exponent) > 4096:
                raise CalculatorError("That exponent is too large to compute safely.")
            # The exponent cap alone does not bound the work: (123456789**4096)**4096 has a
            # small exponent at each step and ran for over 100 seconds, holding a worker
            # thread and a CPU. Estimate the size of the answer before building it.
            if isinstance(exponent, int) and isinstance(base, (int, Fraction)):
                size = (
                    base.numerator.bit_length() + base.denominator.bit_length()
                    if isinstance(base, Fraction)
                    else base.bit_length()
                )
                if abs(exponent) * size > _MAX_RESULT_BITS:
                    raise CalculatorError("That result is too large to compute safely.")
            result = base**exponent
            if isinstance(result, complex):  # (-4)**0.5 printed (1.2e-16+2j)
                raise CalculatorError("That has no real-number answer.")
            return result
        return base

    def atom(self):
        kind, value = self.take()
        if kind == "number":
            if "." in value or "e" in value.lower():
                return float(value)
            return int(value)
        if kind == "name":
            lowered = value.lower()
            if lowered in _CONSTANTS:
                return _CONSTANTS[lowered]
            if lowered in _FUNCTIONS:
                self.expect("(")
                args = [self.expression()]
                while (token := self.peek()) and token[1] == ",":
                    self.take()
                    args.append(self.expression())
                self.expect(")")
                try:
                    return _FUNCTIONS[lowered](*(float(a) if isinstance(a, Fraction) else a for a in args))
                except (ValueError, TypeError, OverflowError) as exc:
                    raise CalculatorError(f"{lowered}() could not be computed: {exc}") from exc
            raise CalculatorError(f"I do not know what {value!r} means in a sum.")
        if value == "(":
            inner = self.expression()
            self.expect(")")
            return inner
        raise CalculatorError(f"Unexpected {value!r}.")


def normalize(text: str) -> str:
    """Turn dictated words into operators, and strip a leading question."""
    cleaned = (text or "").strip().rstrip("?=.!")
    # Several unanchored phrase patterns retry at each digit of a long numeral. An oversized
    # request is rejected by evaluate anyway, so skip that scan before it costs seconds.
    if len(cleaned) > _MAX_EXPRESSION_CHARS:
        return cleaned
    # Asked inside another sentence the verb comes last: "(tell me) what 15% of 80 is".
    cleaned = re.sub(
        r"^\s*(?:what|how\s+much)\s+(?P<sum>.+?)\s+(?:is|equals|comes\s+to|would\s+be)$",
        r"\g<sum>",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"^\s*(?:what(?:'s| is)|whats|how much is|calculate|compute|work out|evaluate|solve)\s+"
        r"(?:(?:a|an|the)\s+(?=\d|[$€£₹]))?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    # Money is arithmetic too: "$45", "120 dollars".
    cleaned = re.sub(r"[$€£₹]\s*(?=\d)", "", cleaned)
    cleaned = re.sub(r"(?<=\d)\s*(?:dollars?|bucks|euros?|rupees?)\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\ba\s+(?=(?:hundred|thousand|million|billion)\b)", "one ", cleaned, flags=re.IGNORECASE)
    cleaned = _NUMBER_WORD.sub(lambda m: _words_to_number(m.group(0)), cleaned)
    # 1,234,567 is one number; a comma inside digits is a separator, not an argument. Before
    # the phrases, which read numbers too: after them "average of 1,000 and 2,000" was 0.75
    # and "15% of 1,500" failed (Codex's review of #246). "4, 8 and 15" has spaces, so stays a list.
    # Inside min() and max() a bare comma separates arguments: "max(5,100)" became max(5100).
    # Arguments already spaced ("max(1,000, 2,000)") keep their thousands commas.
    cleaned = re.sub(
        r"\b(min|max)\(([^()]*)\)",
        lambda m: m.group(0) if ", " in m.group(2) else m.group(1) + "(" + m.group(2).replace(",", ", ") + ")",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"(?<=\d),(?=\d{3}\b)", "", cleaned)
    for pattern, replacement in _PHRASES:
        cleaned = re.sub(pattern, replacement, cleaned, flags=re.IGNORECASE)
    for pattern, replacement in _WORDS:
        cleaned = re.sub(pattern, replacement, cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.replace("×", "*").replace("÷", "/").replace("−", "-")
    cleaned = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", "*", cleaned)  # "12 x 13"
    return cleaned.strip()


def looks_like_arithmetic(text: str) -> bool:
    """Whether this is a sum rather than a question that happens to contain numbers.

    Deliberately strict: it must reduce to digits and operators, and contain an operator
    (a square root counts as one). "should I use 2 or 3 replicas" must keep going to the
    advisor.
    """
    if len(text or "") > _MAX_EXPRESSION_CHARS:
        return False
    cleaned = normalize(text)
    probe = re.sub(r"\b(?:sqrt|cbrt|round|factorial)\(", "(", cleaned)
    if not probe or not _LOOKS_ARITHMETIC.match(probe):
        return False
    operated = bool(re.search(r"[+\-*/%^]", probe)) or probe != cleaned
    return operated and bool(re.search(r"\d", probe))


def _int_text(number: int) -> str:
    """Digits with separators, or scientific form past Python's int-to-text limit.

    Formatting a 5,000-digit integer raises ValueError (the interpreter refuses to print
    more than 4,300 digits), and it used to escape from here and end the whole turn.
    """
    try:
        return f"{number:,}"
    except ValueError:
        exponent = math.floor(math.log10(abs(number)))
        mantissa = 10 ** (math.log10(abs(number)) - exponent)
        sign = "-" if number < 0 else ""
        return f"{sign}{mantissa:.6f}e+{exponent} (a {exponent + 1:,}-digit number)"


def _as_float(value) -> float | None:
    try:
        return float(value)
    except (OverflowError, ValueError):
        return None


def _present(value) -> str:
    if isinstance(value, Fraction):
        if value.denominator == 1:
            return _int_text(value.numerator)
        exact = f"{_int_text(value.numerator)}/{_int_text(value.denominator)}"
        approx = _as_float(value)
        if approx is not None and Fraction(f"{approx:.10g}") == value:
            return f"{approx:.10g}"  # 63/5 is 12.6: "12.6 (exactly 63/5)" said it twice
        return f"{approx:.10g} (exactly {exact})" if approx is not None else exact
    if isinstance(value, int):
        return _int_text(value)
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return f"{int(value):,}"
        return f"{value:.10g}"
    return str(value)


def _readable(expression: str) -> str:
    """The expression as it reads, not as it parses. A raw "**" broke the Markdown around
    the answer: "3 **2 = **9**" rendered "2 = " in bold and left a stray "9**"."""
    shown = re.sub(r"\s*\*\*\s*", "^", expression)
    return re.sub(r"\s*\*\s*", " × ", shown)


def evaluate(expression: str):
    """The value of an expression, exactly. Raises CalculatorError on anything else."""
    cleaned = normalize(expression)
    if not cleaned:
        raise CalculatorError("There is nothing to calculate.")
    if len(cleaned) > _MAX_EXPRESSION_CHARS:
        raise CalculatorError("That expression is too long.")
    return _Parser(_tokenize(cleaned)).parse()


# "is 97 a prime number": yes or no, with the factors when it is no. Not a sum, so it is
# asked as a whole sentence of its own; checked by trial division up to a trillion.
# "(tell me) if 97 is prime" too; the "if"/"whether" is required, since "97 is prime" is a statement.
_PRIME_ASK = re.compile(
    r"^\s*(?:is\s+(?P<n>\d+)|(?:if|whether)\s+(?P<n2>\d+)\s+is)\s+(?:a\s+)?prime(?:\s+number)?\s*$", re.IGNORECASE
)
_PRIME_LIMIT = 10**12


_FRACTION_DIGITS = 40
# "0.75 as a fraction" reached the chat model; a decimal as written is an exact fraction.
_FRACTION_ASK = re.compile(
    r"^\s*(?:what(?:'s|s|\s+is)\s+)?(?P<n>\d*\.\d+|\d+)\s+(?:as|in|to)\s+(?:a\s+)?fraction\s*[?.!]*$", re.IGNORECASE
)


def fraction_question(text: str) -> Fraction | None:
    """The number asked about in "0.75 as a fraction", else None - also for a numeral too long to
    be one anyone typed: Fraction() of 5,000 digits raised ValueError (Codex's review)."""
    asked = _FRACTION_ASK.match(text or "")
    if not asked or len(asked.group("n")) > _FRACTION_DIGITS:
        return None
    return Fraction(asked.group("n"))


def prime_question(text: str) -> int | None:
    """The number asked about in "is N (a) prime (number)", else None."""
    asked = _PRIME_ASK.match(normalize(text))
    if not asked:
        return None
    # Past the limit by its length alone: int() refuses a numeral over 4,300 digits, which
    # raised ValueError here before the "too large to check" reply (Codex's review of #246).
    digits = (asked.group("n") or asked.group("n2")).lstrip("0") or "0"
    return int(digits) if len(digits) <= len(str(_PRIME_LIMIT)) else _PRIME_LIMIT + 1


def _factors(number: int) -> list[int]:
    found, divisor = [], 2
    while divisor * divisor <= number:
        while number % divisor == 0:
            found.append(divisor)
            number //= divisor
        divisor += 1 if divisor == 2 else 2
    return found + ([number] if number > 1 else [])


class CalculatorTool:
    """`calculate <expression>` — read-only and local, so no approval gate."""

    def compute(self, expression: str) -> ToolResult:
        number = prime_question(expression)
        if number is not None:
            return self._prime(number)
        fraction = fraction_question(expression)
        if fraction is not None:
            said = _FRACTION_ASK.match(expression).group("n")
            return ToolResult.success(
                f"{said} = **{_int_text(fraction.numerator)}/{_int_text(fraction.denominator)}**"
                if fraction.denominator != 1
                else f"{said} = **{_int_text(fraction.numerator)}**",
                result=f"{fraction.numerator}/{fraction.denominator}",
            )
        try:
            value = evaluate(expression)
        except CalculatorError as exc:
            return ToolResult.failure(str(exc), expression=expression)
        except (ArithmeticError, RecursionError, MemoryError) as exc:
            return ToolResult.failure(f"That could not be computed: {exc}", expression=expression)
        shown = _present(value)
        return ToolResult.success(
            f"{_readable(normalize(expression))} = **{shown}**",
            expression=normalize(expression),
            result=shown,
            value=_as_float(value) if isinstance(value, (int, float, Fraction)) else None,
        )

    @staticmethod
    def _prime(number: int) -> ToolResult:
        shown = _int_text(number)
        if number < 2:
            return ToolResult.success(
                f"No — **{shown} is not prime**: a prime is a whole number above 1 divisible only by 1 and itself.",
                prime=False,
            )
        if number > _PRIME_LIMIT:
            return ToolResult.failure("That is too large to check here; I check numbers up to a trillion.")
        factors = _factors(number)
        if factors == [number]:
            return ToolResult.success(f"Yes — **{shown} is prime**.", prime=True)
        return ToolResult.success(
            f"No — **{shown} is not prime**: {' × '.join(_int_text(f) for f in factors)}.", prime=False, factors=factors
        )
