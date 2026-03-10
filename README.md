# WarframeBuildCalculator

A robust desktop GUI application that calculates the cheapest total cost for building full Warframe mod loadouts. It queries `warframe.market`, finds the lowest current prices for requested mods, and instantly exports detailed purchasing reports to Microsoft Excel.

## Features

- Graphical User Interface (GUI) built with `tkinter`
- Fuzzy name matching (no need to type exact mod names perfectly)
- Fetches live listing data from the `warframe.market` API
- Sorts sellers by online status, last seen time, reputation, and price
- Exports highly detailed cost breakdowns and whisper messages to Excel (`.xlsx`)
- Caches API item lists to reduce load times and bandwidth

## Tech Stack

- Python 3.9+
- `tkinter` (GUI framework)
- `pandas` & `openpyxl` (Excel export and data manipulation)
- `requests` (API integration)

## Prerequisites

- Python 3.9 or higher

## Installation

1. Clone this repository:
```bash
git clone https://github.com/Naguroka/WarframeBuildCalculator.git
cd WarframeBuildCalculator
```

2. Install dependencies:
```bash
pip install -r requirements.txt
```

*(Optional: If using the companion Discord bot features alongside this, configure `token.ini` using the `token.example.ini` structure)*

## Usage

**Launch the application:**
```bash
python wfm_build_calculator.py
```

1. Enter your desired mods and ranks into the GUI.
2. Select your filtering preferences (e.g., only "In Game" sellers).
3. Click "Calculate Prices". The tool will fetch live data.
4. Export the final list to Excel to see total platinum costs and exact copy/paste strings for buying the mods.

## Project Structure

```
WarframeBuildCalculator/
  wfm_build_calculator.py  # Core application GUI and logic
  token.example.ini        # Optional token template
  requirements.txt         # Python dependencies
```
