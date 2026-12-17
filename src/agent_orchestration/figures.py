"""Finding numbers in prose and checking them against source numbers.

Shared by provenance (C11: is every figure in a report backed by a tool result?) and, in a
later phase, the eval rubric (is the expected value in the answer?). Keeping one parser means
"matches" means the same thing in both places.

The rule, in one line: a figure matches a source number when rounding the source to the
precision the figure was WRITTEN at gives the same value. "4.8bn" matches 4,767,698,000 (one
decimal, in billions) and does not match 4,912,000,000. Honest rounding passes; an invented
figure does not. All arithmetic is Decimal, rounded half up, never float.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext

_SCALES = {
    "k": Decimal(10) ** 3,
    "thousand": Decimal(10) ** 3,
    "m": Decimal(10) ** 6,
    "mn": Decimal(10) ** 6,
    "million": Decimal(10) ** 6,
    "bn": Decimal(10) ** 9,
    "billion": Decimal(10) ** 9,
    "tn": Decimal(10) ** 12,
    "trillion": Decimal(10) ** 12,
}

_NUMBER = re.compile(
    r"""
    (?<![\w.])                       # not inside a word or after a dot (FY2024, v1.2)
    (?P<cur>[$£€])?
    (?P<neg>-)?
    (?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)
    (?:\s?(?P<scale>trillion|billion|million|thousand|tn|bn|mn|m|k))?
    \b
    (?P<pct>%)?
    (?!-[A-Za-z])                    # 10-K, 20-F, 5-year are labels, not figures
    """,
    re.VERBOSE | re.IGNORECASE,
)
# Things that look like numbers but are not figures: dates, accession numbers, fiscal-year tags.
_NOISE = re.compile(r"\d{4}-\d{2}-\d{2}|\d{10}-\d{2}-\d{6}|\bFY\s?\d{2,4}\b", re.IGNORECASE)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+|\n+")


@dataclass(frozen=True)
class Figure:
    """One number as written in the text."""

    raw: str  # exactly as written, for messages: "$4.8bn"
    number: Decimal  # the digits as written, sign kept: Decimal("4.8")
    decimals: int  # how many decimals were written: 1
    scale: Decimal  # 1 for plain, 1_000_000_000 for "bn"
    percent: bool
    start: int  # position in the text, to find the sentence
    plain: bool  # no currency symbol, scale word or percent sign

    @property
    def value(self) -> Decimal:
        return self.number * self.scale

    def supported_by(self, sources: Sequence[Decimal]) -> bool:
        """True if some source number matches this figure at the precision it was written."""
        quantum = Decimal(1).scaleb(-self.decimals)
        target = abs(self.number)
        for s in sources:
            # A percent may be written as 30% where the tool gave 30 or the ratio 0.30.
            for candidate in (s, s * 100) if self.percent else (s,):
                # abs on both sides: "a loss of 1.2bn" matches a source of -1.2bn.
                with localcontext() as context:
                    # Reports can use more decimal places than Decimal's default precision.
                    integer_digits = max(1, candidate.adjusted() - self.scale.adjusted() + 1)
                    context.prec = max(
                        context.prec,
                        len(candidate.as_tuple().digits),
                        integer_digits + self.decimals + 1,
                    )
                    scaled = (abs(candidate) / self.scale).quantize(quantum, rounding=ROUND_HALF_UP)
                if scaled == target:
                    return True
        return False


def _scan(text: str) -> list[Figure]:
    """Every number in `text` outside dates, accession numbers and FY tags, with no skipping."""
    noise = [m.span() for m in _NOISE.finditer(text)]
    found: list[Figure] = []
    for m in _NUMBER.finditer(text):
        if any(a <= m.start() < b for a, b in noise):
            continue
        digits = m.group("num").replace(",", "")
        number = Decimal(digits)
        if m.group("neg"):
            number = -number
        scale_word = m.group("scale")
        found.append(
            Figure(
                raw=m.group(0).strip(),
                number=number,
                decimals=len(digits.split(".")[1]) if "." in digits else 0,
                scale=_SCALES[scale_word.lower()] if scale_word else Decimal(1),
                percent=bool(m.group("pct")),
                start=m.start(),
                plain=not (m.group("cur") or scale_word or m.group("pct")),
            )
        )
    return found


def extract_figures(text: str) -> list[Figure]:
    """The figures in prose that need a source, in text order.

    Skipped: bare years (1900-2100), bare integers below 10 ("two", "3 companies": counts, not
    data), and anything inside a date or accession number. A bare "3.5" or "$5" or "5%" is
    kept: a decimal, a currency amount and a percentage are claims.
    """
    out = []
    for f in _scan(text):
        if f.plain and f.decimals == 0 and (1900 <= abs(f.number) <= 2100 or abs(f.number) < 10):
            continue
        out.append(f)
    return out


def source_values(text: str) -> list[Decimal]:
    """Every number in a tool's output, scaled to its real value (nothing is skipped)."""
    return [f.value for f in _scan(text)]


def sentence_of(text: str, position: int, limit: int = 200) -> str:
    """The sentence containing `position`, trimmed to `limit` characters."""
    start = 0
    end = len(text)
    for m in _SENTENCE_BREAK.finditer(text):
        if m.end() <= position:
            start = m.end()
        elif m.start() >= position:
            end = m.start()
            break
    return text[start:end].strip()[:limit]


def contains_value(text: str, expected: Decimal) -> bool:
    """True if some number in `text` matches `expected` at the precision it was written.

    Used by the eval rubric (C12). It scans every number, including years and small integers
    that `extract_figures` skips: that skip rule exists to decide what NEEDS a source, but
    here the ground truth names the value we are looking for, so nothing is skipped.
    """
    return any(f.supported_by([expected]) for f in _scan(text))
