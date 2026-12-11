<div align="center">

# 🧾 Personal Accounting & Reconciliation

**Local-first South African Rand (`R`) bookkeeping with SQLite-backed imports, deterministic supplier rules, VAT handling, and management-account reconciliation.**

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-App-FF4B4B?style=for-the-badge&logo=streamlit&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-Integer%20Cents-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Currency](https://img.shields.io/badge/Currency-ZAR%20(R)-1F4E78?style=for-the-badge)

</div>

---

## ✨ Overview

**Personal Accounting & Reconciliation** is a local-first Streamlit bookkeeping application designed to ingest multi-source expenditure data, classify transactions automatically via deterministic supplier rules, track VAT-exclusive totals using exact `Decimal` integer-cent math, and export polished reconciliation reports against an accountant's management accounts.

---

## 🚀 Key Capabilities

### 📥 Multi-Source Ingestion (`ingestion.py`)
* **Till Matrix Workbooks (`.xlsx`)**: Reads daily supplier expense matrices via `openpyxl` (`data_only=True`), extracting month/year headers (`A2`), day columns (Row 4), and supplier rows up to `SUB TOTAL`.
* **Bank Statements (`.ofx`)**: Parses bank debits via `ofxparse` with FITID-based deduplication and a configurable **case-insensitive OFX blacklist** supporting exact and delimiter-bounded prefix matching (e.g., `MTN SP` takes precedence over `MTN`).
* **Credit-Card Exports (`.csv`)**: Parses purchase timestamps, descriptions, reference numbers, and addendum memos while normalizing parenthesized/signed amounts.
* **Manual Entries**: Supports ad-hoc manual transactions with deterministic SHA-256 hashing.
* **Management Account Workbooks (`.xlsx`)**: Discovers month columns dynamically and imports accountant figures per account into `accountant_figures` for variance comparison.

### 🤖 Rule-Based Classification (`rules.py`)
* **Priority Matching**: Evaluates `EXACT` rules first (case-insensitive), followed by `CONTAINS` rules ordered from longest pattern to shortest.
* **Actions**: Automatically `ALLOCATE` transactions to an expense/other-income account or mark them as `IGNORE`.
* **Zero-Rated Support**: Rules flagged as `is_zero_rated` automatically override transaction VAT to `0.0%` (`vat_overridden = 1`).
* **Re-Upload Safe**: Re-importing updated source files refreshes amounts or memos while preserving existing manual classifications and overridden VAT rates.

### 💰 Precision Money & VAT Math (`db.py`, `ingestion.py`)
* **Zero Floating-Point Drift**: All amounts are stored in SQLite as integer cents (`amount_cents`) and computed with `Decimal` (`ROUND_HALF_UP`).
* **Configurable VAT**: Defaults to **15.0%** (`app_settings`), with per-account zero-rating and per-transaction VAT override tracking.
* **Standardized Chart of Accounts**: Pre-seeded with **29 Expense accounts** and **3 Other Income accounts** (`Insurance Claim`, `TERS-Fund pay-out`, `Interest Received`).

### 📊 Reconciliation Exports (`exports.py`)
* **Excel Reports (`.xlsx`)**: In-memory workbooks featuring Rand currency formatting (`R #,##0.00;[Red]-R #,##0.00`), dynamic `=SUM(...)` formulas, frozen header panes, auto-sized columns, and VAT methodology notes.
* **PDF Reports (`.pdf`)**: Print-ready A4 comparison tables generated with `reportlab`, complete with styled headers, repeating table headers across pages, and bold summary totals.

---

## 🏗️ Architecture & Data Flow

```text
  ┌──────────────────┐   ┌──────────────────┐   ┌──────────────────┐   ┌──────────────────┐
  │  Till (.xlsx)    │   │   OFX (.ofx)     │   │ Credit Card (.csv│   │  Manual Entry    │
  └────────┬─────────┘   └────────┬─────────┘   └────────┬─────────┘   └────────┬─────────┘
           │                      │  (Blacklist + FITID) │                      │
           └──────────────────────┴──────────┬───────────┴──────────────────────┘
                                             ▼
                                SHA-256 Deduplication & Upsert
                                     (ingestion.py / db.py)
                                             │
                                             ▼
                             ┌───────────────────────────────┐
                             │       accounting.db           │
                             │  • transactions (cents + VAT) │
                             │  • supplier_rules             │
                             │  • accounts & settings        │
                             │  • accountant_figures         │
                             └───────────────┬───────────────┘
                                             │
                    ┌────────────────────────┴────────────────────────┐
                    ▼                                                 ▼
      Rule Engine (rules.py)                         Accountant Comparison (exports.py)
   EXACT → CONTAINS (ALLOCATE / IGNORE)                Excel (.xlsx) & A4 PDF (.pdf)
```

---

## 🗂️ Core Modules

| File | Responsibility |
| :--- | :--- |
| **`app.py`** | Streamlit entry point, `format_rand()` helper, database connection helper, and live overview metrics (`Transactions`, `Unallocated`, `Rules`). |
| **`db.py`** | SQLite schema definitions, automatic legacy schema migrations, account seeding, VAT & OFX blacklist settings, and classification-safe transaction upserts. |
| **`ingestion.py`** | Parsers and importers for Till `.xlsx`, OFX, credit-card `.csv`, manual entries, and accountant management-account `.xlsx` sheets, plus `Decimal` currency/VAT helpers. |
| **`rules.py`** | Deterministic `EXACT` / `CONTAINS` rule engine (`apply_rules`, `save_supplier_rule`, `delete_supplier_rule`). |
| **`exports.py`** | In-memory generators (`build_comparison_excel`, `build_comparison_pdf`) for formatted accountant variance reports. |

---

## 🗄️ Database Schema (`accounting.db`)

| Table | Purpose |
| :--- | :--- |
| `accounts` | Seeded expense & other-income chart of accounts with `display_order` and `is_zero_rated`. |
| `transactions` | Deduplicated ledger entries (`tx_hash`, `source` in `TILL \| OFX \| CREDIT_CARD \| MANUAL`, `amount_cents`, `vat_rate`, `vat_overridden`, `account_id`, `is_ignored`, `rule_id`). |
| `supplier_rules` | Reusable `EXACT` / `CONTAINS` rules with `ALLOCATE` / `IGNORE` actions and optional zero-rated VAT flags. |
| `accountant_figures` | Monthly management-account benchmarks (`account_id`, `month`, `amount_cents`) for variance calculation. |
| `ofx_import_blacklist` | Case-insensitive blocked transaction prefixes/names for OFX debit filtering. |
| `app_settings` | Persisted application settings (default `vat_rate`). |

---

## 🛠️ Setup & Installation

### 1. Prerequisites
* **Python 3.10+** (uses PEP 585/604 type annotations such as `int | None` and `list[str]`)

### 2. Install Dependencies
Create a virtual environment and install the required packages used across the modules:

```bash
python -m venv .venv
source .venv/bin/activate        # On Windows: .venv\Scripts\activate
pip install streamlit openpyxl ofxparse reportlab
```

*(If you maintain a `requirements.txt`, you can install directly via `pip install -r requirements.txt`.)*

### 3. Run the Application

```bash
streamlit run app.py
```

On first launch, `open_database()` automatically creates `accounting.db` next to `db.py`, initializes all tables and indexes, seeds the 32 accounts, and sets the default VAT rate to `15.0%`.

---

## 📐 VAT & Reconciliation Notes

* **VAT-Exclusive Calculation**:
  $$\text{Net Cents} = \text{round}\left(\frac{\text{Gross Cents}}{1 + \frac{\text{VAT Rate}}{100}}\right)$$
  computed via `Decimal` with `ROUND_HALF_UP`.
* **Zero-Rated Items**: Any transaction linked to a zero-rated rule or zero-rated account uses `0%` VAT in comparison outputs.
* **Idempotent Re-Imports**:
  * **Till**: Deduped by `TILL|<YYYY-MM-DD>|<supplier>`
  * **OFX**: Deduped by `OFX|<account_id>|<FITID>` (debits only)
  * **Credit Card**: Deduped by `CREDIT_CARD|<account>|<ref>|<row>|<date>|<supplier>|<cents>`
  * **Manual**: Deduped by `MANUAL|<YYYY-MM-DD>|<supplier>|<cents>|<memo>`
