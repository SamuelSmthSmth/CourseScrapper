# CourseScrapper

A utility to analyze University of Exeter module HTML pages, generate a scraping template, optionally download module pages by module code, and export parsed information to JSON files.

## Requirements
- Python 3.9+
- Optional: `requests` and `beautifulsoup4` (the script will try to work without them using standard library fallbacks, but installation is recommended)

Install optional packages:

```
pip install requests beautifulsoup4
```

## Files
- `htm/` — place any locally saved module pages here (two samples provided for MTH2003 and MTH2008).
- `scrape_modules.py` — main script.
- `template.json` — generated template describing fields and hints.
- `data/` — output JSON files.
- `htm_downloaded/` — downloaded HTML pages for a list of module codes.

## Usage
Run from the repository root:

- Default: use any existing `.htm` files under `htm/` for the requested codes; for codes without a local file, download them to `htm_downloaded/`, then scrape all to JSON. Also writes a `template.json` inferred from the files used:
```
python scrape_modules.py
```
This will skip downloading modules that already have a local copy under `htm/`, download missing ones to `htm_downloaded/`, and write JSON files under `data/` (names depend on detected codes).

### Using a module list file
You can provide module codes via a plain text file named:

- module_list.txt (recommended)
- Location: project root (same folder as `scrape_modules.py`)

Compatibility: the script will also look for `module list.txt` and the legacy `module list` (no extension) if `module_list.txt` is not found.

Format:
- Codes can be separated by newlines, spaces, or commas. Examples:
  - `MTH2003 MTH2008`
  - `MTH2003, MTH2008`
  - One code per line

Precedence when determining module codes:
1. `--codes` command-line argument (highest)
2. The module list file at the project root (`module_list.txt` preferred)
3. The `MODULE_CODES` list at the top of `scrape_modules.py` (default)

Note on cleanup: when the script starts, it automatically clears the `htm_downloaded/` and `data/` folders, so outputs from previous runs are removed at launch.

- Explicitly analyze local files only:
```
python scrape_modules.py --analyze-local
```

- Scrape local files only:
```
python scrape_modules.py --scrape-local
```

- Download module pages by code and then scrape them:
```
python scrape_modules.py --download --codes MTH2003 MTH2008 --scrape-downloaded
```
Note: the downloader will skip any codes that already have a local `.htm` under `htm/`.
If you omit `--codes`, you can edit the `MODULE_CODES` list near the top of `scrape_modules.py`.

## What gets extracted
The script attempts to extract the following fields (with fallbacks):
- module_title
- module_code
- credit_value
- ects_value
- duration_term (weeks per term as "w1,w2,w3")
- duration_weeks
- students_anticipated
- entry_year (from page heading)
- module_convener
- description
- prerequisites (looked for in description text as "Prerequisite modules:")
- aims
- ilos (intended learning outcomes)

The `template.json` includes field label variants and CSS selector hints inferred from the local files, plus sample extracts so you can verify how the parser sees each file.

## Testing
A minimal test runner is included. It parses the sample HTML files in `htm/`, writes JSON to a separate `data_test/` directory, and compares key fields against the reference JSONs in `data/`.

Run tests from the repository root (PowerShell):
```
python -m tests.test_scrape
```
Exit code is non-zero on failure.

## Notes
- The University may change page structures and parameters. The downloader tries a couple of URL patterns using `moduleCode` and an optional academic year derived from the `ENTRY_YEAR_HINT`. You may need to adjust `URL_PATTERNS` in the script if pages move.
- Network access may fail or be blocked; the script prints warnings and continues.
- If `beautifulsoup4` is not installed, the script falls back to simpler parsing and may be less accurate.


## Scrape modules from a course page URL
Use `scrape_course.py` to read a University of Exeter course page and export JSON files for each module listed on that page.

Examples:
```
python scrape_course.py "https://www.exeter.ac.uk/study/undergraduate/courses/mathematics/mathsmm/"
python scrape_course.py "https://www.exeter.ac.uk/study/undergraduate/courses/engineering/engineering/"
```

Multiple URLs in one run:
```
python scrape_course.py "https://www.exeter.ac.uk/study/undergraduate/courses/mathematics/mathsmm/" "https://www.exeter.ac.uk/study/undergraduate/courses/engineering/engineering/"
```

Year hint:
```
python scrape_course.py --year 2025 "https://www.exeter.ac.uk/study/undergraduate/courses/mathematics/mathsmm/"
```
- `--year` overrides the entry year hint used to build module page URLs (defaults to `ENTRY_YEAR_HINT` from `scrape_modules.py`).
- The script clears `htm_downloaded/` and `data/` at start of each run and writes outputs to `data/{CODE}.json`.
