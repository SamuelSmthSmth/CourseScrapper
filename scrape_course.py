import sys
import re
import argparse
from pathlib import Path
from urllib.parse import urljoin
from typing import List, Set, Tuple, Optional

# Reuse the existing scraping logic from scrape_modules
from scrape_modules import (
    _fetch,
    download_module_pages,
    scrape_files_to_json,
    clear_download_dir,
    clear_data_dir,
    ENTRY_YEAR_HINT,
    find_local_htm_for_code,
)


def extract_module_codes_from_html(html: str) -> List[str]:
    """Extract potential module codes from a course page HTML.
    - Codes in visible text (e.g., MTH2003, ECMM2001)
    - Codes in links as query params (e.g., moduleCode=MTH2003)
    Order-preserving de-duplication.
    """
    # Match 3- or 4-letter prefixes followed by 4 digits, case-insensitive
    text_codes = re.findall(r"\b([A-Za-z]{3,4}\d{4})\b", html, flags=re.I)
    link_codes = re.findall(r"moduleCode=([A-Za-z]{3,4}\d{4})", html, flags=re.I)
    codes = text_codes + link_codes
    seen: Set[str] = set()
    out: List[str] = []
    for c in codes:
        cu = c.upper()
        if cu not in seen:
            seen.add(cu)
            out.append(cu)
    return out




def process_course_url(url: str, entry_year_hint: Optional[int] = ENTRY_YEAR_HINT) -> List[str]:
    # Support local file paths and file:// URLs for offline use
    html: str = ""
    status: int = 200
    try:
        ul = url.lower()
        if ul.startswith("file://"):
            path = Path(url[7:])
            html = path.read_text(encoding="utf-8", errors="ignore")
        elif "://" not in url and Path(url).exists():
            path = Path(url)
            html = path.read_text(encoding="utf-8", errors="ignore")
        else:
            status, html = _fetch(url)
    except Exception as e:
        status = 0
        html = ""

    if status != 200 or not html:
        print(f"Warn: failed to fetch course page ({status}): {url}")
        return []

    # First pass: extract codes from the course page HTML
    codes = extract_module_codes_from_html(html)

    # Shallow crawl: follow related module listing pages to discover more codes
    try:
        hrefs = re.findall(r"href=['\"]([^'\"]+)['\"]", html, flags=re.I)
    except Exception:
        hrefs = []
    extra_codes: List[str] = []

    to_visit: List[str] = []
    for h in hrefs:
        hl = h.lower().strip()
        if not ("studyinformation/modules" in hl or "module" in hl or "modules" in hl):
            continue
        if hl.startswith("javascript:") or hl.startswith("#"):
            continue
        if "info/?" in hl and "modulecode=" in hl:
            # Direct module info links already covered by regex extraction
            continue
        try:
            abs_link = urljoin(url, h)
        except Exception:
            continue
        if abs_link.startswith("http://") or abs_link.startswith("https://"):
            to_visit.append(abs_link)

    seen_links = set()
    for link in to_visit:
        if link in seen_links:
            continue
        seen_links.add(link)
        status2, html2 = _fetch(link)
        if status2 == 200 and html2:
            extra_codes.extend(extract_module_codes_from_html(html2))

    # Merge codes preserving order
    seen: Set[str] = set()
    merged: List[str] = []
    for c in codes + extra_codes:
        cu = c.upper()
        if cu not in seen:
            seen.add(cu)
            merged.append(cu)
    codes = merged

    if not codes:
        print(f"No module codes found on course page: {url}")
        return []

    # Download module pages first, then reuse the same scraping logic as scrape_modules.py
    results = download_module_pages(codes, entry_year_hint=entry_year_hint)
    files = [p for p in results.values() if p is not None]

    # Fallback: if downloads failed, try local htm files under htm/
    if not files:
        local_files = []
        for c in codes:
            try:
                p = find_local_htm_for_code(c)
                if p is not None:
                    local_files.append(p)
            except Exception:
                continue
        if local_files:
            out_paths = scrape_files_to_json(local_files)
            written = [str(p) for p in out_paths]
            for p in written:
                print(f"Wrote {p}")
            return written
        print(f"No module pages downloaded for course: {url}")
        return []

    out_paths = scrape_files_to_json(files)
    written = [str(p) for p in out_paths]
    for p in written:
        print(f"Wrote {p}")
    return written


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description="Scrape module JSONs from a University of Exeter course page URL.")
    parser.add_argument("urls", nargs="+", help="One or more course page URLs (e.g., https://www.exeter.ac.uk/study/undergraduate/courses/mathematics/mathsmm/)")
    parser.add_argument("--year", type=int, default=ENTRY_YEAR_HINT, help="Entry year hint to use when building module URLs (default: script setting)")
    args = parser.parse_args(argv)

    # Clear outputs at program start for a fresh run
    try:
        clear_download_dir()
    except Exception:
        pass
    try:
        clear_data_dir()
    except Exception:
        pass

    total_written = 0
    for url in args.urls:
        written = process_course_url(url, args.year)
        total_written += len(written)

    if total_written == 0:
        print("No JSON files were written.")
    else:
        print(f"Done. Wrote {total_written} JSON file(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
