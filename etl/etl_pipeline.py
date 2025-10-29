import pandas as pd
import pdfplumber
import requests
from bs4 import BeautifulSoup
from datetime import datetime
import re
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# ---------- Utility ----------
def clean_fine_value(fine_text: str):
    """Extract numeric fine value from messy text like 'up to Rs.2,500'."""
    match = re.findall(r"\d[\d,]*", fine_text)
    return int(match[0].replace(",", "")) if match else None


# ---------- PDF Extract ----------
def extract_rules_from_pdf_table(pdf_path, source_name):
    rules = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables()
            for table in tables:
                if not table or len(table[0]) < 4:
                    continue
                for row in table[1:]:
                    if not row or len(row) < 4:
                        continue

                    offense = (row[0] or "").strip()
                    section = (row[1] or "").strip()
                    fine1 = (row[2] or "").strip()
                    fine2 = (row[3] or "").strip()

                    rules.append({
                        "state": "General",
                        "city": "",
                        "offense": offense,
                        "fine_first": fine1,
                        "fine_second": fine2,
                        "section": section,
                        "source": source_name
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
    """Extract single value or range from fine text."""
    nums = re.findall(r"\d[\d,]*", fine_text)
    nums = [int(n.replace(",", "")) for n in nums]
    if len(nums) == 1:
        return nums[0]
    elif len(nums) == 2:
        return {"min": nums[0], "max": nums[1]}
    return fine_text.strip()

def extract_rules_from_bankbazaar(url, source_name):
    rules = []

    # --- Selenium setup ---
    chrome_options = Options()
    chrome_options.add_argument("--headless")  # run in background
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    service = Service()  # Use default chromedriver path

    driver = webdriver.Chrome(service=service, options=chrome_options)
    driver.get(url)
    
    driver.get(url)

# Wait up to 10 seconds until at least one table is present
    try:
        WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.TAG_NAME, "table"))
        )
    except:
        print("❌ Tables not found after waiting")
        driver.quit()

    soup = BeautifulSoup(driver.page_source, "lxml")
    driver.quit()

    # --- Scrape all tables ---
    tables = soup.find_all("table")
    if not tables:
        print("❌ No tables found at", url)
        return rules

    for table in tables:
        headers = [th.get_text(strip=True) for th in table.find_all("th")]
        if len(headers) < 2:
            continue

        # Detect only state columns (headers starting with 'Fine in')
        state_columns = [i for i, h in enumerate(headers) if h.startswith("Fine in")]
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
                state = headers[idx].replace("Fine in", "").strip()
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

    print(f"✅ Scraped {len(rules)} rules from BankBazaar")
    return rules

# ---------- Transform ----------
def transform(rules):
    for r in rules:
        r["last_updated"] = datetime.today().strftime("%Y-%m-%d")
    return rules


# ---------- Load ----------
import os
def load_to_csv(rules, filename="etl/rules.csv"):
    os.makedirs(os.path.dirname(filename), exist_ok=True)
    df = pd.DataFrame(rules)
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
        all_rules.extend(extract_rules_from_pdf_table(path, src))

    # # Simple Web Tables
    # webpages = [
    #     ("https://www.bankbazaar.com/driving-licence/traffic-fines.html", "Traffic Challan Website")
    # ]
    # for url, src in webpages:
    #     all_rules.extend(extract_rules_from_webpage(url, src))

    #multi-state tables
    # multi_state_urls = [
    #     ("https://www.bankbazaar.com/driving-licence/traffic-fines.html", "Traffic Challan Website multi table")
    # ]
    # for url, src in multi_state_urls:
    #     all_rules.extend(extract_rules_from_multi_state_table(url, src))
        
    bb_url = "https://www.bankbazaar.com/driving-licence/traffic-fines.html"
    all_rules.extend(extract_rules_from_bankbazaar(bb_url, "BankBazaar Traffic Fines"))

    # Transform + Save
    clean_rules = transform(all_rules)
    load_to_csv(clean_rules)
