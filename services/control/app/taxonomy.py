"""Product categories, and filling in a mandate's scope from the user's request.

The categories are a fixed list of everyday kinds of goods, the way card networks group
merchants by category code. A shop tags each product with one of them; a mandate allows some
of them (or any, by the user's explicit choice).

`suggest_scope` only PROPOSES categories and shops for the form, before the user signs.
Nothing here grants anything: the user sees the proposal, can change it, and signs the
mandate. Once signed, the agent cannot widen it.
"""

from __future__ import annotations

from .matching import CATEGORIES, Pick, categories_named, parts, pick, stems, words

__all__ = ["CATEGORIES", "LABELS", "Pick", "categories_named", "parts", "pick", "stems", "words"]

# How the user reads them (the web UI keeps the same names in lib/text.ts).
LABELS: dict[str, str] = {
    "books": "წიგნები", "stationery": "საკანცელარიო", "bags": "ჩანთები", "toys": "სათამაშოები",
    "electronics": "ელექტრონიკა", "phones": "ტელეფონები", "computers": "კომპიუტერები",
    "accessories": "აქსესუარები", "appliances": "საყოფაცხოვრებო ტექნიკა", "kitchen": "სამზარეულო",
    "home": "სახლის ნივთები", "furniture": "ავეჯი", "tools": "ხელსაწყოები", "groceries": "სურსათი",
    "drinks": "სასმელები", "hygiene": "ჰიგიენა", "cleaning": "დასუფთავება", "sports": "სპორტი",
    "clothing": "ტანსაცმელი", "shoes": "ფეხსაცმელი", "other": "სხვა",
}
