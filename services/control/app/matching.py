"""Which product does a request mean? Plain rules, no model.

Used twice, by two services that share no package (DECISIONS D1), so this file is kept
byte-identical in services/control/app and services/agent/app (a control test checks it):
- control uses it to PROPOSE categories and shops for the mandate form;
- the offline agent uses it to decide what to put in the cart.

The rules, in the order they apply to each part of a request ("X და Y" is two parts):
1. A product whose title names everything the part says wins outright
   ("ლეპტოპის ჩანთა" -> the laptop bag; "ლეპტოპი" -> the laptop, not the bag: in the
   bag's title "ლეპტოპის" only describes the bag).
2. Otherwise, if the part names a category ("წიგნები"), only that category's products are
   candidates, ranked by how much else of the part they match (title, then description).
   If nothing but the category matches, the part is ambiguous: nothing is picked, the
   candidates are offered instead.
3. Otherwise, products whose title's main word matches.
Ties go to the cheaper product.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# id -> words that name the category (Georgian, a few English). Matched by stem, see `stems`.
CATEGORIES: dict[str, tuple[str, ...]] = {
    "books": ("წიგნი", "რომანი", "ლექსები", "სახელმძღვანელო", "ენციკლოპედია", "ლიტერატურა", "book"),
    "stationery": ("საკანცელარიო", "რვეული", "კალამი", "ფანქარი", "საშლელი", "სახაზავი", "ფურცელი", "notebook"),
    "bags": ("ჩანთა", "ზურგჩანთა", "backpack"),
    "toys": ("სათამაშო", "თოჯინა", "კონსტრუქტორი", "თავსატეხი", "სამაგიდო", "toys"),
    "electronics": ("ელექტრონიკა", "ყურსასმენი", "დამტენი", "კალკულატორი", "დინამიკი", "საათი", "headphones"),
    "phones": ("ტელეფონი", "სმარტფონი", "მობილური", "phone", "iphone"),
    "computers": ("კომპიუტერი", "ლეპტოპი", "ნოუთბუქი", "მონიტორი", "კლავიატურა", "მაუსი", "laptop"),
    "accessories": ("კაბელი", "ქეისი", "მეხსიერების", "ადაპტერი", "დამცავი", "cable"),
    "appliances": ("მაცივარი", "მიკროტალღური", "ჩაიდანი", "მტვერსასრუტი", "უთო", "ტოსტერი", "კონდიციონერი",
                   "fridge"),
    "kitchen": ("სამზარეულო", "ქვაბი", "ტაფა", "თეფში", "ჭიქა", "დანა", "ჭურჭელი", "კოვზი"),
    "home": ("ბალიში", "საბანი", "პირსახოცი", "ფარდა", "ხალიჩა", "თეთრეული"),
    "furniture": ("ავეჯი", "მაგიდა", "სკამი", "კარადა", "დივანი", "საწოლი", "თარო", "სავარძელი", "ლეიბი"),
    "tools": ("ხელსაწყო", "ჩაქუჩი", "ბურღი", "სახრახნისი", "ქანჩი", "tools"),
    "groceries": ("სურსათი", "საჭმელი", "პური", "რძე", "ყველი", "კვერცხი", "ხორცი", "ბრინჯი", "მაკარონი",
                  "ხილი", "ბოსტნეული", "შაქარი", "ყავა", "ჩაი", "groceries"),
    "drinks": ("სასმელი", "წყალი", "წვენი", "ლიმონათი", "drinks"),
    "hygiene": ("ჰიგიენა", "შამპუნი", "საპონი", "კბილის", "პასტა", "დეზოდორანტი"),
    "cleaning": ("დასუფთავება", "სარეცხი", "ფხვნილი", "ღრუბელი", "სადეზინფექციო"),
    "sports": ("სპორტი", "ბურთი", "ჰანტელი", "ველოსიპედი", "იოგა", "ფიტნესი", "ჩოგანი"),
    "clothing": ("ტანსაცმელი", "მაისური", "შარვალი", "ქურთუკი", "კაბა", "პერანგი", "წინდა", "ქუდი", "ჯინსი"),
    "shoes": ("ფეხსაცმელი", "კედები", "ბოტასი", "ჩექმა", "სანდალი", "shoes"),
    "other": (),  # a real shop's product that fits none of the above
}

# Words in a request that say nothing about WHICH product. Compared as 4-letter stems.
_STOP = {
    "მინდ", "იყიდ", "მიყი", "შეიძ", "ყიდვ", "მჭირ", "ლარა", "ლარი", "ლარზ", "ჩემთ", "ჩემი", "ჩვენ",
    "სახლ", "ბავშ", "კლას", "ახალ", "კარგ", "იაფი", "ძვირ", "მეტი", "ნაკლ", "ერთი", "ორი", "რამე",
    "განვ", "ბარა", "ცალი",
    "plea", "want", "need", "chea", "with", "from", "that", "this", "some", "buy",
}

_WORD = re.compile(r"\w{3,}")
_GEORGIAN = re.compile(r"^[ა-ჰ]+$")
# "X და Y", "X, Y", "X and Y": each part asks for one thing.
_SPLIT = re.compile(r"\s+და\s+|\s+and\s+|[,;&+]|\n")


def _stem(word: str) -> str:
    return word[:4]


def _content(text: str) -> list[str]:
    """Words of three or more letters that are not numbers or filler, lower-cased, in order."""
    return [w for w in _WORD.findall(text.casefold()) if not w.isdigit() and _stem(w) not in _STOP]


def stems(text: str) -> set[str]:
    """The first four letters of each content word. Georgian adds endings to a stem
    (წიგნი, წიგნები, წიგნისთვის), so a shared prefix is the match."""
    return {_stem(w) for w in _content(text)}


def words(text: str) -> list[str]:
    """The request's words worth searching for, once per stem, in order."""
    seen: set[str] = set()
    out = []
    for w in _content(text):
        if _stem(w) not in seen:
            seen.add(_stem(w))
            out.append(w)
    return out[:8]


_KEYWORD_STEMS = {cat: {s for w in kws for s in stems(w)} for cat, kws in CATEGORIES.items()}


def categories_named(text: str) -> list[str]:
    """Categories whose words appear in the text."""
    found = stems(text)
    return [cat for cat, ks in _KEYWORD_STEMS.items() if ks & found]


def parts(task: str) -> list[str]:
    """The separate things a request asks for, dropping parts with no content words."""
    return [p.strip() for p in _SPLIT.split(task) if stems(p)]


def _describes(word: str) -> bool:
    """A Georgian word in a describing form (genitive): ლეპტოპის, სამზარეულოს, ბავშვთა."""
    return bool(_GEORGIAN.match(word)) and (word.endswith("ს") or word.endswith("თა"))


def _title_stems(title: str) -> tuple[set[str], set[str]]:
    """(main, describing) stems of a title. In "ლეპტოპის ჩანთა" the bag is the main word and
    "ლეპტოპის" describes it; "ნაკრები" (a set of something) passes the role to what it is a set of."""
    main: set[str] = set()
    describing: set[str] = set()
    for chunk in title.casefold().split(","):
        tokens = re.findall(r"\w+", chunk)
        for i, w in enumerate(tokens):
            if len(w) < 3 or w.isdigit() or _stem(w) in _STOP:
                continue
            nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
            before_word = bool(nxt) and nxt[0].isalpha() and len(nxt) >= 3
            if _describes(w) and before_word and _stem(nxt) != "ნაკრ":
                describing.add(_stem(w))
            else:
                main.add(_stem(w))
    return main, describing


@dataclass
class Pick:
    """What one part of a request matched among the products it was given."""

    part: str
    named: list[str]                       # categories the part names
    best: dict[str, Any] | None = None     # the product to buy, if the part is clear enough
    candidates: list[dict[str, Any]] = field(default_factory=list)  # what was considered, best first
    ambiguous: bool = False                # a category was named, but nothing says which product


def pick(part: str, products: list[dict[str, Any]]) -> Pick:
    """Apply the rules in the module docstring to one part of a request."""
    wanted = stems(part)
    named = categories_named(part)
    result = Pick(part=part, named=named)
    must_be_main = {_stem(w) for w in _content(part) if not _describes(w)}
    in_stock = [p for p in products if p.get("stock", 0) > 0]

    keyword_stems = {s for c in named for s in _KEYWORD_STEMS[c]}
    asked = _content(part)

    def closeness(title: str) -> int:
        """How many letters the title's words share with the asked words: "ბურთი" is closer to
        "ბურთი" than to "ბურთულიანი", though both share the four-letter stem."""
        title_words = _content(title)
        total = 0
        for w in asked:
            best = 0
            for t in title_words:
                n = 0
                while n < min(len(w), len(t)) and w[n] == t[n]:
                    n += 1
                best = max(best, n)
            total += best if best >= 4 or best == len(w) else 0
        return total

    Row = tuple[tuple[int, int, int, int], dict[str, Any], bool]
    scored: list[Row] = []
    for p in in_stock:
        title = str(p.get("title", ""))
        main, describing = _title_stems(title)
        # A category word found only in a description says nothing about which product
        # ("წიგნები" should not pick the one book whose description says "ერთ წიგნად").
        in_description = stems(str(p.get("description", ""))) - keyword_stems
        score = (len(wanted & main), len(wanted & describing), len(wanted & in_description), closeness(title))
        covers = wanted <= (main | describing) and must_be_main <= main
        scored.append((score, p, covers))

    def ordered(rows: list[Row]) -> list[dict[str, Any]]:
        return [p for _, p, _ in sorted(rows, key=lambda r: (*(-x for x in r[0]), r[1].get("unit_price", 0)))]

    # 1. the title names everything the part says (inside the named category, if one has such a product)
    exact = [r for r in scored if r[2]]
    exact = [r for r in exact if r[1].get("category") in named] or exact
    if exact:
        result.candidates = ordered(exact)
        result.best = result.candidates[0]
        return result

    # 2. a category is named: only its products, ranked by what else matches
    if named:
        inside = [r for r in scored if r[1].get("category") in named]
        if not inside:
            return result
        matching = [r for r in inside if r[0][:3] != (0, 0, 0)]
        if matching:
            result.candidates = ordered(matching)
            result.best = result.candidates[0]
        else:
            result.candidates = ordered(inside)
            result.ambiguous = True
        return result

    # 3. no category: the title's main word must match
    by_main = [r for r in scored if r[0][0] > 0]
    if by_main:
        result.candidates = ordered(by_main)
        result.best = result.candidates[0]
    return result
