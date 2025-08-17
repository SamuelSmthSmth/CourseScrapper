import os
import re
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:
    import requests  # type: ignore
except Exception:  # pragma: no cover
    requests = None  # fallback to urllib

from urllib.parse import urlencode
from urllib.request import urlopen

try:
    # BeautifulSoup greatly simplifies scraping; if unavailable we will fall back to basic regex/heuristics
    from bs4 import BeautifulSoup  # type: ignore
except Exception:
    BeautifulSoup = None  # type: ignore

ROOT = Path(__file__).parent
HTM_DIR = ROOT / "htm"
DOWN_DIR = ROOT / "htm_downloaded"
DATA_DIR = ROOT / "data"
TEMPLATE_PATH = ROOT / "template.json"

# User-editable: list of module codes to download and scrape
MODULE_CODES: List[str] = [
    # Add your module codes here, e.g., "MTH2003", "MTH2008"
]

# Optionally set target entry year as a 4-digit number in page heading like "- 2025 entry"
ENTRY_YEAR_HINT: Optional[int] = 2025

# Exeter module URL patterns to try. We'll try them in order until one returns 200.
# Note: we format placeholders directly; do NOT pre-urlencode placeholders, or they will be saved as %7Bcode%7D.
URL_PATTERNS = [
    # Preferred: explicit academic year (single year) and sys=1
    "https://www.exeter.ac.uk/study/studyinformation/modules/info/?moduleCode={code}&ay={ay}&sys=1",
    # Fallback: sys=1 only
    "https://www.exeter.ac.uk/study/studyinformation/modules/info/?moduleCode={code}&sys=1",
    # Fallback: academic year range with sys=1
    "https://www.exeter.ac.uk/study/studyinformation/modules/info/?moduleCode={code}&ay={ay_range}&sys=1",
    # Additional fallbacks for sys=0 (some modules/pages only respond with sys=0)
    "https://www.exeter.ac.uk/study/studyinformation/modules/info/?moduleCode={code}&ay={ay}&sys=0",
    "https://www.exeter.ac.uk/study/studyinformation/modules/info/?moduleCode={code}&sys=0",
    "https://www.exeter.ac.uk/study/studyinformation/modules/info/?moduleCode={code}&ay={ay_range}&sys=0",
    # Last resort: bare module code param
    "https://www.exeter.ac.uk/study/studyinformation/modules/info/?moduleCode={code}",
]


def _fetch(url: str, timeout: int = 20) -> Tuple[int, str]:
    try:
        if requests is not None:
            resp = requests.get(url, timeout=timeout, headers={
                "User-Agent": "Mozilla/5.0 (compatible; CourseScrapper/1.0)"
            })
            return resp.status_code, resp.text
        else:
            with urlopen(url, timeout=timeout) as f:
                text = f.read().decode("utf-8", errors="ignore")
                return 200, text
    except Exception as e:  # pragma: no cover
        return 0, str(e)


def _soup(html: str):
    if BeautifulSoup is None:
        return None
    return BeautifulSoup(html, "html.parser")


def _text(el) -> str:
    if el is None:
        return ""
    # Soup or string
    try:
        return re.sub(r"\s+", " ", el.get_text(" ").strip())
    except Exception:
        return str(el)


def parse_module_html(html: str) -> Dict:
    """Parse a single module HTML into a structured dict with robust fallbacks.
    Works best with BeautifulSoup; falls back to regex where possible.
    """
    result: Dict[str, Optional[str]] = {
        "module_title": None,
        "module_code": None,
        "credit_value": None,
        "ects_value": None,
        "duration_term": None,
        "duration_weeks": None,
        "students_anticipated": None,
        "entry_year": None,
        "module_convener": None,
        "description": None,
        "prerequisites": None,
        "aims": None,
        "ilos": None,
        "source": None,
    }

    soup = _soup(html)

    if soup:
        # h1 usually has "<Title> - 2025 entry"
        h1 = soup.find("h1")
        h1_text = _text(h1)
        if h1_text:
            result["entry_year"] = next((m.group(1) for m in [re.search(r"(20\d{2})\s*entry", h1_text, re.I)] if m), None)
            # Title is before the hyphen usually
            if " - " in h1_text:
                result["module_title"] = h1_text.split(" - ", 1)[0].strip()

        # Key tables labelled headertable
        for tbl in soup.select("table.headertable"):
            cells = [
                _text(td) for row in tbl.select("tr") for td in row.find_all(["th", "td"], recursive=False)
            ]
            # Scan pairs of label -> value
            for i in range(0, len(cells) - 1, 2):
                label = cells[i].strip().upper()
                value = cells[i + 1].strip()
                if not label or not value:
                    continue
                if label == "MODULE TITLE":
                    result["module_title"] = value
                elif label == "MODULE CODE":
                    result["module_code"] = value
                elif label == "CREDIT VALUE":
                    result["credit_value"] = value
                elif label == "ECTS VALUE":
                    result["ects_value"] = value
                elif label.startswith("DURATION: TERM") or label == "DURATION: TERM":
                    # There can be a row instead for term; handle separate below
                    pass
                elif label == "DURATION: WEEKS" or label.startswith("DURATION: WEEKS"):
                    result["duration_weeks"] = value
                elif "Number of Students Taking Module" in label:
                    result["students_anticipated"] = value
                elif label == "MODULE CONVENER":
                    result["module_convener"] = value

            # Also handle a table with Terms marked 1/2/3
            rows = tbl.select("tr")
            if rows:
                header_cells = [c.get_text(strip=True).upper() for c in rows[0].find_all(["th", "td"], recursive=False)]
                if any("DURATION: TERM" in h for h in header_cells):
                    # Subsequent row should have weeks for each term.
                    if len(rows) > 1:
                        term_row = rows[1]
                        term_vals = [c.get_text(strip=True) for c in term_row.find_all("td", recursive=False)]
                        # Usually format: [weeks_term1, weeks_term2, weeks_term3]
                        if term_vals:
                            result["duration_term"] = ",".join(term_vals)

        # Description section
        for heading in soup.select(".preview_heading"):
            htxt = _text(heading).upper()
            section = heading.find_next_sibling(class_="preview_text_holder")
            if not section:
                # Sometimes text is next div
                section = heading.find_next_sibling()
            if "DESCRIPTION" in htxt and section is not None and result["description"] is None:
                result["description"] = _text(section)
                # Prerequisites often included inside description as a bold prefix
                m = re.search(r"Prerequisite modules?:\s*(.+?)\.?\s*(AIMS|INTENDED|$)", result["description"], re.I | re.S)
                if m:
                    result["prerequisites"] = re.sub(r"\s+", " ", m.group(1)).strip()
            elif htxt.startswith("AIMS") and section is not None and result["aims"] is None:
                result["aims"] = _text(section)
            elif "INTENDED LEARNING OUTCOMES" in htxt and section is not None and result["ilos"] is None:
                result["ilos"] = _text(section)

        # Try a footer summary table that often repeats credit/ECTS
        if result["ects_value"] is None or result["credit_value"] is None:
            for th in soup.find_all("th"):
                t = _text(th).upper()
                if t == "ECTS VALUE" and not result["ects_value"]:
                    td = th.find_next("td")
                    result["ects_value"] = _text(td)
                if t == "CREDIT VALUE" and not result["credit_value"]:
                    td = th.find_next("td")
                    result["credit_value"] = _text(td)

        # If module code missing, try locating by pattern in the page
        if not result["module_code"]:
            m = re.search(r"\b([A-Z]{3}\d{4})\b", html)
            if m:
                result["module_code"] = m.group(1)

    else:
        # Fallback parsing with regex (limited)
        def rex(label: str) -> Optional[str]:
            m = re.search(fr"{label}\s*</th>\s*<td[^>]*>(.*?)</td>", html, flags=re.I | re.S)
            return re.sub(r"<[^>]+>", "", m.group(1)).strip() if m else None

        result["module_title"] = rex("MODULE TITLE")
        result["module_code"] = rex("MODULE CODE")
        result["credit_value"] = rex("CREDIT VALUE")
        result["ects_value"] = rex("ECTS VALUE")
        # Year from h1
        m_h1 = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.I | re.S)
        if m_h1:
            h1 = re.sub(r"<[^>]+>", " ", m_h1.group(1))
            m_year = re.search(r"(20\d{2})\s*entry", h1, re.I)
            result["entry_year"] = m_year.group(1) if m_year else None
            if " - " in h1:
                result["module_title"] = h1.split(" - ", 1)[0].strip()
        # Prerequisites within description
        m_pre = re.search(r"Prerequisite modules?:\s*(.+?)\.", html, re.I | re.S)
        if m_pre:
            result["prerequisites"] = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m_pre.group(1))).strip()

    # Normalize types where possible
    def to_int(s: Optional[str]) -> Optional[int]:
        if s is None:
            return None
        m = re.search(r"\d+", str(s))
        try:
            return int(m.group(0)) if m else None
        except Exception:
            return None

    def to_float(s: Optional[str]) -> Optional[float]:
        if s is None:
            return None
        m = re.search(r"\d+(?:[\.,]\d+)?", str(s))
        if not m:
            return None
        val = m.group(0).replace(",", ".")
        try:
            return float(val)
        except Exception:
            return None

    result["credit_value"] = to_int(result["credit_value"])  # type: ignore
    result["ects_value"] = to_float(result["ects_value"])  # type: ignore
    result["students_anticipated"] = to_int(result["students_anticipated"])  # type: ignore
    result["entry_year"] = to_int(result["entry_year"])  # type: ignore

    return result


def analyze_local_htm_files(htm_dir: Path = HTM_DIR) -> Dict:
    """Analyze local HTML files to infer a template of labels, selectors, and fields to extract."""
    template: Dict = {
        "fields": {
            "module_title": {"label_variants": ["MODULE TITLE", "<h1> before -"], "css_hints": ["table.headertable th", "h1"]},
            "module_code": {"label_variants": ["MODULE CODE"], "css_hints": ["table.headertable th"]},
            "credit_value": {"label_variants": ["CREDIT VALUE"], "css_hints": ["table.headertable th", "th:contains('CREDIT VALUE')+td"]},
            "ects_value": {"label_variants": ["ECTS VALUE"], "css_hints": ["table.headertable th"]},
            "duration_term": {"label_variants": ["DURATION: TERM"], "css_hints": ["table.headertable tr"]},
            "duration_weeks": {"label_variants": ["DURATION: WEEKS"], "css_hints": ["table.headertable tr"]},
            "students_anticipated": {"label_variants": ["Number of Students Taking Module"], "css_hints": ["table.headertable tr"]},
            "module_convener": {"label_variants": ["MODULE CONVENER"], "css_hints": ["table.headertable th"]},
            "entry_year": {"label_variants": ["- YYYY entry in h1"], "css_hints": ["h1"]},
            "description": {"label_variants": ["DESCRIPTION - summary of the module content"], "css_hints": [".preview_heading + .preview_text_holder"]},
            "prerequisites": {"label_variants": ["Prerequisite modules:"], "css_hints": [".preview_text_holder strong"]},
            "aims": {"label_variants": ["AIMS - intentions of the module"], "css_hints": [".preview_heading + .preview_text_holder"]},
            "ilos": {"label_variants": ["INTENDED LEARNING OUTCOMES"], "css_hints": [".preview_heading + .preview_text_holder"]},
        },
        "notes": [
            "Fields appear in <table class='headertable'> with TH label followed by TD value.",
            "Entry year is typically in <h1> text as '- YYYY entry'.",
            "Prerequisites may be embedded as bold text within the DESCRIPTION section.",
            "Duration terms may appear as a header row 'DURATION: TERM' with week counts in the next row.",
        ]
    }

    # Also show which fields were actually present across local files
    seen_counts: Dict[str, int] = {k: 0 for k in template["fields"].keys()}
    samples: List[Dict] = []

    for file in sorted(htm_dir.glob("*.htm")):
        try:
            html = file.read_text(encoding="utf-8", errors="ignore")
            parsed = parse_module_html(html)
            parsed["source"] = str(file)
            samples.append(parsed)
            for k, v in parsed.items():
                if k in seen_counts and v:
                    seen_counts[k] += 1
        except Exception as e:  # pragma: no cover
            print(f"Warn: failed to parse {file}: {e}")

    template["presence_counts"] = seen_counts
    template["sample_extracts"] = samples
    return template


def save_json(obj: Dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def construct_urls_for_code(code: str, entry_year_hint: Optional[int]) -> List[str]:
    urls: List[str] = []
    ay_year: Optional[str] = None
    ay_range: Optional[str] = None
    if entry_year_hint:
        # Single-year (e.g., 2025) and academic year range (e.g., 2025/26)
        ay_year = str(entry_year_hint)
        ay_range = f"{entry_year_hint}/{str((entry_year_hint + 1) % 100).zfill(2)}"
    for pattern in URL_PATTERNS:
        # Skip patterns that require placeholders we don't have
        if "{ay}" in pattern and not ay_year:
            continue
        if "{ay_range}" in pattern and not ay_range:
            continue
        url = pattern.format(code=code, ay=ay_year or "", ay_range=ay_range or "")
        urls.append(url)
    return urls


def find_local_htm_for_code(code: str, htm_dir: Path = HTM_DIR) -> Optional[Path]:
    """Return a local .htm file from htm/ that corresponds to the given code, if any.
    Heuristics:
    - Prefer files whose filename starts with the code (e.g., "MTH2003 ... .htm").
    - Otherwise, look for any .htm filename containing the code.
    - As a last resort, parse .htm files and match by detected module_code.
    """
    code_u = code.upper()
    try:
        # Prefer filenames that start with the code
        for p in sorted(htm_dir.glob("*.htm")):
            name_u = p.name.upper()
            if name_u.startswith(code_u):
                return p
        # Any filename that contains the code token
        for p in sorted(htm_dir.glob("*.htm")):
            name_u = p.name.upper()
            if code_u in name_u:
                return p
        # Parse to confirm if needed
        for p in sorted(htm_dir.glob("*.htm")):
            try:
                html = p.read_text(encoding="utf-8", errors="ignore")
                parsed = parse_module_html(html)
                if (parsed.get("module_code") or "").upper() == code_u:
                    return p
            except Exception:
                continue
    except Exception:
        pass
    return None


def _looks_like_module_page(text: str, code: str) -> bool:
    try:
        u = text.upper()
        code_u = str(code).upper()
        if code_u not in u:
            return False
        # Require some structural hints too
        if ("MODULE CODE" in u) or ("HEADERTABLE" in u) or ("PREVIEW_HEADING" in u):
            return True
        return False
    except Exception:
        return False


def download_module_pages(codes: List[str], out_dir: Path = DOWN_DIR, entry_year_hint: Optional[int] = ENTRY_YEAR_HINT) -> Dict[str, Optional[Path]]:
    results: Dict[str, Optional[Path]] = {}
    out_dir.mkdir(parents=True, exist_ok=True)
    for code in codes:
        success = False
        content = None
        tried: List[str] = []
        for url in construct_urls_for_code(code, entry_year_hint):
            tried.append(url)
            status, text = _fetch(url)
            if status == 200 and _looks_like_module_page(text, code):
                content = text
                success = True
                break
        if success and content:
            path = out_dir / f"{code}.htm"
            path.write_text(content, encoding="utf-8", errors="ignore")
            results[code] = path
        else:
            print(f"Warn: failed to download {code}. Tried: {tried}")
            results[code] = None
    return results


def scrape_files_to_json(files: List[Path], out_dir: Path = DATA_DIR) -> List[Path]:
    out_paths: List[Path] = []
    for file in files:
        try:
            html = file.read_text(encoding="utf-8", errors="ignore")
            data = parse_module_html(html)
            data["source"] = str(file)
            code = data.get("module_code") or file.stem
            out_path = out_dir / f"{code}.json"
            save_json(data, out_path)
            out_paths.append(out_path)
        except Exception as e:  # pragma: no cover
            print(f"Warn: failed to scrape {file}: {e}")
    return out_paths


def clear_download_dir(dir_path: Path = DOWN_DIR) -> None:
    """Remove all files and subdirectories inside the download directory.
    Leaves the directory itself in place. Best-effort with error handling.
    """
    try:
        if not dir_path.exists():
            return
        for p in dir_path.iterdir():
            try:
                if p.is_file() or p.is_symlink():
                    try:
                        p.unlink()
                    except FileNotFoundError:
                        pass
                else:
                    import shutil
                    shutil.rmtree(p, ignore_errors=True)
            except Exception as e:  # pragma: no cover
                print(f"Warn: could not remove {p}: {e}")
    except Exception as e:  # pragma: no cover
        print(f"Warn: failed to clear download folder {dir_path}: {e}")


def clear_data_dir(dir_path: Path = DATA_DIR) -> None:
    """Remove all files and subdirectories inside the data directory.
    Leaves the directory itself in place. Best-effort with error handling.
    """
    try:
        if not dir_path.exists():
            return
        for p in dir_path.iterdir():
            try:
                if p.is_file() or p.is_symlink():
                    try:
                        p.unlink()
                    except FileNotFoundError:
                        pass
                else:
                    import shutil
                    shutil.rmtree(p, ignore_errors=True)
            except Exception as e:  # pragma: no cover
                print(f"Warn: could not remove {p}: {e}")
    except Exception as e:  # pragma: no cover
        print(f"Warn: failed to clear data folder {dir_path}: {e}")


def read_module_codes_from_file(file_path: Path = ROOT / "module_list.txt") -> List[str]:
    """Read module codes from a text file. Supports commas and whitespace separators.
    Returns an ordered, deduplicated, uppercased list. Missing/empty file returns [].
    """
    try:
        if not file_path.exists():
            return []
        text = file_path.read_text(encoding="utf-8", errors="ignore")
        # Split on commas or any whitespace
        raw_tokens = re.split(r"[\s,]+", text)
        # Preserve order and remove empties/dupes
        seen = set()
        out: List[str] = []
        for tok in raw_tokens:
            tok = tok.strip()
            if not tok:
                continue
            up = tok.upper()
            if up not in seen:
                seen.add(up)
                out.append(up)
        return out
    except Exception:
        return []


def main(argv: List[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Download and scrape University of Exeter module pages to JSON, and generate a template from local HTML files.")
    parser.add_argument("--analyze-local", action="store_true", help="Analyze local htm/*.htm files and write template.json with sample extracts.")
    parser.add_argument("--download", action="store_true", help="Download module pages for codes in the script's MODULE_CODES list.")
    parser.add_argument("--scrape-local", action="store_true", help="Scrape local htm/*.htm files to data/*.json.")
    parser.add_argument("--scrape-downloaded", action="store_true", help="Scrape downloaded pages (htm_downloaded/*.htm) to data/*.json.")
    parser.add_argument("--codes", nargs="*", help="Override module codes to download/scrape (space-separated)")

    args = parser.parse_args(argv)

    # Clear outputs at program start
    try:
        clear_download_dir(DOWN_DIR)
    except Exception:
        pass
    try:
        clear_data_dir(DATA_DIR)
    except Exception:
        pass

    # Determine module codes preference: --codes > module_list file(s) > MODULE_CODES
    # Prefer module_list.txt, then module list.txt, then legacy "module list"
    file_codes: List[str] = []
    for candidate in [ROOT / "module_list.txt", ROOT / "module list.txt", ROOT / "module list"]:
        if not file_codes:
            file_codes = read_module_codes_from_file(candidate)
    source_codes = args.codes if args.codes else (file_codes if file_codes else MODULE_CODES)
    codes = [str(c).strip().upper() for c in source_codes if str(c).strip()]

    did_any = False

    if args.analyze_local:
        tmpl = analyze_local_htm_files(HTM_DIR)
        save_json(tmpl, TEMPLATE_PATH)
        print(f"Wrote template: {TEMPLATE_PATH}")
        did_any = True

    if args.download:
        if not codes:
            print("No module codes provided. Add to MODULE_CODES list or pass via --codes.")
        else:
            # Skip downloading codes that already have a local .htm in htm/
            codes_to_download = []
            for c in codes:
                local = find_local_htm_for_code(c, HTM_DIR)
                if local is not None:
                    print(f"{c}: found local file in htm/ -> {local}, skipping download")
                else:
                    codes_to_download.append(c)
            if codes_to_download:
                results = download_module_pages(codes_to_download, DOWN_DIR, ENTRY_YEAR_HINT)
                for c, p in results.items():
                    print(f"{c}: {'OK -> ' + str(p) if p else 'FAILED'}")
            else:
                print("All requested codes already have local .htm files; nothing to download.")
        did_any = True

    files_to_scrape: List[Path] = []
    if args.scrape_local:
        files_to_scrape.extend(sorted(HTM_DIR.glob("*.htm")))
        did_any = True
    if args.scrape_downloaded:
        files_to_scrape.extend(sorted(DOWN_DIR.glob("*.htm")))
        did_any = True

    if files_to_scrape:
        out_paths = scrape_files_to_json(files_to_scrape, DATA_DIR)
        for p in out_paths:
            print(f"Wrote {p}")

    if not did_any:
        # Default behavior: use local htm files if present, otherwise download missing ones.
        if not codes:
            print("No module codes provided. Add to MODULE_CODES list or pass via --codes.")
            return 0
        local_files: List[Path] = []
        missing_codes: List[str] = []
        for c in codes:
            local = find_local_htm_for_code(c, HTM_DIR)
            if local is not None:
                print(f"{c}: found local file in htm/ -> {local}, will use it")
                local_files.append(local)
            else:
                missing_codes.append(c)
        downloaded_files: List[Path] = []
        if missing_codes:
            results = download_module_pages(missing_codes, DOWN_DIR, ENTRY_YEAR_HINT)
            downloaded_files = [p for p in results.values() if p is not None]
        files_to_use = local_files + downloaded_files
        if not files_to_use:
            print("No pages to process. You can add local files to htm/ or provide codes to download.")
            return 0
        out_paths = scrape_files_to_json(files_to_use, DATA_DIR)
        for p in out_paths:
            print(f"Wrote {p}")
        # Generate a template from whichever source we used
        try:
            template_source = DOWN_DIR if downloaded_files else HTM_DIR
            tmpl_samples = analyze_local_htm_files(template_source)
            save_json(tmpl_samples, TEMPLATE_PATH)
            print(f"Wrote template: {TEMPLATE_PATH}")
        except Exception:
            pass

    return 0


if __name__ == "__main__":
    code = main(sys.argv[1:])
    raise SystemExit(code)
