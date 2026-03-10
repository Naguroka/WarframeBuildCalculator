import requests
import pandas as pd
import os
import re
import json
from datetime import datetime, timedelta, timezone
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.styles import PatternFill
from openpyxl.formatting.rule import FormulaRule
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
import threading
import sys
import traceback
from difflib import get_close_matches

# --- Constants ---
API_BASE_URL = "https://api.warframe.market/v1"
HEADERS = {'Platform': 'pc', 'Language': 'en'}
ITEM_MAP = {} # Cache for item name to URL mapping
CACHE_FILE = "item_data_cache.json"
SETTINGS_FILE = "settings.json"

# --- API & Data Processing Logic ---

def load_or_fetch_item_map(log_callback, force_refresh=False):
    """
    Loads the item map from a local cache or fetches it from the API.
    """
    global ITEM_MAP
    if not force_refresh and os.path.exists(CACHE_FILE):
        log_callback(f"Loading item list from local cache: {CACHE_FILE}...")
        try:
            with open(CACHE_FILE, 'r', encoding='utf-8') as f:
                ITEM_MAP = json.load(f)
            log_callback(f"Successfully loaded {len(ITEM_MAP)} items from cache.")
            return True
        except Exception as e:
            log_callback(f"WARNING: Could not read cache file. Refetching. Error: {e}")

    log_callback("Fetching fresh item list from Warframe.Market...")
    try:
        response = requests.get(f"{API_BASE_URL}/items", headers=HEADERS)
        response.raise_for_status()
        items = response.json()['payload']['items']
        
        ITEM_MAP = {
            item['item_name'].lower(): item
            for item in items if 'item_name' in item
        }
        log_callback(f"DEBUG: Found {len(ITEM_MAP)} total items from the API.")
        
        if not ITEM_MAP:
            log_callback("CRITICAL ERROR: The API item list is empty. Cannot proceed.")
            messagebox.showerror("API Error", "The API returned an empty list of items.")
            return False
        
        try:
            with open(CACHE_FILE, 'w', encoding='utf-8') as f:
                json.dump(ITEM_MAP, f, indent=4)
            log_callback(f"Successfully saved item list to local cache: {CACHE_FILE}")
        except Exception as e:
            log_callback(f"WARNING: Could not save item list to cache file. Error: {e}")

        return True
    except requests.exceptions.RequestException as e:
        log_callback(f"ERROR: Could not fetch item list from API. Check connection.")
        messagebox.showerror("API Error", f"Could not fetch item list from Warframe.Market.\nPlease check your internet connection.\n\nDetails: {e}")
        return False

def parse_mod_list(mod_string):
    """Parses the string from the text box into a list of mods."""
    content = mod_string.replace('.', ',').replace('|', ',')
    mods = [mod.strip() for mod in re.split(r'[,\n]', content) if mod.strip()]
    return list(dict.fromkeys(mods))

def check_rank(order_rank, operator, target_rank):
    """Checks if an order's rank satisfies the user's criteria."""
    if operator == '=': return order_rank == target_rank
    if operator == '>': return order_rank > target_rank
    if operator == '>=': return order_rank >= target_rank
    if operator == '<': return order_rank < target_rank
    if operator == '<=': return order_rank <= target_rank
    return False

def format_last_seen(last_seen_str):
    """Formats the ISO timestamp into a human-readable relative time."""
    if not last_seen_str: return "N/A"
    last_seen_dt = datetime.fromisoformat(last_seen_str.replace('Z', '+00:00'))
    delta = datetime.now(timezone.utc) - last_seen_dt
    seconds = delta.total_seconds()
    if seconds < 60: return f"{int(seconds)}s ago"
    if seconds < 3600: return f"{int(seconds / 60)}m ago"
    if seconds < 86400: return f"{int(seconds / 3600)}h ago"
    return f"{int(seconds / 86400)}d ago"

def fetch_mod_data(mod_name, options, log_callback):
    """Fetches and filters order data for a specific mod, with fuzzy name matching."""
    item_info_from_map = ITEM_MAP.get(mod_name.lower())
    
    if not item_info_from_map:
        all_item_names = ITEM_MAP.keys()
        close_matches = get_close_matches(mod_name.lower(), all_item_names, n=1, cutoff=0.6)
        if close_matches:
            best_match_key = close_matches[0]
            item_info_from_map = ITEM_MAP[best_match_key]
            original_casing_match = item_info_from_map['item_name']
            log_callback(f"INFO: '{mod_name}' not found. Using best match: '{original_casing_match}'.")
            mod_name = original_casing_match
        else:
            log_callback(f"WARNING: Item '{mod_name}' not found in the master list. Skipping.")
            return {'Mod Name': mod_name, 'Lowest Price': 'Not Found'}

    url_name = item_info_from_map['url_name']
    log_callback(f"Verifying item type for: {mod_name}...")

    try:
        item_details_response = requests.get(f"{API_BASE_URL}/items/{url_name}", headers=HEADERS)
        item_details_response.raise_for_status()
        item_details = item_details_response.json()['payload']['item']['items_in_set'][0]
        time.sleep(0.4)

        if 'mod_max_rank' not in item_details:
            log_callback(f"WARNING: '{mod_name}' is not a mod. Skipping.")
            return {'Mod Name': mod_name, 'Lowest Price': 'Not a mod'}

        orders_response = requests.get(f"{API_BASE_URL}/items/{url_name}/orders", headers=HEADERS)
        orders_response.raise_for_status()
        orders = orders_response.json()['payload']['orders']
        time.sleep(0.4)
        
        def get_price_for_rank(target_rank, rank_operator="="):
            log_callback(f"DEBUG: Searching for {mod_name} with rank {rank_operator}{target_rank}")
            valid_orders = []
            seen_cutoff = datetime.now(timezone.utc) - timedelta(hours=options['last_seen_hours'])
            
            sell_orders = [o for o in orders if o['order_type'] == 'sell' and o.get('mod_rank') is not None]
            if not options['include_offline']:
                sell_orders = [o for o in sell_orders if o['user']['status'] != 'offline']

            for order in sell_orders:
                try:
                    if datetime.fromisoformat(order['user']['last_seen'].replace('Z', '+00:00')) < seen_cutoff: continue
                    if not check_rank(order['mod_rank'], rank_operator, target_rank): continue
                    valid_orders.append(order)
                except (ValueError, TypeError): continue
            
            log_callback(f"DEBUG: Found {len(valid_orders)} valid orders for rank {rank_operator}{target_rank}.")
            if not valid_orders:
                return {'Mod Name': mod_name, 'Lowest Price': 'No offers found', 'Desired Rank': f"{rank_operator}{target_rank}"}

            cheapest_order = min(valid_orders, key=lambda o: o['platinum'])
            expensive_order = max(valid_orders, key=lambda o: o['platinum'])
            user = cheapest_order['user']
            
            return {
                'Mod Name': mod_name,
                'Desired Rank': f"{rank_operator}{target_rank}",
                'Lowest Price': cheapest_order['platinum'],
                'Highest Price': expensive_order['platinum'],
                'Link': f"https://warframe.market/items/{url_name}",
                'Seller Name': user['ingame_name'],
                'Seller Reputation': user['reputation'],
                'Quantity': cheapest_order['quantity'],
                'Last Seen': "Online" if user['status'] in ['ingame', 'online'] else format_last_seen(user['last_seen'])
            }

        if options['find_both_ranks']:
            results = []
            max_rank = item_details.get('mod_max_rank', 10)
            results.append(get_price_for_rank(0))
            results.append(get_price_for_rank(max_rank))
            return results
        else:
            rank_operator = options['rank_operator']
            target_rank = options['rank_value']
            if options['use_max_rank']:
                target_rank = item_details.get('mod_max_rank', 10)
                rank_operator = '='
            return get_price_for_rank(target_rank, rank_operator)

    except Exception as e:
        log_callback(f"ERROR for '{mod_name}': {traceback.format_exc()}")
        return {'Mod Name': mod_name, 'Lowest Price': 'Error'}

def create_excel_sheet(data, output_path, options, log_callback):
    """Creates and formats the final Excel sheet."""
    if not data:
        log_callback("No data to write to Excel.")
        return

    log_callback(f"Creating Excel file at: {output_path}")
    
    final_data = []
    for row in data:
        new_row = row.copy()
        if not options.get('include_lowest_price'): new_row.pop('Lowest Price', None)
        if not options.get('include_highest_price'): new_row.pop('Highest Price', None)
        if not options.get('include_link'): new_row.pop('Link', None)
        if not options.get('include_seller'): new_row.pop('Seller Name', None)
        if not options.get('include_reputation'): new_row.pop('Seller Reputation', None)
        if not options.get('include_quantity'): new_row.pop('Quantity', None)
        if not options.get('include_last_seen'): new_row.pop('Last Seen', None)
        final_data.append(new_row)

    try:
        writer = pd.ExcelWriter(output_path, engine='openpyxl')
        workbook = writer.book
        worksheet = writer.sheets['Mod Prices'] = workbook.create_sheet('Mod Prices')

        if options['find_both_ranks']:
            # --- NEW LOGIC FOR TWO TABLES ---
            rank_0_data = [row for row in final_data if row.get('Desired Rank') == '=0']
            max_rank_data = [row for row in final_data if row.get('Desired Rank') != '=0']
            
            current_row = 0
            # --- Process and write Rank 0 table ---
            if rank_0_data:
                df_rank_0 = pd.DataFrame(rank_0_data)
                if options['calculate_total'] and 'Lowest Price' in df_rank_0.columns:
                    df_rank_0.loc['Total'] = pd.Series(['--- RANK 0 TOTAL ---'], index=['Mod Name'])
                df_rank_0.to_excel(writer, sheet_name='Mod Prices', index=False, startrow=current_row)
                log_callback(f"Wrote {len(rank_0_data)} rows for Rank 0 mods.")
                current_row += len(df_rank_0) + 1 + 3 # Data + Header + 3 blank rows

            # --- Process and write Max Rank table ---
            if max_rank_data:
                df_max_rank = pd.DataFrame(max_rank_data)
                if options['calculate_total'] and 'Lowest Price' in df_max_rank.columns:
                    df_max_rank.loc['Total'] = pd.Series(['--- MAX RANK TOTAL ---'], index=['Mod Name'])
                df_max_rank.to_excel(writer, sheet_name='Mod Prices', index=False, startrow=current_row)
                log_callback(f"Wrote {len(max_rank_data)} rows for Max Rank mods starting at row {current_row + 1}.")
            
            # Add totals formulas
            if options['calculate_total']:
                if rank_0_data and 'Lowest Price' in df_rank_0.columns:
                    price_col_idx = df_rank_0.columns.get_loc('Lowest Price')
                    price_col_letter = chr(ord('A') + price_col_idx)
                    data_rows_count_0 = len(rank_0_data)
                    total_row_excel_idx_0 = data_rows_count_0 + 2
                    worksheet[f'{price_col_letter}{total_row_excel_idx_0}'] = f'=SUM({price_col_letter}2:{price_col_letter}{data_rows_count_0 + 1})'

                if max_rank_data and 'Lowest Price' in df_max_rank.columns:
                    price_col_idx = df_max_rank.columns.get_loc('Lowest Price')
                    price_col_letter = chr(ord('A') + price_col_idx)
                    start_row_max = current_row
                    data_rows_count_max = len(max_rank_data)
                    total_row_excel_idx_max = start_row_max + data_rows_count_max + 2
                    worksheet[f'{price_col_letter}{total_row_excel_idx_max}'] = f'=SUM({price_col_letter}{start_row_max + 2}:{price_col_letter}{start_row_max + data_rows_count_max + 1})'

        else:
            # --- EXISTING LOGIC FOR ONE TABLE ---
            df = pd.DataFrame(final_data)
            if options['calculate_total'] and 'Lowest Price' in df.columns:
                df.loc['Total'] = pd.Series(['--- TOTAL ---'], index=['Mod Name'])
            df.to_excel(writer, sheet_name='Mod Prices', index=False)
            if options['calculate_total'] and 'Lowest Price' in df.columns:
                price_col_idx = df.columns.get_loc('Lowest Price')
                price_col_letter = chr(ord('A') + price_col_idx)
                data_rows_count = len(final_data)
                total_row_excel_idx = data_rows_count + 2
                worksheet[f'{price_col_letter}{total_row_excel_idx}'] = f'=SUM({price_col_letter}2:{price_col_letter}{data_rows_count + 1})'

        # Auto-adjust column widths (do this once for all columns)
        for column in worksheet.columns:
            max_length = 0
            column_letter = column[0].column_letter
            for cell in column:
                if cell.value:
                    max_length = max(max_length, len(str(cell.value)))
            adjusted_width = (max_length + 2)
            worksheet.column_dimensions[column_letter].width = adjusted_width
        
        # Remove the default sheet created by openpyxl if it exists
        if 'Sheet' in workbook.sheetnames and len(workbook.sheetnames) > 1:
            del workbook['Sheet']

        writer.close()
        log_callback("Excel sheet created successfully!")
        messagebox.showinfo("Success", f"Excel file saved to:\n{output_path}")
    except Exception as e:
        log_callback(f"ERROR creating Excel file: {traceback.format_exc()}")
        messagebox.showerror("File Error", f"Could not save the Excel file.\nIs it open in another program?\n\nDetails: {e}")

# --- GUI Application ---

class WarframeMarketApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Warframe.Market Build Calculator")
        self.geometry("700x850")
        self.source_filename = "build"

        # --- Variables ---
        self.rank_input = tk.StringVar()
        self.use_max_rank = tk.BooleanVar()
        self.find_both_ranks = tk.BooleanVar()
        self.include_offline = tk.BooleanVar()
        self.last_seen_hours = tk.StringVar()
        self.sort_option = tk.StringVar()
        self.include_link = tk.BooleanVar()
        self.include_seller = tk.BooleanVar()
        self.include_reputation = tk.BooleanVar()
        self.include_quantity = tk.BooleanVar()
        self.include_last_seen = tk.BooleanVar()
        self.include_lowest_price = tk.BooleanVar()
        self.include_highest_price = tk.BooleanVar()
        self.calculate_total = tk.BooleanVar()
        
        self.load_settings() # Load settings before creating widgets

        # --- UI Layout ---
        main_frame = ttk.Frame(self, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        input_frame = ttk.LabelFrame(main_frame, text="Enter Mod Names or Upload File")
        input_frame.pack(fill=tk.X, padx=5, pady=5)
        self.mod_text = scrolledtext.ScrolledText(input_frame, height=8, width=60)
        self.mod_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5, pady=5)
        ttk.Button(input_frame, text="Upload .txt File", command=self.upload_file).pack(padx=5, pady=5)

        options_frame = ttk.Frame(main_frame)
        options_frame.pack(fill=tk.X, padx=5, pady=5)

        filters_frame = ttk.LabelFrame(options_frame, text="Filters")
        filters_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5)
        ttk.Label(filters_frame, text="Desired Mod Rank:").grid(row=0, column=0, padx=5, pady=5, sticky="w")
        self.rank_entry = ttk.Entry(filters_frame, textvariable=self.rank_input, width=10)
        self.rank_entry.grid(row=0, column=1, padx=5, pady=5)
        self.max_rank_cb = ttk.Checkbutton(filters_frame, text="Use Max Rank", variable=self.use_max_rank, command=self.toggle_rank_options)
        self.max_rank_cb.grid(row=0, column=2, padx=5, pady=5, sticky="w")
        ttk.Label(filters_frame, text="Seller Last Seen (hours):").grid(row=1, column=0, padx=5, pady=5, sticky="w")
        ttk.Entry(filters_frame, textvariable=self.last_seen_hours, width=10).grid(row=1, column=1, padx=5, pady=5)
        self.both_ranks_cb = ttk.Checkbutton(filters_frame, text="Find both Rank 0 & Max Rank", variable=self.find_both_ranks, command=self.toggle_rank_options)
        self.both_ranks_cb.grid(row=2, column=0, columnspan=3, padx=5, pady=5, sticky="w")
        ttk.Checkbutton(filters_frame, text="Include Offline Sellers", variable=self.include_offline).grid(row=3, column=0, columnspan=3, padx=5, pady=5, sticky="w")
        
        export_options_frame = ttk.LabelFrame(options_frame, text="Export Options")
        export_options_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5)
        ttk.Label(export_options_frame, text="Sort Export By:").grid(row=0, column=0, padx=5, pady=5, sticky="w")
        sort_menu = ttk.Combobox(export_options_frame, textvariable=self.sort_option, values=["List Order", "Alphabetical", "Lowest Price", "Highest Price"], state="readonly")
        sort_menu.grid(row=0, column=1, padx=5, pady=5, sticky="ew")
        self.refresh_button = ttk.Button(export_options_frame, text="Refresh Item Data", command=self.refresh_item_data)
        self.refresh_button.grid(row=1, column=0, columnspan=2, padx=5, pady=5, sticky="ew")
        ttk.Button(export_options_frame, text="Save as Default", command=self.save_settings).grid(row=2, column=0, columnspan=2, padx=5, pady=5, sticky="ew")

        columns_frame = ttk.LabelFrame(main_frame, text="Include Columns")
        columns_frame.pack(fill=tk.X, padx=5, pady=5)
        ttk.Checkbutton(columns_frame, text="Lowest Price", variable=self.include_lowest_price).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(columns_frame, text="Highest Price", variable=self.include_highest_price).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(columns_frame, text="Market Link", variable=self.include_link).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(columns_frame, text="Seller Name", variable=self.include_seller).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(columns_frame, text="Reputation", variable=self.include_reputation).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(columns_frame, text="Quantity", variable=self.include_quantity).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(columns_frame, text="Last Seen", variable=self.include_last_seen).pack(side=tk.LEFT, padx=5)

        totals_frame = ttk.LabelFrame(main_frame, text="Calculations")
        totals_frame.pack(fill=tk.X, padx=5, pady=5)
        ttk.Checkbutton(totals_frame, text="Calculate Total (of Lowest Prices)", variable=self.calculate_total).pack(side=tk.LEFT, padx=5)
        
        self.generate_button = ttk.Button(main_frame, text="Generate Excel Sheet", command=self.start_processing)
        self.generate_button.pack(pady=10, fill=tk.X, padx=5)
        self.generate_button.config(state=tk.DISABLED)

        log_frame = ttk.LabelFrame(main_frame, text="Log / Debug Console")
        log_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.log_text = scrolledtext.ScrolledText(log_frame, height=10, width=80, state=tk.DISABLED)
        self.log_text.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self.initialize_api()
        self.toggle_rank_options() # Set initial UI state

    def save_settings(self):
        """Saves the current UI settings to a JSON file."""
        settings = {
            'rank_input': self.rank_input.get(),
            'use_max_rank': self.use_max_rank.get(),
            'find_both_ranks': self.find_both_ranks.get(),
            'include_offline': self.include_offline.get(),
            'last_seen_hours': self.last_seen_hours.get(),
            'sort_option': self.sort_option.get(),
            'include_link': self.include_link.get(),
            'include_seller': self.include_seller.get(),
            'include_reputation': self.include_reputation.get(),
            'include_quantity': self.include_quantity.get(),
            'include_last_seen': self.include_last_seen.get(),
            'include_lowest_price': self.include_lowest_price.get(),
            'include_highest_price': self.include_highest_price.get(),
            'calculate_total': self.calculate_total.get()
        }
        try:
            with open(SETTINGS_FILE, 'w', encoding='utf-8') as f:
                json.dump(settings, f, indent=4)
            self.log_message("Settings saved as default.")
            messagebox.showinfo("Settings Saved", "Your current settings have been saved as the default.")
        except Exception as e:
            self.log_message(f"ERROR: Could not save settings. {e}")
            messagebox.showerror("Error", f"Could not save settings to {SETTINGS_FILE}")

    def load_settings(self):
        """Loads UI settings from a JSON file if it exists."""
        defaults = {
            'rank_input': "=10",
            'use_max_rank': False,
            'find_both_ranks': True,
            'include_offline': False,
            'last_seen_hours': "24",
            'sort_option': "List Order",
            'include_link': True,
            'include_seller': False,
            'include_reputation': False,
            'include_quantity': False,
            'include_last_seen': False,
            'include_lowest_price': True,
            'include_highest_price': True,
            'calculate_total': True
        }
        if os.path.exists(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, 'r', encoding='utf-8') as f:
                    settings = json.load(f)
                    defaults.update(settings) # Overwrite defaults with saved settings
            except Exception as e:
                # If file is corrupted, we'll just use the hardcoded defaults
                pass
        
        # Set the values for all tk variables
        for key, value in defaults.items():
            if hasattr(self, key):
                var = getattr(self, key)
                var.set(value)

    def toggle_rank_options(self):
        """Disables or enables rank input fields based on checkbox states."""
        if self.find_both_ranks.get():
            self.rank_entry.config(state=tk.DISABLED)
            self.max_rank_cb.config(state=tk.DISABLED)
            self.use_max_rank.set(False)
        else:
            self.rank_entry.config(state=tk.NORMAL)
            self.max_rank_cb.config(state=tk.NORMAL)
            if self.use_max_rank.get():
                self.rank_entry.config(state=tk.DISABLED)

    def log_message(self, message):
        """Thread-safe method to append messages to the log widget."""
        def append():
            self.log_text.config(state=tk.NORMAL)
            self.log_text.insert(tk.END, message + "\n")
            self.log_text.config(state=tk.DISABLED)
            self.log_text.see(tk.END)
        self.after(0, append)

    def upload_file(self):
        """Opens a file dialog to select a .txt file and loads its content."""
        filepath = filedialog.askopenfilename(filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
        if not filepath: return
        try:
            self.source_filename = os.path.splitext(os.path.basename(filepath))[0]
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()
                self.mod_text.delete("1.0", tk.END)
                self.mod_text.insert("1.0", content)
                self.log_message(f"Loaded mods from {os.path.basename(filepath)}")
        except Exception as e:
            messagebox.showerror("File Read Error", f"Failed to read file.\n\nDetails: {e}")

    def initialize_api(self, force_refresh=False):
        self.generate_button.config(state=tk.DISABLED)
        self.refresh_button.config(state=tk.DISABLED)
        threading.Thread(target=self._initialize_api_thread, args=(force_refresh,), daemon=True).start()

    def _initialize_api_thread(self, force_refresh):
        if load_or_fetch_item_map(self.log_message, force_refresh):
            self.generate_button.config(state=tk.NORMAL)
        self.refresh_button.config(state=tk.NORMAL)

    def refresh_item_data(self):
        self.initialize_api(force_refresh=True)

    def start_processing(self):
        self.generate_button.config(state=tk.DISABLED)
        threading.Thread(target=self.run_calculation_thread, daemon=True).start()

    def run_calculation_thread(self):
        try:
            mods_text = self.mod_text.get("1.0", tk.END)
            mods_to_check = parse_mod_list(mods_text)
            if not mods_to_check:
                messagebox.showwarning("Input Error", "Please enter at least one mod name.")
                return

            rank_match = re.match(r'([<>=]*)(\s*)(\d+)', self.rank_input.get())
            if not self.use_max_rank.get() and not self.find_both_ranks.get() and not rank_match:
                messagebox.showwarning("Input Error", "Invalid rank format. Use formats like '=10', '>5', '0'.")
                return
            
            try: last_seen = int(self.last_seen_hours.get())
            except ValueError:
                messagebox.showwarning("Input Error", "Last seen hours must be a number.")
                return

            output_path = filedialog.asksaveasfilename(
                initialfile=f"{self.source_filename}.xlsx",
                defaultextension=".xlsx", 
                filetypes=[("Excel files", "*.xlsx")], 
                title="Save Excel Sheet As...")
            if not output_path:
                self.log_message("Save cancelled by user.")
                return

            rank_op = rank_match.group(1) if rank_match and rank_match.group(1) else '='
            rank_val = int(rank_match.group(3)) if rank_match else 0

            options = {
                'rank_operator': rank_op,
                'rank_value': rank_val,
                'use_max_rank': self.use_max_rank.get(),
                'find_both_ranks': self.find_both_ranks.get(),
                'include_offline': self.include_offline.get(),
                'last_seen_hours': last_seen,
                'sort_option': self.sort_option.get(),
                'include_link': self.include_link.get(),
                'include_seller': self.include_seller.get(),
                'include_reputation': self.include_reputation.get(),
                'include_quantity': self.include_quantity.get(),
                'include_last_seen': self.include_last_seen.get(),
                'include_lowest_price': self.include_lowest_price.get(),
                'include_highest_price': self.include_highest_price.get(),
                'calculate_total': self.calculate_total.get()
            }

            all_mod_data = []
            for mod in mods_to_check:
                data = fetch_mod_data(mod, options, self.log_message)
                if data:
                    if isinstance(data, list):
                        all_mod_data.extend(data)
                    else:
                        all_mod_data.append(data)
            
            sort_by = options['sort_option']
            if sort_by == "Alphabetical":
                all_mod_data.sort(key=lambda x: (x['Mod Name'], x['Desired Rank']))
            elif sort_by in ["Lowest Price", "Highest Price"]:
                def price_key(item):
                    price = item.get('Lowest Price')
                    return price if isinstance(price, (int, float)) else sys.maxsize
                all_mod_data.sort(key=price_key, reverse=(sort_by == "Highest Price"))

            create_excel_sheet(all_mod_data, output_path, options, self.log_message)
            
        except Exception as e:
            self.log_message(f"FATAL ERROR in processing thread: {traceback.format_exc()}")
        finally:
            self.generate_button.config(state=tk.NORMAL)

if __name__ == "__main__":
    app = WarframeMarketApp()
    app.mainloop()
