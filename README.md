# MTG Proxy Sheet Generator

Generates print-ready proxy sheets for Magic: The Gathering cards.  
Card images are fetched from [Scryfall](https://scryfall.com) and laid out on  
US Letter or A4 paper at **exact** MTG card dimensions (63 mm × 88 mm).

---

## Quick Start

```bash
# 1 – install dependencies
pip install -r requirements.txt

# 2 – create your decklist (one card name per line)
echo "Lightning Bolt" >> decklist.txt
echo "Counterspell"   >> decklist.txt

# 3 – generate the proxy sheet
python MTGproxyGenerator.py
```

Open `proxies.pdf`, print at **100 % scale (no fit-to-page)**, and cut along the crop marks.

---

## Decklist Format

`decklist.txt` — UTF-8 plain text, one entry per line. Two formats are supported
and can be freely mixed in the same file:

```
# Comments are ignored
4 Lightning Bolt
2x Counterspell
Black Lotus

# Moxfield export format (name, set code, collector number, foil marker)
1 Alhammarret's Archive (SLC) 27 *F*
```

| Rule | Detail |
|---|---|
| `#` lines | Ignored (comments) |
| Blank lines | Ignored |
| `4 Card Name` / `2x Card Name` | Adds that many copies |
| Bare `Card Name` | Adds one copy; uses Scryfall's default printing |
| `Card Name (SET) 123` | Requests the exact Scryfall printing for set `SET`, collector number `123` |
| `Card Name (SET) 123 *F*` | Same as above, and flags the entry as foil |
| Duplicate names | Each produces its own printed slot |

When a set code and collector number are present, the generator looks up that
**exact printing** via Scryfall's `/cards/{set}/{number}` endpoint first. If
that specific printing can't be found, it automatically falls back to a
name-only search, and logs a warning either way. Console output shows which
printing was used, e.g.:

```
Using Secret Lair Countdown printing:
Alhammarret's Archive (SLC) #27
```

or, for a plain name-only entry:

```
Using default printing: Sol Ring
```

---

## Double-Faced Cards

Transform and modal double-faced cards (e.g. `Westvale Abbey`, which
transforms into `Ormendahl, Profane Prince`) are detected automatically from
Scryfall's `card_faces` data — no special decklist syntax is needed:

```
1 Westvale Abbey
```

With `DOUBLE_FACED_MODE = "separate"` (the default, and currently the only
implemented mode), both faces are downloaded and printed as **two separate
standalone cards**:

```
Westvale Abbey (Front)
Ormendahl, Profane Prince (Back)
```

Console logging clearly shows the detection:

```
Detected double-faced card:
  Front: Westvale Abbey
  Back : Ormendahl, Profane Prince
```

Each face is cached under its own name so files never collide, e.g.:

```
Westvale Abbey_FRONT.jpg
Ormendahl, Profane Prince_BACK.jpg
```

**Goal:** print both faces, put them in the same card sleeve back-to-back,
and flip between them by hand during gameplay — no special sleeves or
physical DFC handling required. Normal single-faced cards are unaffected and
continue to produce exactly one printed slot.

`DOUBLE_FACED_MODE` can be changed near the top of `MTGproxyGenerator.py`.
Future modes (`paired`, `backsheet`) are reserved for later but not yet
implemented; any other value currently falls back to normal front-image-only
behaviour.

---

## Tokens

Tokens are generated as a **separate PDF** (`tokens.pdf`) at **half scale**,
so a full sheet of tokens fits on a single page.

| | Normal card | Token card |
|---|---|---|
| Size | 63 mm x 88 mm | 31.5 mm x 44 mm |
| Grid | 3 x 3 (9 per page) | 6 x 6 (36 per page) |
| Gutter | 1.0 mm | 1.0 mm |
| Output | `proxies.pdf` | `tokens.pdf` |
| Image cache | `images/` | `images/tokens/` |

### `tokens.txt`

Create a `tokens.txt` file using exactly the same syntax as `decklist.txt`
(quantities, Moxfield lines, and `#` comments all work):

```
4 Treasure
2 Soldier
1 Treasure (OTJ) 21
```

Token names are resolved through Scryfall's search endpoint restricted to
token/emblem layouts, so `Treasure` correctly finds the *token* rather than
a normal card that happens to share the name. If no token matches, the
lookup falls back to the regular card search.

If `tokens.txt` is missing or contains no entries, the token PDF is simply
skipped (this is not an error).

### Usage

```bash
# Deck PDF only (default, unchanged behaviour)
python MTGproxyGenerator.py

# Token PDF only
python MTGproxyGenerator.py --tokens

# Both deck PDF and token PDF
python MTGproxyGenerator.py --all
```

When generating tokens, the layout information block reports token-specific
values:

```
Layout information:
  Token Width      : 31.50 mm
  Token Height     : 44.00 mm
  Gutter Size      : 1.00 mm
  Rows             : 6
  Columns          : 6
  Tokens Per Page  : 36
  Total Grid Width : 194.00 mm
  Total Grid Height: 269.00 mm
```

> **Note:** a 6 x 6 token grid is 269 mm tall, which is slightly taller than
> the safe printable area of some printers on US Letter. The grid is
> positioned to stay fully on the page, but if your printer has a large
> bottom margin you can use `--token-rows 5`, a smaller `--gutter`, or
> `--paper a4` to gain clearance.

---

## Command-Line Options

| Option | Default | Description |
|---|---|---|
| `--paper {letter,a4}` | `letter` | Paper size |
| `--rows N` | `3` | Card rows per page |
| `--cols N` | `3` | Card columns per page |
| `--dpi N` | `300` | Image resolution (DPI) |
| `--bleed MM` | `0` | Bleed margin in mm around each card |
| `--gutter MM` | `1.0` | Spacing in mm between adjacent cards in the grid (does not scale card images) |
| `--back PATH` | *(none)* | Custom card-back image path |
| `--no-cropmarks` | *(marks on)* | Disable crop marks |
| `--no-pagenumbers` | *(numbers on)* | Disable page numbers |
| `--input FILE` | `decklist.txt` | Input decklist path |
| `--output FILE` | `proxies.pdf` | Output PDF path |
| `--images-dir DIR` | `images` | Local image cache directory |
| `--tokens` | *(off)* | Generate the **token PDF only** (from `tokens.txt`) |
| `--all` | *(off)* | Generate **both** the deck PDF and the token PDF |
| `--token-input FILE` | `tokens.txt` | Input token list path |
| `--token-output FILE` | `tokens.pdf` | Output token PDF path |
| `--token-images-dir DIR` | `images/tokens` | Token image cache directory |
| `--token-rows N` | `6` | Token rows per page |
| `--token-cols N` | `6` | Token columns per page |

### Examples

```bash
# A4 paper, 4 columns x 3 rows, with 1 mm bleed
python MTGproxyGenerator.py --paper a4 --cols 4 --rows 3 --bleed 1

# Wider gutters for easier scissor cutting
python MTGproxyGenerator.py --gutter 2.5

# Higher DPI output
python MTGproxyGenerator.py --dpi 600 --output my_deck.pdf

# Deck and tokens together, tokens 5 rows deep for extra printer clearance
python MTGproxyGenerator.py --all --token-rows 5

# No crop marks, no page numbers
python MTGproxyGenerator.py --no-cropmarks --no-pagenumbers
```

---

## Print Settings

| Setting | Value |
|---|---|
| **Scale / Fit** | **100% — actual size** (never "fit to page") |
| Paper | Match the `--paper` argument |
| Orientation | Portrait |
| Margins | Managed by the script; set printer to minimum margins |

> **HP DeskJet 2622 note:** This printer has a 12.7 mm non-printable bottom
> margin. The script automatically centres the card grid and shifts it upward
> so no card ever falls inside that dead zone.

---

## Layout Configuration

Two options control spacing and crop marks. They can be set as CLI flags or
by editing the constants near the top of `MTGproxyGenerator.py`:

| Constant | CLI flag | Default | Description |
|---|---|---|---|
| `GUTTER_MM` | `--gutter MM` | `1.0` | Spacing between adjacent cards. Card images are never scaled — only the space between cells changes. |
| `ENABLE_CROP_MARKS` | `--no-cropmarks` (to disable) | `True` | Draws thin 3 mm black crop marks just outside each card, positioned so they never overlap the artwork. |
| `TOP_CROP_RESERVE_MM` | *(constant only)* | `5` | Vertical space reserved above the top row so its crop marks stay on the page. |
| `BOTTOM_CROP_RESERVE_MM` | *(constant only)* | `5` | Vertical space reserved below the bottom row so its crop marks stay on the page. |

### Crop marks are part of the layout

Crop marks are treated as part of the printable layout rather than as
decoration drawn on top of it. The band that must stay on the sheet is:

```
bottom reserve + cards + gutters + top reserve
```

The grid is centred inside the usable band (printer bottom dead zone up to
the top edge of the paper, minus both reserves) and then clamped so that
**no crop mark can be pushed off the page**.

Previously the grid was only shifted up to clear the HP DeskJet 2622 bottom
dead zone, which left just 0.7 mm above the top row — the 4 mm top crop
marks overflowed the sheet by 3.3 mm and were clipped. The top margin is now
a guaranteed 5 mm.

Card size (63 × 88 mm), the 3 × 3 layout, and the 1 mm gutters are all
unchanged — only the grid's vertical placement moved. Cards are never
shrunk to make room.

### Can the reserves be asymmetric?

Yes — asymmetric values such as `5 / 2` or `5 / 0` keep **all crop marks
visible** in every supported layout. But on US Letter they make no
difference at all, because the bottom reserve is not the binding constraint:

| Layout | 5 / 5 | 5 / 2 | 5 / 0 | Marks visible |
|---|---|---|---|---|
| 3×3 Letter | top 5.00 / bot 8.40 | top 5.00 / bot 8.40 | top 5.00 / bot 8.40 | ✅ all three |
| 3×3 A4 | top 9.15 / bot 21.85 | top 10.65 / bot 20.35 | top 11.65 / bot 19.35 | ✅ all three |
| 6×6 token Letter | top 5.00 / bot 5.40 | top 5.00 / bot 5.40 | top 5.00 / bot 5.40 | ✅ all three |
| 6×6 token A4 | top 7.65 / bot 20.35 | top 9.15 / bot 18.85 | top 10.15 / bot 17.85 | ✅ all three |

On Letter the three configurations produce *identical* placement. A 3×3 grid
is 266 mm on a 279.4 mm sheet, so keeping the top marks on the page forces
the grid origin to **≤ 9.40 mm**, while clearing the 12.7 mm dead zone would
require **≥ 12.70 mm**. Those constraints are mutually exclusive by 3.3 mm
(6.3 mm for 6×6 tokens), so the fallback pins the grid at the highest
mark-safe position and the bottom reserve never participates.

This also means the DeskJet 2622 bottom dead-zone is **already not cleared on
Letter** (bottom margin 8.40 mm for 3×3, 5.40 mm for 6×6) at *any* reserve
value — 266 mm of cards + 8 mm of marks + 12.7 mm of dead zone needs
286.7 mm, but Letter offers only 279.4 mm. Raising the bottom reserve past
~10 mm starts clipping crop marks without ever gaining dead-zone clearance.

The reserve only acts as a real centring weight on A4, which has ~14 mm of
genuine headroom.

**Recommendation:** keep `5 / 5`. It is self-documenting (both values exceed
the 4 mm the marks actually need) and gives the most balanced A4 margins.
For true dead-zone clearance on Letter, change the layout rather than the
reserves — use `--rows 2`, a smaller `--gutter`, or `--paper a4`.

Every run prints a layout summary to the console, e.g.:

```
Layout information:
  Card Width       : 63.00 mm
  Card Height      : 88.00 mm
  Gutter Size      : 1.00 mm
  Rows             : 3
  Columns          : 3
  Total Grid Width : 191.00 mm
  Grid Height      : 266.00 mm
  Total Grid Height: 276.00 mm (incl. crop mark reserves)
  Crop Mark Length : 3.00 mm
  Top Margin       : 5.00 mm
  Bottom Margin    : 8.40 mm
```

---

## Features

| Feature | Detail |
|---|---|
| Exact card size | 63 mm × 88 mm, never scaled to fit |
| Configurable gutters | 1.0 mm default spacing between cards (adjust via `--gutter` or `GUTTER_MM`) so crop marks have room and hand-cutting is easier |
| Auto-centred grid | Horizontal and vertical centring with printer-margin awareness |
| Crop marks | Hairline corner marks on every card for clean cutting (toggle via `--no-cropmarks` or `ENABLE_CROP_MARKS`) |
| Crop marks never clipped | Top/bottom reserves (`TOP_CROP_RESERVE_MM` / `BOTTOM_CROP_RESERVE_MM`) keep every mark on the page without shrinking cards |
| Double-faced cards | Both faces detected and printed as two separate cards (`DOUBLE_FACED_MODE = "separate"`) |
| Token sheets | Optional `tokens.txt` -> half-scale `tokens.pdf` (31.5 x 44 mm, 6x6 per page) via `--tokens` / `--all` |
| Image caching | Downloaded images saved to `images/` and reused on re-runs |
| Placeholder tiles | Grey box with card name when an image cannot be fetched |
| Page numbers | Printed at the bottom of each page |
| Bleed option | Add a bleed margin for professional cutting workflows |
| Quantity support | `4 Lightning Bolt` prints four copies |
| Moxfield export support | `Card Name (SET) 123 *F*` resolves the exact printing (set + collector number, with foil flag) |

---

## Error Handling

| Situation | Behaviour |
|---|---|
| `decklist.txt` not found | Exits with a clear error message |
| `tokens.txt` missing or empty | Token PDF is skipped (not an error) |
| Token name not found as a token | Warning printed; falls back to normal card search |
| Card not found on Scryfall | Warning printed; grey placeholder in PDF |
| Scryfall request timeout | Warning printed; grey placeholder in PDF |
| Network error | Warning printed; grey placeholder in PDF |
| Grid taller than printable area | Note printed; crop marks kept on the page — reduce rows or gutter |

---

## Scryfall API

This tool uses the [Scryfall REST API](https://scryfall.com/docs/api).  
Requests are throttled to ≥ 100 ms apart, within Scryfall's guidelines.  
No API key is required.

---

## Requirements

- Python 3.10+
- `requests` — HTTP client
- `Pillow` — image resizing
- `reportlab` — PDF generation

```bash
pip install -r requirements.txt
```

---

## File Layout

```
HomeLab/
├── MTGproxyGenerator.py   # main script
├── requirements.txt        # Python dependencies
├── README.md               # this file
├── decklist.txt            # your card list (create this)
├── tokens.txt              # your token list (optional)
├── images/                 # auto-created; cached card images
│   └── tokens/             # auto-created; cached token images
├── proxies.pdf             # auto-created; deck output PDF
└── tokens.pdf              # auto-created; token output PDF (--tokens/--all)
```

---

## License

This project is for personal, non-commercial use.  
Magic: The Gathering card images are © Wizards of the Coast.  
Card data is provided by [Scryfall](https://scryfall.com) under their  
[terms of service](https://scryfall.com/docs/terms).
