#!/usr/bin/env python3
"""
MTG Proxy Sheet Generator
=========================
Reads card entries from decklist.txt, fetches card images via the Scryfall API,
and produces a print-ready proxies.pdf at exact Magic: The Gathering card
dimensions (63 mm x 88 mm) on US Letter or A4 paper.

Decklist formats supported:
    Simple:    "1 Sol Ring"
    Moxfield:  "1 Alhammarret's Archive (SLC) 27 *F*"
               (quantity, name, set code, collector number, foil marker)

Double-faced cards (e.g. Westvale Abbey // Ormendahl, Profane Prince) are
detected automatically. With DOUBLE_FACED_MODE = "separate" (the default and
only implemented mode), both faces are downloaded and printed as their own
standalone cards so they can be placed together in one sleeve and flipped.

Scryfall API docs: https://scryfall.com/docs/api
Rate limit: 50-100 ms between requests (we use 100 ms to be polite).

Token support:
    If tokens.txt exists, --tokens or --all generates a separate tokens.pdf
    containing half-scale token cards (31.5 mm x 44 mm) laid out 6x6 per page
    with the same gutters. Token images are cached in images/tokens/.

Crop marks are treated as part of the printable layout: TOP_CROP_RESERVE_MM
and BOTTOM_CROP_RESERVE_MM reserve vertical space above the top row and below
the bottom row, so the grid is positioned such that every crop mark stays on
the page. Card size, grid dimensions, and gutters are never reduced to make
this fit.

Usage:
    python MTGproxyGenerator.py [options]

Options:
    --paper {letter,a4}   Paper size (default: letter)
    --rows N              Grid rows per page (default: 3)
    --cols N              Grid columns per page (default: 3)
    --dpi N               Output image resolution in DPI (default: 300)
    --bleed MM            Bleed margin in mm around each card (default: 0)
    --gutter MM           Spacing in mm between adjacent cards (default: 1.0)
    --back PATH           Path to a custom card-back image (optional)
    --no-cropmarks        Disable crop marks
    --no-pagenumbers      Disable page numbers
    --input FILE          Input decklist file (default: decklist.txt)
    --output FILE         Output PDF file (default: proxies.pdf)
    --images-dir DIR      Directory for cached images (default: images)
    --tokens              Generate the token PDF only (from tokens.txt)
    --all                 Generate both the deck PDF and the token PDF
    --token-input FILE    Token list file (default: tokens.txt)
    --token-output FILE   Token PDF file (default: tokens.pdf)
    --token-images-dir D  Token image cache dir (default: images/tokens)
    --token-rows N        Token rows per page (default: 6)
    --token-cols N        Token columns per page (default: 6)
"""

import argparse
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import requests
from PIL import Image
from reportlab.lib.pagesizes import LETTER, A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

# ---------------------------------------------------------------------------
# Physical constants – these are the official Magic: The Gathering card size.
# Do NOT change these values.
# ---------------------------------------------------------------------------
CARD_W_MM = 63.0   # card width in millimetres
CARD_H_MM = 88.0   # card height in millimetres

# ---------------------------------------------------------------------------
# Token cards – printed at half scale so several fit on a single sheet.
# These are deliberately NOT exactly half of 63x88 in the height dimension;
# 31.5 x 44 mm is the requested token size.
# ---------------------------------------------------------------------------
TOKEN_W_MM = 31.5   # token width in millimetres  (half of 63 mm)
TOKEN_H_MM = 44.0   # token height in millimetres (half of 88 mm)

# Token sheets use their own denser grid.
TOKEN_COLS = 6
TOKEN_ROWS = 6

# Default token file locations.
TOKEN_INPUT_FILE  = "tokens.txt"
TOKEN_OUTPUT_FILE = "tokens.pdf"
TOKEN_IMAGES_DIR  = "images/tokens"

# HP DeskJet 2622 minimum non-printable bottom margin.
PRINTER_BOTTOM_MARGIN_MM = 12.7

# Scryfall public API base URL.
SCRYFALL_API = "https://api.scryfall.com"

# Scryfall now requires a descriptive User-Agent that identifies your app.
# See: https://scryfall.com/docs/api#client-user-agents
SCRYFALL_HEADERS = {
    "User-Agent": "MTGProxyGenerator/1.0 (personal proxy printing tool)",
    "Accept": "application/json",
}

# Polite inter-request delay recommended by Scryfall (50-100 ms).
REQUEST_DELAY_S = 0.1

# Crop mark visual settings.
CROP_MARK_LEN_MM    = 3.0   # length of each crop mark arm
CROP_MARK_OFFSET_MM = 1.0   # gap between card corner and start of mark

# Vertical space reserved above the top row and below the bottom row so that
# crop marks are treated as part of the printable layout and never fall off
# the sheet. These must be >= CROP_MARK_OFFSET_MM + CROP_MARK_LEN_MM (4 mm).
#
# Asymmetric values (e.g. 5 / 2 or 5 / 0) are valid and keep all marks
# visible, but on US Letter they have no effect: a 3x3 grid (266 mm) on a
# 279.4 mm sheet forces the origin to <= 9.40 mm to keep the top marks on the
# page, while clearing PRINTER_BOTTOM_MARGIN_MM would need >= 12.70 mm. Those
# constraints conflict by 3.3 mm, so the fallback below pins the grid and the
# bottom reserve never participates. It only acts as a centring weight on
# larger paper (A4), which has real headroom. See README "Can the reserves be
# asymmetric?" for the measured comparison.
TOP_CROP_RESERVE_MM    = 5
BOTTOM_CROP_RESERVE_MM = 5

# ---------------------------------------------------------------------------
# User-configurable layout options.
# ---------------------------------------------------------------------------
ENABLE_CROP_MARKS = True   # draw corner crop marks around every card
GUTTER_MM         = 1.0    # spacing (mm) between adjacent cards in the grid

# Double-faced card handling.
#   "separate" – print each face as its own standalone printable card
#                (front and back can be sleeved together and flipped by hand).
#   Future modes (not yet implemented): "paired", "backsheet".
DOUBLE_FACED_MODE = "separate"

# Page-number text settings.
PAGE_NUM_FONT = "Helvetica"
PAGE_NUM_SIZE = 7   # points


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    """Build and return the command-line argument parser."""
    p = argparse.ArgumentParser(
        description="Generate printable MTG proxy sheets from a decklist."
    )
    p.add_argument(
        "--paper", choices=["letter", "a4"], default="letter",
        help="Paper size (default: letter)"
    )
    p.add_argument(
        "--rows", type=int, default=3,
        help="Card rows per page (default: 3)"
    )
    p.add_argument(
        "--cols", type=int, default=3,
        help="Card columns per page (default: 3)"
    )
    p.add_argument(
        "--dpi", type=int, default=300,
        help="Image resolution in DPI (default: 300)"
    )
    p.add_argument(
        "--bleed", type=float, default=0.0,
        help="Bleed margin in mm added around each card (default: 0)"
    )
    p.add_argument(
        "--gutter", type=float, default=GUTTER_MM,
        help=f"Gutter spacing in mm between adjacent cards (default: {GUTTER_MM})"
    )
    p.add_argument(
        "--back", type=str, default=None,
        help="Path to a custom card-back image (optional)"
    )
    p.add_argument(
        "--no-cropmarks", dest="cropmarks", action="store_false",
        default=ENABLE_CROP_MARKS,
        help="Disable crop marks"
    )
    p.add_argument(
        "--no-pagenumbers", dest="pagenumbers", action="store_false", default=True,
        help="Disable page numbers"
    )
    p.add_argument(
        "--input", default="decklist.txt",
        help="Input decklist file (default: decklist.txt)"
    )
    p.add_argument(
        "--output", default="proxies.pdf",
        help="Output PDF path (default: proxies.pdf)"
    )
    p.add_argument(
        "--images-dir", default="images",
        help="Local image cache directory (default: images)"
    )
    p.add_argument(
        "--tokens", action="store_true",
        help="Generate the token PDF only (from tokens.txt)"
    )
    p.add_argument(
        "--all", dest="all_sheets", action="store_true",
        help="Generate both the deck PDF and the token PDF"
    )
    p.add_argument(
        "--token-input", default=TOKEN_INPUT_FILE,
        help=f"Input token list file (default: {TOKEN_INPUT_FILE})"
    )
    p.add_argument(
        "--token-output", default=TOKEN_OUTPUT_FILE,
        help=f"Output token PDF path (default: {TOKEN_OUTPUT_FILE})"
    )
    p.add_argument(
        "--token-images-dir", default=TOKEN_IMAGES_DIR,
        help=f"Token image cache directory (default: {TOKEN_IMAGES_DIR})"
    )
    p.add_argument(
        "--token-rows", type=int, default=TOKEN_ROWS,
        help=f"Token rows per page (default: {TOKEN_ROWS})"
    )
    p.add_argument(
        "--token-cols", type=int, default=TOKEN_COLS,
        help=f"Token columns per page (default: {TOKEN_COLS})"
    )
    return p


# ---------------------------------------------------------------------------
# Decklist loading
# ---------------------------------------------------------------------------

# Matches Moxfield-style export lines, e.g.:
#   "Alhammarret's Archive (SLC) 27 *F*"
#   "Lightning Bolt (LEA) 162"
# Group breakdown:
#   name  – card name (non-greedy, up to the set-code parenthesis)
#   set   – 2-6 character alphanumeric set code inside parentheses
#   num   – collector number (alphanumeric, may include letters/hyphens)
#   foil  – single-letter foil marker inside asterisks (e.g. "F")
MOXFIELD_LINE_RE = re.compile(
    r"^(?P<name>.+?)\s*\((?P<set>[A-Za-z0-9]{2,6})\)"
    r"\s*(?P<num>[A-Za-z0-9\-]+)?"
    r"\s*(?:\*(?P<foil>[A-Za-z])\*)?\s*$"
)


@dataclass
class CardEntry:
    """
    A single card slot to be printed.

    `set_code` and `collector_number` are populated only when the decklist
    line uses the Moxfield export format (name + set + collector number).
    Plain "Card Name" lines leave them as None, preserving the simple
    name-only lookup behaviour.
    """
    name: str
    set_code: str = None
    collector_number: str = None
    foil: bool = False
    is_token: bool = False

    def __str__(self) -> str:
        return self.name


def _parse_decklist_line(line: str) -> CardEntry:
    """
    Parse a single (quantity-stripped) decklist line into a CardEntry.

    Supports both:
    - Simple format:    "Sol Ring"
    - Moxfield format:  "Alhammarret's Archive (SLC) 27 *F*"

    Falls back to treating the entire line as a bare card name if it does
    not match the Moxfield pattern, so plain decklists keep working.
    """
    match = MOXFIELD_LINE_RE.match(line)
    if match:
        name   = match.group("name").strip()
        set_code = match.group("set")
        num      = match.group("num")
        foil     = bool(match.group("foil"))
        return CardEntry(name=name, set_code=set_code,
                         collector_number=num, foil=foil)

    # Not a Moxfield-formatted line — treat as a bare card name.
    return CardEntry(name=line.strip())


def load_decklist(path: str, is_token: bool = False,
                  required: bool = True) -> list:
    """
    Read card entries from *path* (UTF-8 text file), one per line.

    - Blank lines and lines beginning with '#' are ignored.
    - Optional leading quantity: '4 Lightning Bolt' or '2x Counterspell'.
      Without a quantity prefix the card is added once.
    - Supports the Moxfield export format:
          '1 Alhammarret's Archive (SLC) 27 *F*'
      which captures set code, collector number, and foil marker in
      addition to the quantity and card name.
    - Duplicate names are preserved; each occurrence produces a printed copy.

    *is_token* marks every parsed entry as a token so Scryfall lookups use
    the token search endpoint.

    When *required* is False, a missing or empty file returns an empty list
    instead of exiting — used for the optional tokens.txt workflow.

    Returns a flat list of CardEntry objects.
    """
    fpath = Path(path)
    if not fpath.exists():
        if not required:
            return []
        print(f"ERROR: Decklist file not found: '{path}'", file=sys.stderr)
        sys.exit(1)

    cards = []
    with fpath.open(encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue

            # Match optional leading quantity, e.g. "4 " or "2x ".
            qty_match = re.match(r"^(\d+)x?\s+(.+)$", line)
            if qty_match:
                qty  = int(qty_match.group(1))
                rest = qty_match.group(2).strip()
            else:
                qty  = 1
                rest = line

            entry = _parse_decklist_line(rest)
            entry.is_token = is_token
            cards.extend([entry] * qty)

    if not cards:
        if not required:
            return []
        print("ERROR: Decklist is empty after ignoring blank lines.", file=sys.stderr)
        sys.exit(1)

    return cards


def load_tokenlist(path: str) -> list:
    """
    Read token entries from *path* (default: tokens.txt).

    Uses the same parsing rules as load_decklist (quantities, Moxfield
    format, comments) but marks every entry as a token and treats a
    missing/empty file as "no tokens" rather than an error.
    """
    return load_decklist(path, is_token=True, required=False)


# ---------------------------------------------------------------------------
# Scryfall image fetching
# ---------------------------------------------------------------------------

def _safe_filename(card_name: str) -> str:
    """
    Convert a card name to a safe filesystem filename by replacing
    characters that are illegal on Windows, macOS, and Linux.
    """
    safe = re.sub(r'[\\/:*?"<>|]', "_", card_name)
    return safe + ".jpg"


def _safe_filename_for_entry(entry: "CardEntry", face: str = None) -> str:
    """
    Build a cache filename for a CardEntry.

    When a specific printing is requested (set code + collector number),
    the filename includes that printing info so different printings of
    the same card name are cached separately instead of colliding.

    *face*, when given (e.g. "FRONT" or "BACK"), is appended so that both
    faces of a double-faced card get distinct, non-colliding filenames
    even before the card's metadata (and therefore each face's own name)
    has been looked up, e.g. "Westvale_Abbey_FRONT.jpg".
    """
    base = entry.name
    if entry.set_code and entry.collector_number:
        base += f"_{entry.set_code}_{entry.collector_number}"
        if entry.foil:
            base += "_F"
    if face:
        base += f"_{face.upper()}"
    return _safe_filename(base)


def _face_cache_filename(entry: "CardEntry", face_name: str, face_label: str) -> str:
    """
    Build a cache filename for one face of a double-faced card, using that
    face's own name (as returned by Scryfall) rather than the deck entry's
    front-face name, so the back face is cached under its own identity.

    Example: face_name="Ormendahl, Profane Prince", face_label="BACK"
             -> "Ormendahl__Profane_Prince_BACK.jpg"
    """
    base = face_name
    if entry.set_code and entry.collector_number:
        base += f"_{entry.set_code}_{entry.collector_number}"
        if entry.foil:
            base += "_F"
    base += f"_{face_label.upper()}"
    return _safe_filename(base)


def _is_double_faced(card_data: dict) -> bool:
    """
    Return True if *card_data* represents a double-faced card whose faces
    each have their own image (transform, modal DFC, etc.), as opposed to
    a single-faced card or a split/adventure card that shares one image.
    """
    faces = card_data.get("card_faces")
    if not faces or len(faces) < 2:
        return False
    return all("image_uris" in face for face in faces)


def _extract_image_uri(card_data: dict) -> str:
    """
    Return the 'normal' quality image URI from a Scryfall card object.

    Handles:
    - Standard single-faced cards  (card_data['image_uris'])
    - Double-faced cards            (card_data['card_faces'][0]['image_uris'])

    Returns an empty string if no URI can be found.
    """
    # Single-faced card
    if "image_uris" in card_data:
        return card_data["image_uris"].get("normal", "")

    # Double-faced card: use the front face (index 0)
    if "card_faces" in card_data:
        for face in card_data["card_faces"]:
            uri = face.get("image_uris", {}).get("normal", "")
            if uri:
                return uri

    return ""


def _lookup_card_data(entry: "CardEntry"):
    """
    Resolve *entry* to a Scryfall card object.

    Priority order:
    0. Token search via /cards/search restricted to token/emblem layouts,
       when the entry came from tokens.txt (avoids resolving e.g. "Treasure"
       to the non-token card of the same name).
    1. Exact printing lookup via /cards/{set_code}/{collector_number}
       when both are known (Moxfield export format).
    2. Exact name lookup via /cards/named?exact= as a fallback.
    3. Error logging if neither succeeds.

    Returns the card data dict, or None if lookup failed (a warning has
    already been printed in that case).
    """
    card_data = None

    # --- Token lookup: tokens are separate Scryfall objects -----------------
    # An exact-name lookup often resolves to the *non-token* card of the same
    # name (e.g. "Treasure"), so tokens are resolved with a search restricted
    # to token layouts. Falls through to the normal paths if nothing matches.
    if entry.is_token and not (entry.set_code and entry.collector_number):
        try:
            resp = requests.get(
                f"{SCRYFALL_API}/cards/search",
                params={"q": f'!"{entry.name}" (t:token OR t:emblem)',
                        "unique": "cards", "order": "released"},
                headers=SCRYFALL_HEADERS,
                timeout=15,
            )
        except requests.exceptions.RequestException as exc:
            print(f"\n    WARNING: Network error searching token "
                  f"'{entry.name}': {exc}")
            resp = None

        if resp is not None and resp.status_code == 200:
            results = resp.json().get("data", [])
            if results:
                card_data = results[0]
                print(f"\n    Using token printing: {entry.name} "
                      f"({card_data.get('set', '?').upper()})")
                time.sleep(REQUEST_DELAY_S)
        elif resp is not None and resp.status_code == 404:
            print(f"\n    WARNING: No token named '{entry.name}' found; "
                  f"falling back to normal card search.")

    # --- Priority 1: exact set code + collector number printing ------------
    if card_data is None and entry.set_code and entry.collector_number:
        try:
            resp = requests.get(
                f"{SCRYFALL_API}/cards/{entry.set_code.lower()}/{entry.collector_number}",
                headers=SCRYFALL_HEADERS,
                timeout=15,
            )
        except requests.exceptions.Timeout:
            print(f"\n    WARNING: Scryfall request timed out for "
                  f"'{entry.name}' ({entry.set_code}) #{entry.collector_number}.")
            resp = None
        except requests.exceptions.RequestException as exc:
            print(f"\n    WARNING: Network error for "
                  f"'{entry.name}' ({entry.set_code}) #{entry.collector_number}: {exc}")
            resp = None

        if resp is not None and resp.status_code == 200:
            card_data = resp.json()
            set_name  = card_data.get("set_name", entry.set_code)
            print(f"\n    Using {set_name} printing:\n"
                  f"    {entry.name} ({entry.set_code}) #{entry.collector_number}")
            time.sleep(REQUEST_DELAY_S)   # polite delay before falling through
        elif resp is not None and resp.status_code == 404:
            print(f"\n    WARNING: Printing {entry.set_code} #{entry.collector_number} "
                  f"not found for '{entry.name}'; falling back to name search.")
        elif resp is not None:
            print(f"\n    WARNING: Scryfall HTTP {resp.status_code} for "
                  f"'{entry.name}' ({entry.set_code}) #{entry.collector_number}; "
                  f"falling back to name search.")

    # --- Priority 2: exact name lookup (default printing) -------------------
    if card_data is None:
        try:
            resp = requests.get(
                f"{SCRYFALL_API}/cards/named",
                params={"exact": entry.name},
                headers=SCRYFALL_HEADERS,
                timeout=15,
            )
        except requests.exceptions.Timeout:
            print(f"\n    WARNING: Scryfall request timed out for '{entry.name}'.")
            return None
        except requests.exceptions.RequestException as exc:
            print(f"\n    WARNING: Network error for '{entry.name}': {exc}")
            return None

        if resp.status_code == 404:
            print(f"\n    WARNING: Card not found on Scryfall: '{entry.name}'")
            return None
        if resp.status_code != 200:
            print(f"\n    WARNING: Scryfall HTTP {resp.status_code} for '{entry.name}'")
            return None

        card_data = resp.json()
        print(f"\n    Using default printing: {entry.name}")

    return card_data


def _download_image(image_uri: str, local_file: Path, context_name: str) -> str:
    """
    Download *image_uri* to *local_file* and return the local path, or ""
    on failure. Errors are logged with *context_name* for identification.
    """
    if not image_uri:
        print(f"\n    WARNING: No image URI found for '{context_name}'")
        return ""

    try:
        img_resp = requests.get(image_uri, timeout=30, stream=True,
                                headers={"User-Agent": SCRYFALL_HEADERS["User-Agent"]})
        img_resp.raise_for_status()
    except requests.exceptions.Timeout:
        print(f"\n    WARNING: Image download timed out for '{context_name}'.")
        return ""
    except requests.exceptions.RequestException as exc:
        print(f"\n    WARNING: Image download failed for '{context_name}': {exc}")
        return ""

    # Write image bytes to disk in chunks to handle large files gracefully.
    with local_file.open("wb") as fh:
        for chunk in img_resp.iter_content(chunk_size=8192):
            fh.write(chunk)

    return str(local_file)


def fetch_card_faces(entry: "CardEntry", images_dir: str) -> list:
    """
    Resolve *entry* on Scryfall and download the image(s) needed to print it.

    Normal (single-faced) cards return a single-element list.

    Double-faced cards (card_faces with per-face images, e.g. transform or
    modal DFCs) are detected and — when DOUBLE_FACED_MODE == "separate" —
    both faces are downloaded and returned as two separate printable
    entries, so each face can be treated as its own card in the PDF.

    Returns a list of dicts, each with:
        "display_name" – name to show on placeholders / logging
        "path"         – local image file path, or "" on failure
        "was_cached"   – True if the image was already on disk (no download)
    """
    images_path = Path(images_dir)
    images_path.mkdir(parents=True, exist_ok=True)

    # --- Cache hit: plain single-faced card already cached ------------------
    # Most decklist entries are normal cards, so we can skip the metadata
    # lookup entirely if the plain-named image is already on disk. Double-
    # faced cards are cached under their own face names (see below) and so
    # always require one metadata lookup to learn those names, even on a
    # cache hit — but no image is re-downloaded once both faces exist.
    plain_cached = images_path / _safe_filename_for_entry(entry)
    if plain_cached.exists():
        return [{"display_name": entry.name, "path": str(plain_cached), "was_cached": True}]

    # --- Resolve card metadata ------------------------------------------------
    card_data = _lookup_card_data(entry)
    if card_data is None:
        return [{"display_name": entry.name, "path": "", "was_cached": False}]

    # --- Double-faced card: download both faces separately -------------------
    if _is_double_faced(card_data) and DOUBLE_FACED_MODE == "separate":
        faces = card_data["card_faces"]
        front_face, back_face = faces[0], faces[1]
        front_name = front_face.get("name", entry.name)
        back_name  = back_face.get("name", entry.name)

        front_cached = images_path / _face_cache_filename(entry, front_name, "FRONT")
        back_cached  = images_path / _face_cache_filename(entry, back_name, "BACK")

        print(f"\n    Detected double-faced card:")
        print(f"      Front: {front_name}")
        print(f"      Back : {back_name}")

        front_was_cached = front_cached.exists()
        if front_was_cached:
            front_path = str(front_cached)
        else:
            time.sleep(REQUEST_DELAY_S)
            front_uri  = front_face.get("image_uris", {}).get("normal", "")
            front_path = _download_image(front_uri, front_cached, front_name)

        back_was_cached = back_cached.exists()
        if back_was_cached:
            back_path = str(back_cached)
        else:
            time.sleep(REQUEST_DELAY_S)
            back_uri  = back_face.get("image_uris", {}).get("normal", "")
            back_path = _download_image(back_uri, back_cached, back_name)

        return [
            {"display_name": front_name, "path": front_path, "was_cached": front_was_cached},
            {"display_name": back_name,  "path": back_path,  "was_cached": back_was_cached},
        ]

    # --- Normal single-faced card ---------------------------------------------
    image_uri = _extract_image_uri(card_data)
    time.sleep(REQUEST_DELAY_S)
    path = _download_image(image_uri, plain_cached, entry.name)
    return [{"display_name": entry.name, "path": path, "was_cached": False}]


# ---------------------------------------------------------------------------
# Image pre-processing with Pillow
# ---------------------------------------------------------------------------

def prepare_image(local_path: str, target_w_px: int, target_h_px: int) -> str:
    """
    Ensure the image at *local_path* is exactly *target_w_px* x *target_h_px*.

    If the image is already the correct size it is returned as-is.
    Otherwise it is resized with LANCZOS (high quality) and saved alongside
    the original with a size suffix so the cache file is not overwritten.

    Returns the path to use when embedding in the PDF.
    """
    with Image.open(local_path) as img:
        if img.size == (target_w_px, target_h_px):
            return local_path

        resized = img.resize((target_w_px, target_h_px), Image.LANCZOS)

    p            = Path(local_path)
    resized_path = p.parent / (p.stem + f"_{target_w_px}x{target_h_px}" + p.suffix)
    resized.save(resized_path, "JPEG", quality=95)
    return str(resized_path)


# ---------------------------------------------------------------------------
# Layout mathematics
# ---------------------------------------------------------------------------

def calculate_grid_layout(page_w_pt: float, page_h_pt: float,
                          cols: int, rows: int,
                          bleed_mm: float,
                          gutter_mm: float = GUTTER_MM,
                          card_w_mm: float = CARD_W_MM,
                          card_h_mm: float = CARD_H_MM) -> dict:
    """
    Calculate all PDF-point coordinates for the card grid on one page.

    Each 'cell' contains one card plus the bleed margin on all four sides.
    Cells are separated from their neighbours by a fixed gutter so that
    crop marks have room to live without overlapping adjacent artwork.
    The card image itself is NEVER scaled to make room for the gutter —
    card dimensions stay exactly 63mm x 88mm.

    The grid is centred horizontally. Vertically it is centred within the
    usable band, which runs from the printer's bottom dead zone to the top of
    the sheet, *minus* the crop-mark reserves at the top and bottom. Crop
    marks are therefore treated as part of the printable layout and can never
    be pushed off the page.

    Returns a dict with keys:
        card_w_pt, card_h_pt   – card dimensions in PDF points (unscaled)
        bleed_pt               – bleed in PDF points
        gutter_pt              – gutter spacing in PDF points
        cell_w_pt, cell_h_pt   – cell dimensions (card + 2 * bleed)
        grid_w_pt, grid_h_pt   – full grid bounding box (cells + gutters)
        origin_x_pt            – left edge of grid
        origin_y_pt            – bottom edge of grid (ReportLab y-up origin)
        top_margin_pt          – space between grid top and page top
        bottom_margin_pt       – space between page bottom and grid bottom
        top_reserve_pt         – space reserved for top-row crop marks
        bottom_reserve_pt      – space reserved for bottom-row crop marks
        rows, cols             – grid dimensions
    """
    card_w_pt  = card_w_mm * mm
    card_h_pt  = card_h_mm * mm
    bleed_pt   = bleed_mm  * mm
    gutter_pt  = gutter_mm * mm

    cell_w_pt  = card_w_pt + 2 * bleed_pt
    cell_h_pt  = card_h_pt + 2 * bleed_pt

    # Grid width/height = all cells, plus gutters between (not around) cells.
    grid_w_pt  = cols * cell_w_pt + (cols - 1) * gutter_pt
    grid_h_pt  = rows * cell_h_pt + (rows - 1) * gutter_pt

    # Centre horizontally.
    origin_x_pt = (page_w_pt - grid_w_pt) / 2

    # --- Vertical placement -------------------------------------------------
    # Crop marks are part of the printable layout, not decoration drawn on
    # top of it. The band that must stay on the sheet is therefore:
    #
    #     bottom reserve + grid + top reserve
    #
    # The usable band runs from the printer's bottom dead zone up to the top
    # edge of the paper. We centre the grid inside that band, then clamp it so
    # neither the bottom nor the top crop marks are pushed off the page.
    printer_bottom_pt = PRINTER_BOTTOM_MARGIN_MM * mm
    top_reserve_pt    = TOP_CROP_RESERVE_MM      * mm
    bottom_reserve_pt = BOTTOM_CROP_RESERVE_MM   * mm

    # Lowest the grid may sit: clear of both the printer dead zone and the
    # space needed by the bottom row's crop marks.
    min_y = max(printer_bottom_pt, 0.0) + bottom_reserve_pt

    # Highest the grid may sit: leave room for the top row's crop marks.
    max_y = page_h_pt - grid_h_pt - top_reserve_pt

    # Centre the grid within the usable band, then clamp.
    usable_bottom = min_y
    usable_top    = page_h_pt - top_reserve_pt
    ideal_y       = usable_bottom + ((usable_top - usable_bottom) - grid_h_pt) / 2

    if max_y < min_y:
        # The grid plus both reserves cannot fit in the safe band. Keeping the
        # crop marks visible takes priority, so fall back to the tallest
        # placement that still keeps every mark on the physical page.
        origin_y_pt = max(bottom_reserve_pt,
                          min(ideal_y, page_h_pt - grid_h_pt - top_reserve_pt))
        origin_y_pt = max(0.0, origin_y_pt)
    else:
        origin_y_pt = min(max(ideal_y, min_y), max_y)

    # Actual margins produced by the placement above, for diagnostics.
    top_margin_pt    = page_h_pt - (origin_y_pt + grid_h_pt)
    bottom_margin_pt = origin_y_pt

    # Warn if the grid plus its crop-mark reserves does not fit the safe area.
    # Because keeping crop marks on the page takes priority, the bottom row can
    # end up inside the printer's dead zone; report the measured shortfall
    # rather than a vague "may" so the user knows exactly what to expect.
    printable_height = page_h_pt - printer_bottom_pt
    required_height  = grid_h_pt + top_reserve_pt + bottom_reserve_pt
    if required_height > printable_height:
        print(
            f"\n  NOTE: The {rows}x{cols} grid ({grid_h_pt / mm:.1f} mm) plus crop-mark "
            f"reserves ({(top_reserve_pt + bottom_reserve_pt) / mm:.1f} mm) needs "
            f"{required_height / mm:.1f} mm,"
            f"\n        which exceeds the printer's safe area ({printable_height / mm:.1f} mm)."
            "\n        All crop marks have been kept on the page (this takes priority)."
        )
        if bottom_margin_pt < printer_bottom_pt:
            print(
                f"        The bottom margin is {bottom_margin_pt / mm:.1f} mm, inside the "
                f"{printer_bottom_pt / mm:.1f} mm dead zone by "
                f"{(printer_bottom_pt - bottom_margin_pt) / mm:.1f} mm -"
                "\n        the bottom row may be clipped on this printer."
            )
        print("        Reduce rows, reduce --gutter, or use a larger paper size.")

    return {
        "card_w_pt":       card_w_pt,
        "card_h_pt":       card_h_pt,
        "bleed_pt":        bleed_pt,
        "gutter_pt":       gutter_pt,
        "cell_w_pt":       cell_w_pt,
        "cell_h_pt":       cell_h_pt,
        "grid_w_pt":       grid_w_pt,
        "grid_h_pt":       grid_h_pt,
        "origin_x_pt":     origin_x_pt,
        "origin_y_pt":     origin_y_pt,
        "top_margin_pt":   top_margin_pt,
        "bottom_margin_pt": bottom_margin_pt,
        "top_reserve_pt":  top_reserve_pt,
        "bottom_reserve_pt": bottom_reserve_pt,
        "rows":            rows,
        "cols":            cols,
    }


# ---------------------------------------------------------------------------
# PDF drawing helpers
# ---------------------------------------------------------------------------

def draw_crop_marks(c: canvas.Canvas,
                    card_x: float, card_y: float,
                    card_w: float, card_h: float) -> None:
    """
    Draw four corner crop marks around the card rectangle defined by
    (card_x, card_y, card_w, card_h) in PDF points.

    Each corner gets one horizontal and one vertical hairline arm, offset
    slightly from the card edge so they do not overlap the printed image.
    """
    mark_len = CROP_MARK_LEN_MM    * mm
    offset   = CROP_MARK_OFFSET_MM * mm

    c.saveState()
    c.setStrokeColorRGB(0, 0, 0)
    c.setLineWidth(0.25)   # hairline weight

    # Each corner: (x, y, horizontal direction, vertical direction)
    corners = [
        (card_x,           card_y,           -1, -1),   # bottom-left
        (card_x + card_w,  card_y,            1, -1),   # bottom-right
        (card_x,           card_y + card_h,  -1,  1),   # top-left
        (card_x + card_w,  card_y + card_h,   1,  1),   # top-right
    ]

    for cx, cy, hd, vd in corners:
        # Horizontal arm (extends outward from the card edge)
        c.line(cx + hd * offset,
               cy,
               cx + hd * (offset + mark_len),
               cy)
        # Vertical arm
        c.line(cx,
               cy + vd * offset,
               cx,
               cy + vd * (offset + mark_len))

    c.restoreState()


def draw_placeholder(c: canvas.Canvas,
                     x: float, y: float,
                     w: float, h: float,
                     card_name: str) -> None:
    """
    Draw a light grey rectangle with the card name centred inside it.
    Used when a card image is unavailable.
    """
    c.saveState()

    # Grey fill
    c.setFillColorRGB(0.88, 0.88, 0.88)
    c.setStrokeColorRGB(0.6, 0.6, 0.6)
    c.rect(x, y, w, h, fill=1, stroke=1)

    # Card name label. Font scales down for smaller slots (e.g. tokens) so
    # the label still fits inside the placeholder rectangle.
    name_size = 8 if w >= CARD_W_MM * mm * 0.75 else 5
    sub_size  = name_size - 1
    c.setFillColorRGB(0.2, 0.2, 0.2)
    c.setFont("Helvetica-Bold", name_size)
    c.drawCentredString(x + w / 2, y + h / 2 + 4, card_name)
    c.setFont("Helvetica", sub_size)
    c.drawCentredString(x + w / 2, y + h / 2 - 6, "(image unavailable)")

    c.restoreState()


def draw_card_image(c: canvas.Canvas,
                    img_path: str,
                    card_x: float, card_y: float,
                    card_w: float, card_h: float,
                    card_w_px: int, card_h_px: int,
                    name: str) -> None:
    """
    Draw a single card image (or a placeholder if unavailable) at the exact
    card position/size in PDF points. The image is never scaled beyond the
    fixed 63mm x 88mm card dimensions.
    """
    if img_path and Path(img_path).exists():
        # Pre-process the image to the exact pixel size for this DPI.
        sized_path = prepare_image(img_path, card_w_px, card_h_px)
        # Draw image at exact card dimensions; no aspect-ratio scaling.
        c.drawImage(sized_path, card_x, card_y,
                    width=card_w, height=card_h,
                    preserveAspectRatio=False)
    else:
        # No image available — draw a labelled placeholder.
        draw_placeholder(c, card_x, card_y, card_w, card_h, name)


# ---------------------------------------------------------------------------
# PDF generation
# ---------------------------------------------------------------------------

def generate_pdf(card_slots: list,   # list of local image paths (or "")
                 card_names: list,   # parallel list of card names
                 args: argparse.Namespace,
                 output_path: str = None,
                 cols: int = None,
                 rows: int = None,
                 card_w_mm: float = CARD_W_MM,
                 card_h_mm: float = CARD_H_MM,
                 label: str = "Card") -> int:
    """
    Lay out all cards into a multi-page PDF and save it.

    By default this produces the normal deck sheet using the grid and card
    size from *args*.  Passing explicit *cols*/*rows*/*card_w_mm*/*card_h_mm*
    (as the token workflow does) renders a different sheet type — e.g. a
    6x6 grid of half-scale 31.5 x 44 mm tokens — without scaling logic
    changing anywhere else.

    *label* is used purely for the printed layout information ("Card" or
    "Token").

    Returns the total number of pages generated.
    """
    output_path = output_path or args.output
    cols        = cols if cols is not None else args.cols
    rows        = rows if rows is not None else args.rows

    # Select paper size
    page_size              = LETTER if args.paper == "letter" else A4
    page_w_pt, page_h_pt   = page_size

    layout = calculate_grid_layout(page_w_pt, page_h_pt,
                                   cols, rows, args.bleed,
                                   args.gutter, card_w_mm, card_h_mm)

    per_page = cols * rows

    # Print layout information for the user.
    print("\nLayout information:")
    print(f"  {label + ' Width':<17}: {card_w_mm:.2f} mm")
    print(f"  {label + ' Height':<17}: {card_h_mm:.2f} mm")
    print(f"  {'Gutter Size':<17}: {args.gutter:.2f} mm")
    print(f"  {'Rows':<17}: {rows}")
    print(f"  {'Columns':<17}: {cols}")
    if label == "Token":
        print(f"  {'Tokens Per Page':<17}: {per_page}")
    print(f"  {'Total Grid Width':<17}: {layout['grid_w_pt'] / mm:.2f} mm")
    print(f"  {'Grid Height':<17}: {layout['grid_h_pt'] / mm:.2f} mm")
    print(f"  {'Total Grid Height':<17}: "
          f"{(layout['grid_h_pt'] + layout['top_reserve_pt'] + layout['bottom_reserve_pt']) / mm:.2f}"
          f" mm (incl. crop mark reserves)")
    print(f"  {'Crop Mark Length':<17}: {CROP_MARK_LEN_MM:.2f} mm")
    print(f"  {'Top Margin':<17}: {layout['top_margin_pt'] / mm:.2f} mm")
    print(f"  {'Bottom Margin':<17}: {layout['bottom_margin_pt'] / mm:.2f} mm")

    # Pixel dimensions for Pillow resizing: (card_mm / 25.4 mm-per-inch) * dpi
    card_w_px = int(round(card_w_mm / 25.4 * args.dpi))
    card_h_px = int(round(card_h_mm / 25.4 * args.dpi))

    c = canvas.Canvas(output_path, pagesize=page_size)
    c.setTitle("MTG Proxy Sheets" if label == "Card" else "MTG Token Sheets")
    c.setAuthor("MTG Proxy Generator")

    cards_per_page = per_page
    total_cards    = len(card_slots)
    total_pages    = max(1, (total_cards + cards_per_page - 1) // cards_per_page)

    for page_idx in range(total_pages):
        slice_start = page_idx * cards_per_page
        page_slots  = list(card_slots[slice_start: slice_start + cards_per_page])
        page_names  = list(card_names[slice_start: slice_start + cards_per_page])

        # Pad the last page with empty slots so the loop is uniform.
        while len(page_slots) < cards_per_page:
            page_slots.append("")
            page_names.append("")

        for slot_idx, (img_path, name) in enumerate(zip(page_slots, page_names)):
            col = slot_idx % cols
            row = slot_idx // cols

            # In ReportLab y increases upward.  Row 0 is visually the TOP row,
            # so we subtract row offsets from the top of the grid.  Gutters
            # are added between cells (not before the first or after the last).
            cell_x = (layout["origin_x_pt"]
                      + col * (layout["cell_w_pt"] + layout["gutter_pt"]))
            cell_y = (layout["origin_y_pt"]
                      + (rows - 1 - row) * (layout["cell_h_pt"] + layout["gutter_pt"]))

            # Card position is inside the cell, offset by the bleed margin.
            card_x = cell_x + layout["bleed_pt"]
            card_y = cell_y + layout["bleed_pt"]
            cw     = layout["card_w_pt"]
            ch     = layout["card_h_pt"]

            draw_card_image(c, img_path, card_x, card_y, cw, ch,
                            card_w_px, card_h_px, name)

            # Draw crop marks at the card corners (outside the image area).
            if args.cropmarks and name:   # skip marks for truly empty slots
                draw_crop_marks(c, card_x, card_y, cw, ch)

        # Optional page number at the very bottom centre of the page.
        if args.pagenumbers:
            c.saveState()
            c.setFont(PAGE_NUM_FONT, PAGE_NUM_SIZE)
            c.setFillColorRGB(0.55, 0.55, 0.55)
            c.drawCentredString(
                page_w_pt / 2,
                4 * mm,   # 4 mm above the physical page bottom edge
                f"Page {page_idx + 1} of {total_pages}"
            )
            c.restoreState()

        c.showPage()   # finalise and start the next page

    c.save()
    return total_pages


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def fetch_all_images(entries: list, images_dir: str, kind: str = "card") -> dict:
    """
    Fetch every image needed for *entries* into *images_dir*, with caching
    and per-printing de-duplication.

    Double-faced cards expand into two printable slots (see fetch_card_faces).

    Returns a dict with:
        "slots"        – list of local image paths (or "" on failure)
        "names"        – parallel list of display names
        "downloaded"   – count of newly downloaded images
        "cached_hits"  – count of images served from cache/duplicates
        "failed_names" – list of names whose image could not be obtained
    """
    print(f"\nFetching {kind} images into '{images_dir}' ...")

    slots:        list = []   # image path (or "") per printable slot
    names:        list = []   # parallel display names for PDF placeholders
    downloaded    = 0
    cached_hits   = 0
    failed_names  = []

    # Track which unique printings we have already resolved so we only call
    # the API once per distinct (name, set, collector number) combination.
    # Each resolved value is the *list* of face results returned by
    # fetch_card_faces() (one element for normal cards, two for DFCs).
    resolved: dict = {}   # dedup key → list of face dicts

    for i, entry in enumerate(entries, 1):
        display = str(entry)
        if entry.set_code and entry.collector_number:
            display += f" ({entry.set_code}) #{entry.collector_number}"
        print(f"  [{i:>3}/{len(entries)}] {display}", end=" ... ", flush=True)

        dedup_key = (entry.name, entry.set_code, entry.collector_number,
                     entry.foil, entry.is_token)

        if dedup_key in resolved:
            # Duplicate: reuse the already-fetched face(s).
            faces  = resolved[dedup_key]
            status = "cached (duplicate)"
            cached_hits += len(faces)
        else:
            # First occurrence: respect rate limit, then fetch.
            if resolved:   # skip delay before the very first request
                time.sleep(REQUEST_DELAY_S)

            faces = fetch_card_faces(entry, images_dir)
            resolved[dedup_key] = faces

            failures     = [f for f in faces if not f["path"]]
            cached_faces = [f for f in faces if f["path"] and f.get("was_cached")]
            new_faces    = [f for f in faces if f["path"] and not f.get("was_cached")]

            for f in failures:
                failed_names.append(f["display_name"])
            cached_hits += len(cached_faces)
            downloaded  += len(new_faces)

            if failures:
                status = "FAILED" if len(failures) == len(faces) else "PARTIAL FAILURE"
            elif not new_faces:
                status = "cached (on disk)"
            elif len(faces) > 1:
                status = f"downloaded ({len(new_faces)}/{len(faces)} faces)"
            else:
                status = "downloaded"

        for face in faces:
            slots.append(face["path"])
            names.append(face["display_name"])
        print(status)

    print(f"\n  Downloaded : {downloaded}")
    print(f"  From cache : {cached_hits}")
    print(f"  Failed     : {len(failed_names)}")
    if failed_names:
        print(f"  Failed {kind}s:")
        for fn in failed_names:
            print(f"    - {fn}")

    return {
        "slots":        slots,
        "names":        names,
        "downloaded":   downloaded,
        "cached_hits":  cached_hits,
        "failed_names": failed_names,
    }


def print_summary(title: str, fetched: dict, pages: int, output_path: str) -> None:
    """Print the end-of-run summary block for one generated sheet."""
    output_abs = str(Path(output_path).resolve())
    print()
    print("=" * 58)
    print(f"  {title}")
    print("=" * 58)
    print(f"  Cards processed  : {len(fetched['names'])}")
    print(f"  Images downloaded: {fetched['downloaded']}")
    print(f"  From disk cache  : {fetched['cached_hits']}")
    print(f"  Failed cards     : {len(fetched['failed_names'])}")
    print(f"  Pages generated  : {pages}")
    print(f"  Output file      : {output_abs}")
    print("=" * 58)


def build_deck_sheet(args: argparse.Namespace) -> None:
    """Load the decklist, fetch its images, and write the normal-size PDF."""
    print(f"Loading decklist from '{args.input}' ...")
    card_entries = load_decklist(args.input)
    print(f"  {len(card_entries)} card slot(s) loaded (duplicates preserved).")

    fetched = fetch_all_images(card_entries, args.images_dir, kind="card")

    print(f"\nGenerating '{args.output}' ...")
    pages = generate_pdf(fetched["slots"], fetched["names"], args,
                         output_path=args.output,
                         cols=args.cols, rows=args.rows,
                         card_w_mm=CARD_W_MM, card_h_mm=CARD_H_MM,
                         label="Card")

    print_summary("DECK SUMMARY", fetched, pages, args.output)


def build_token_sheet(args: argparse.Namespace) -> None:
    """
    Load tokens.txt (if present), fetch token images into images/tokens/,
    and write a separate half-scale token PDF.

    Tokens are printed at TOKEN_W_MM x TOKEN_H_MM (31.5 x 44 mm) in a denser
    6x6 grid, keeping the same gutter spacing as the deck sheet.
    """
    print(f"\nLoading token list from '{args.token_input}' ...")
    token_entries = load_tokenlist(args.token_input)

    if not token_entries:
        print(f"  No tokens found in '{args.token_input}' "
              f"(missing or empty) - skipping token PDF.")
        return

    print(f"  {len(token_entries)} token slot(s) loaded (duplicates preserved).")

    fetched = fetch_all_images(token_entries, args.token_images_dir, kind="token")

    print(f"\nGenerating '{args.token_output}' ...")
    pages = generate_pdf(fetched["slots"], fetched["names"], args,
                         output_path=args.token_output,
                         cols=args.token_cols, rows=args.token_rows,
                         card_w_mm=TOKEN_W_MM, card_h_mm=TOKEN_H_MM,
                         label="Token")

    print_summary("TOKEN SUMMARY", fetched, pages, args.token_output)


def main() -> None:
    parser = build_parser()
    args   = parser.parse_args()

    # Sheet selection:
    #   (no flag)  → deck PDF only        (existing behaviour, unchanged)
    #   --tokens   → token PDF only
    #   --all      → both deck and token PDFs
    want_deck   = args.all_sheets or not args.tokens
    want_tokens = args.all_sheets or args.tokens

    if want_deck:
        build_deck_sheet(args)

    if want_tokens:
        build_token_sheet(args)


if __name__ == "__main__":
    main()
