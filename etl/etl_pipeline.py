import pandas as pd
import pdfplumber
import requests
from bs4 import BeautifulSoup
from datetime import datetime
import re
from typing import Optional, Tuple, Dict, Any, List
import io
import base64
from PIL import Image
try:
    import pytesseract
except Exception:
    pytesseract = None

# ---------- Utility ----------
def _extract_numbers(text: str) -> List[int]:
    if not text:
        return []
    nums = re.findall(r"\d[\d,]*", text)
    return [int(n.replace(",", "")) for n in nums]

def clean_fine_value(fine_text: str) -> Optional[int]:
    """Extract numeric fine value when a single number is present."""
    nums = _extract_numbers(fine_text)
    return nums[0] if len(nums) == 1 else None


# ---------- PDF Extract ----------
def extract_rules_from_pdf_table(pdf_path: str, source_name: str) -> List[Dict[str, Any]]:
    """Extract rules from a PDF with tables. Merges wrapped rows and maps columns."""
    def normalize_header(cell: str) -> str:
        c = (cell or "").strip().lower()
        c = re.sub(r"\s+", " ", c)
        return c

    def guess_column_map(headers: List[str]) -> Dict[int, str]:
        norm = [normalize_header(h) for h in headers]
        mapping: Dict[int, str] = {}
        for idx, h in enumerate(norm):
            if any(k in h for k in ["offence", "offense", "violation", "description"]):
                mapping[idx] = "offense"
            elif "section" in h or "sec" in h:
                mapping[idx] = "section"
            elif any(k in h for k in ["first", "1st", "initial"]):
                mapping[idx] = "fine_first"
            elif any(k in h for k in ["second", "2nd", "subsequent", "repeat"]):
                mapping[idx] = "fine_second"
        if not mapping and len(headers) >= 4:
            mapping = {0: "offense", 1: "section", 2: "fine_first", 3: "fine_second"}
        return mapping

    def merge_wrapped_rows(rows: List[List[Optional[str]]]) -> List[List[str]]:
        merged: List[List[str]] = []
        for r in rows:
            cells = [(c or "").strip() for c in r]
            if merged and (not cells[0]) and (not cells[1] if len(cells) > 1 else True):
                prev = merged[-1]
                for i in range(min(len(prev), len(cells))):
                    if cells[i]:
                        prev[i] = (prev[i] + " " + cells[i]).strip() if prev[i] else cells[i]
            else:
                merged.append(cells)
        return merged

    rules: List[Dict[str, Any]] = []
    table_settings = {
        "vertical_strategy": "lines",
        "horizontal_strategy": "lines",
        "intersection_x_tolerance": 5,
        "intersection_y_tolerance": 5,
        "snap_tolerance": 3,
    }
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            try:
                tables = page.extract_tables(table_settings)
            except Exception:
                tables = page.extract_tables()
            for table in tables:
                if not table or len(table) < 2:
                    continue
                header = [(c or "").strip() for c in table[0]]
                col_map = guess_column_map(header)
                body = merge_wrapped_rows(table[1:])
                for row in body:
                    offense = row[list(col_map.keys())[list(col_map.values()).index("offense")]] if "offense" in col_map.values() else (row[0] if row else "")
                    section = row[list(col_map.keys())[list(col_map.values()).index("section")]] if "section" in col_map.values() else ""
                    fine1 = row[list(col_map.keys())[list(col_map.values()).index("fine_first")]] if "fine_first" in col_map.values() else ""
                    fine2 = row[list(col_map.keys())[list(col_map.values()).index("fine_second")]] if "fine_second" in col_map.values() else ""
                    offense = (offense or "").strip()
                    if not offense:
                        continue
                    rules.append({
                        "state": "General",
                        "city": "",
                        "offense": offense,
                        "fine_first": (fine1 or "").strip(),
                        "fine_second": (fine2 or "").strip(),
                        "section": (section or "").strip(),
                        "source": source_name,
                    })
    return rules


# ---------- Multi-State Web Table ----------
def extract_rules_from_multi_state_table(url, source_name):
    rules = []
    resp = requests.get(url)
    soup = BeautifulSoup(resp.text, "lxml")
    table = soup.find("table")
    if not table:
        print("❌ No table found at", url)
        return rules

    headers = [th.get_text(strip=True) for th in table.find_all("th")]

    for row in table.find_all("tr")[1:]:
        cols = [td.get_text(strip=True) for td in row.find_all("td")]
        if not cols:
            continue
        offense = cols[0]
        fines = cols[1:]
        for i, fine_text in enumerate(fines):
            if i + 1 >= len(headers):
                continue
            state_header = headers[i + 1]
            state = state_header.replace("Fine in", "").strip()
            fine = clean_fine_value(fine_text)
            rules.append({
                "state": state,
                "city": "",
                "offense": offense,
                "fine": fine,
                "section": "",
                "source": source_name
            })
    return rules


# ---------- Simple Web Table ----------
def extract_rules_from_webpage(url, source_name):
    rules = []
    resp = requests.get(url)
    soup = BeautifulSoup(resp.text, "lxml")
    table = soup.find("table")
    if table:
        for row in table.find_all("tr")[1:]:
            cols = row.find_all("td")
            if len(cols) >= 2:
                offense = cols[0].get_text(strip=True)
                fine = clean_fine_value(cols[1].get_text(strip=True))
                rules.append({
                    "state": "",
                    "city": "",
                    "offense": offense,
                    "fine": fine,
                    "section": "",
                    "source": source_name
                })
    return rules

def parse_fine_text(fine_text: str):
    """Parse fine as number, range {min,max}, special flags, or None."""
    t = (fine_text or "").strip()
    if not t:
        return None
    if re.search(r"non\s*[-\. ]?comp", t, flags=re.I):
        return {"compoundable": False}
    nums = _extract_numbers(t)
    if len(nums) == 1:
        return nums[0]
    if len(nums) >= 2:
        return {"min": nums[0], "max": nums[1]}
    return t

def extract_rules_from_bankbazaar(url, source_name):
    """Scrape BankBazaar tables using requests (no Selenium)."""
    rules = []
    headers = {"User-Agent": "Mozilla/5.0 (compatible; TrafficRulesBot/1.0)"}
    resp = requests.get(url, headers=headers, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")
    tables = soup.find_all("table")
    for table in tables:
        headers_row = [th.get_text(strip=True) for th in table.find_all("th")]
        if len(headers_row) < 2:
            continue
        state_columns = [i for i, h in enumerate(headers_row) if h.startswith("Fine in")]
        if not state_columns:
            continue
        for row in table.find_all("tr")[1:]:
            cols = [td.get_text(strip=True) for td in row.find_all("td")]
            if len(cols) < 2:
                continue
            offense = cols[0]
            for idx in state_columns:
                if idx >= len(cols):
                    continue
                state = headers_row[idx].replace("Fine in", "").strip()
                fine_text = cols[idx]
                fine_parsed = parse_fine_text(fine_text)
                rules.append({
                    "state": state,
                    "city": "",
                    "offense": offense,
                    "fine_raw": fine_text.strip(),
                    "fine_parsed": fine_parsed,
                    "section": "",
                    "source": source_name,
                    "last_updated": datetime.today().strftime("%Y-%m-%d")
                })
    return rules


# ---------- Website Capture (PDF/TIFF) ----------
def capture_webpage_to_pdf_or_tiff(url: str, pdf_path: str, tiff_path: str) -> str:
    """Capture webpage to PDF using headless Chrome; fallback to full-page TIFF screenshot.
    Returns the path to the captured file.
    """
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
    except Exception as e:
        raise RuntimeError("Selenium is required for webpage capture") from e

    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")

    driver = webdriver.Chrome(options=options)
    try:
        driver.get(url)
        try:
            pdf = driver.execute_cdp_cmd("Page.printToPDF", {
                "landscape": False,
                "printBackground": True,
                "paperWidth": 8.27,
                "paperHeight": 11.69,
                "marginTop": 0.4,
                "marginBottom": 0.4,
                "marginLeft": 0.4,
                "marginRight": 0.4,
                "scale": 0.9,
            })
            data = base64.b64decode(pdf.get("data", b""))
            with open(pdf_path, "wb") as f:
                f.write(data)
            return pdf_path
        except Exception:
            png = driver.get_screenshot_as_png()
            img = Image.open(io.BytesIO(png))
            img.save(tiff_path, format="TIFF")
            return tiff_path
    finally:
        driver.quit()


def extract_bankbazaar_from_pdf(pdf_path: str, source_name: str) -> List[Dict[str, Any]]:
    """Parse BankBazaar-like tables from a captured PDF using pdfplumber.
    Detects headers with 'Fine in' columns and outputs state-wise fines.
    """
    rules: List[Dict[str, Any]] = []
    table_settings = {
        "vertical_strategy": "lines",
        "horizontal_strategy": "lines",
        "intersection_x_tolerance": 5,
        "intersection_y_tolerance": 5,
        "snap_tolerance": 3,
    }
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            try:
                tables = page.extract_tables(table_settings)
            except Exception:
                tables = page.extract_tables()
            for table in tables:
                if not table or len(table) < 2:
                    continue
                header = [(c or "").strip() for c in table[0]]
                state_cols = [i for i, h in enumerate(header) if h.startswith("Fine in")]
                if not state_cols:
                    continue
                for row in table[1:]:
                    cells = [(c or "").strip() for c in row]
                    if not cells or not cells[0]:
                        continue
                    offense = cells[0]
                    for idx in state_cols:
                        if idx >= len(cells):
                            continue
                        state = header[idx].replace("Fine in", "").strip()
                        fine_text = cells[idx]
                        rules.append({
                            "state": state,
                            "city": "",
                            "offense": offense,
                            "fine_raw": fine_text or None,
                            "fine_parsed": parse_fine_text(fine_text),
                            "section": "",
                            "source": source_name,
                            "last_updated": datetime.today().strftime("%Y-%m-%d"),
                        })
    return rules


def ocr_tiff_to_lines(tiff_path: str) -> List[str]:
    if pytesseract is None:
        return []
    try:
        img = Image.open(tiff_path)
        text = pytesseract.image_to_string(img)
        lines = [ln.strip() for ln in text.splitlines()]
        return [ln for ln in lines if ln]
    except Exception:
        return []

# ---------- Transform ----------
def transform(rules):
    """Normalize records, add parsed fine fields, and de-duplicate."""
    normalized = []
    today = datetime.today().strftime("%Y-%m-%d")
    for r in rules:
        offense = (r.get("offense") or "").strip()
        if not offense:
            continue
        section = (r.get("section") or "").strip()
        fine_first_raw = (r.get("fine_first") or r.get("fine_raw") or "").strip()
        fine_second_raw = (r.get("fine_second") or "").strip()
        fine_first_parsed = r.get("fine_parsed") if r.get("fine_parsed") is not None else parse_fine_text(fine_first_raw)
        fine_second_parsed = parse_fine_text(fine_second_raw) if fine_second_raw else None
        out = {
            "state": (r.get("state") or "").strip(),
            "city": (r.get("city") or "").strip(),
            "offense": offense,
            "section": section,
            "fine_first_raw": fine_first_raw or None,
            "fine_second_raw": fine_second_raw or None,
            "fine_first": fine_first_parsed,
            "fine_second": fine_second_parsed,
            "source": (r.get("source") or "").strip(),
            "last_updated": r.get("last_updated") or today,
        }
        normalized.append(out)
    seen = set()
    deduped = []
    for row in normalized:
        key = (row["state"], row["city"], row["offense"], row["section"], row["source"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)
    return deduped


# ---------- Load ----------
import os
def load_to_csv(rules, filename="etl/rules.csv"):
    os.makedirs(os.path.dirname(filename), exist_ok=True)
    df = pd.DataFrame(rules)
    preferred_cols = [
        "state", "city", "offense", "section",
        "fine_first_raw", "fine_second_raw",
        "fine_first", "fine_second",
        "source", "last_updated",
    ]
    cols = [c for c in preferred_cols if c in df.columns] + [c for c in df.columns if c not in preferred_cols]
    df = df[cols]
    df.to_csv(filename, index=False)
    print(f"✅ Saved {len(df)} rules to {filename}")
    




# ---------- Main ----------
if __name__ == "__main__":
    all_rules = []

    # PDFs
    pdfs = [
        ("etl/latest_fine_list2025.pdf", "General Fine List")
    ]
    for path, src in pdfs:
        try:
            all_rules.extend(extract_rules_from_pdf_table(path, src))
        except Exception as e:
            print(f"⚠️ Failed to parse PDF {path}: {e}")

    # BankBazaar via capture -> PDF -> parse (with OCR fallback)
    bb_url = "https://www.bankbazaar.com/driving-licence/traffic-fines.html"
    capture_dir = "etl/captures"
    os.makedirs(capture_dir, exist_ok=True)
    captured_pdf = os.path.join(capture_dir, "bankbazaar_capture.pdf")
    captured_tiff = os.path.join(capture_dir, "bankbazaar_capture.tiff")
    try:
        captured_path = capture_webpage_to_pdf_or_tiff(bb_url, captured_pdf, captured_tiff)
        if captured_path.lower().endswith(".pdf"):
            all_rules.extend(extract_bankbazaar_from_pdf(captured_path, "BankBazaar (Captured)"))
        else:
            lines = ocr_tiff_to_lines(captured_path)
            for ln in lines:
                if re.search(r"\d", ln):
                    all_rules.append({
                        "state": "",
                        "city": "",
                        "offense": ln,
                        "fine_first": "",
                        "fine_second": "",
                        "section": "",
                        "source": "BankBazaar (OCR)",
                    })
    except Exception as e:
        print(f"⚠️ Failed to capture/parse BankBazaar: {e}")

    # Transform + Save
    clean_rules = transform(all_rules)
    load_to_csv(clean_rules)
