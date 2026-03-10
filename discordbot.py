import discord
from discord import app_commands
import os
import requests
import re
import json
from datetime import datetime, timedelta, timezone
from difflib import get_close_matches
import traceback
import configparser
import asyncio

# --- Constants ---
API_BASE_URL = "https://api.warframe.market/v1"
HEADERS = {'Platform': 'pc', 'Language': 'en'}
ITEM_MAP = {} # Cache for item name to URL mapping
CACHE_FILE = "item_data_cache.json"
TOKEN_FILE = "token.ini"
WATCHLIST_FILE = "watchlist.json"

# --- Helper & API Functions (Adapted from GUI) ---

def log_message(message):
    """Simple logger for console output."""
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}")

def load_or_fetch_item_map(force_refresh=False):
    """Loads the item map from a local cache or fetches it from the API."""
    global ITEM_MAP
    if not force_refresh and os.path.exists(CACHE_FILE):
        log_message(f"Loading item list from local cache: {CACHE_FILE}...")
        try:
            with open(CACHE_FILE, 'r', encoding='utf-8') as f:
                ITEM_MAP = json.load(f)
            log_message(f"Successfully loaded {len(ITEM_MAP)} items from cache.")
            return True
        except Exception as e:
            log_message(f"WARNING: Could not read cache file. Refetching. Error: {e}")

    log_message("Fetching fresh item list from Warframe.Market...")
    try:
        response = requests.get(f"{API_BASE_URL}/items", headers=HEADERS)
        response.raise_for_status()
        items = response.json()['payload']['items']
        
        ITEM_MAP = {item['item_name'].lower(): item for item in items if 'item_name' in item}
        log_message(f"DEBUG: Found {len(ITEM_MAP)} total items from the API.")
        
        if not ITEM_MAP:
            log_message("CRITICAL ERROR: The API item list is empty. Cannot proceed.")
            return False
        
        with open(CACHE_FILE, 'w', encoding='utf-8') as f:
            json.dump(ITEM_MAP, f, indent=4)
        log_message(f"Successfully saved item list to local cache: {CACHE_FILE}")
        return True
    except requests.exceptions.RequestException as e:
        log_message(f"ERROR: Could not fetch item list from API. Error: {e}")
        return False

def parse_mod_list(mod_string):
    """Parses the input string into a list of mods."""
    content = mod_string.replace('.', ',').replace('|', ',')
    mods = [mod.strip() for mod in re.split(r'[,\n]', content) if mod.strip()]
    return list(dict.fromkeys(mods))

def check_rank(order_rank, operator, target_rank):
    """Checks if an order's rank satisfies the user's criteria."""
    return order_rank == target_rank

def format_last_seen(last_seen_str):
    """Formats the ISO timestamp into a human-readable relative time."""
    if not last_seen_str: return "N/A"
    last_seen_dt = datetime.fromisoformat(last_seen_str.replace('Z', '+00:00'))
    delta = datetime.now(timezone.utc) - last_seen_dt
    seconds = delta.total_seconds()
    if seconds < 60: return f"{int(seconds)}s"
    if seconds < 3600: return f"{int(seconds / 60)}m"
    if seconds < 86400: return f"{int(seconds / 3600)}h"
    return f"{int(seconds / 86400)}d"

def fetch_mod_data(mod_name, online_only, last_seen_hours):
    """Fetches and filters order data for a specific mod."""
    item_info_from_map = ITEM_MAP.get(mod_name.lower())
    
    if not item_info_from_map:
        close_matches = get_close_matches(mod_name.lower(), ITEM_MAP.keys(), n=1, cutoff=0.6)
        if close_matches:
            best_match_key = close_matches[0]
            item_info_from_map = ITEM_MAP[best_match_key]
            original_casing_match = item_info_from_map['item_name']
            log_message(f"INFO: '{mod_name}' not found. Using best match: '{original_casing_match}'.")
            mod_name = original_casing_match
        else:
            log_message(f"WARNING: Item '{mod_name}' not found. Skipping.")
            return {'Mod Name': mod_name, 'Lowest Price': 'Not Found'}

    url_name = item_info_from_map['url_name']

    try:
        item_details_response = requests.get(f"{API_BASE_URL}/items/{url_name}", headers=HEADERS)
        item_details_response.raise_for_status()
        item_details = item_details_response.json()['payload']['item']['items_in_set'][0]

        if 'mod_max_rank' not in item_details:
            log_message(f"WARNING: '{mod_name}' is not a mod. Skipping.")
            return {'Mod Name': mod_name, 'Lowest Price': 'Not a mod'}

        orders_response = requests.get(f"{API_BASE_URL}/items/{url_name}/orders", headers=HEADERS)
        orders_response.raise_for_status()
        orders = orders_response.json()['payload']['orders']
        
        def get_price_for_rank(target_rank):
            valid_orders = []
            seen_cutoff = datetime.now(timezone.utc) - timedelta(hours=last_seen_hours)
            
            sell_orders = [o for o in orders if o['order_type'] == 'sell' and o.get('mod_rank') is not None]
            if online_only:
                sell_orders = [o for o in sell_orders if o['user']['status'] != 'offline']

            for order in sell_orders:
                try:
                    if datetime.fromisoformat(order['user']['last_seen'].replace('Z', '+00:00')) < seen_cutoff: continue
                    if not check_rank(order['mod_rank'], '=', target_rank): continue
                    valid_orders.append(order)
                except (ValueError, TypeError): continue
            
            if not valid_orders:
                return {'Mod Name': mod_name, 'Lowest Price': 'N/A', 'Rank': target_rank, 'URL': f"https://warframe.market/items/{url_name}"}

            cheapest_order = min(valid_orders, key=lambda o: o['platinum'])
            user = cheapest_order['user']
            
            is_online = user['status'] in ['ingame', 'online']
            
            return {
                'Mod Name': mod_name,
                'Rank': target_rank,
                'Lowest Price': cheapest_order['platinum'],
                'Seller': user['ingame_name'],
                'Rep': user['reputation'],
                'Qty': cheapest_order['quantity'],
                'Last Seen': f"🟢 Online" if is_online else f"🔴 {format_last_seen(user['last_seen'])}",
                'URL': f"https://warframe.market/items/{url_name}"
            }

        results = []
        max_rank = item_details.get('mod_max_rank', 10)
        results.append(get_price_for_rank(0))
        results.append(get_price_for_rank(max_rank))
        return results

    except Exception as e:
        log_message(f"ERROR for '{mod_name}': {traceback.format_exc()}")
        return {'Mod Name': mod_name, 'Lowest Price': 'Error'}

# --- Discord Bot Setup ---
def get_token():
    """Reads the token from token.ini."""
    if not os.path.exists(TOKEN_FILE):
        return None
    config = configparser.ConfigParser()
    config.read(TOKEN_FILE)
    return config.get('discord', 'token', fallback=None)

TOKEN = get_token()

class MyClient(discord.Client):
    def __init__(self, *, intents: discord.Intents):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        # FIX: Add the command group to the tree before syncing.
        # This is the reliable way to ensure slash commands are registered.
        self.tree.add_command(list_group)
        log_message("Command group 'list' added to the tree.")
        
        await self.tree.sync()
        log_message(f"Commands synced for {self.user}.")

intents = discord.Intents.default()
intents.messages = True
intents.message_content = True

client = MyClient(intents=intents)

@client.event
async def on_ready():
    log_message(f'Logged in as {client.user} (ID: {client.user.id})')
    log_message('------')
    load_or_fetch_item_map()
    client.loop.create_task(watchlist_checker())

def create_paginated_aligned_markdown(data, title, total_price, show_rep, show_qty):
    if not data:
        return [f"### {title}\nNo mods found for this category."]

    rows = []
    for item in data:
        row_data = {
            "Mod": {"raw": f"[{item.get('Mod Name', 'N/A')}](<{item.get('URL', '')}>)", "display": item.get('Mod Name', 'N/A')},
            "Price": {"raw": f"`Price: {item.get('Lowest Price', 'N/A')}p`", "display": f"Price: {item.get('Lowest Price', 'N/A')}p"},
            "Seller": {"raw": f"`/w {item.get('Seller', 'N/A')}`", "display": f"/w {item.get('Seller', 'N/A')}"},
        }
        if show_rep:
            row_data["Rep"] = {"raw": str(item.get('Rep', 'N/A')), "display": str(item.get('Rep', 'N/A'))}
        if show_qty:
            row_data["Qty"] = {"raw": str(item.get('Qty', 'N/A')), "display": str(item.get('Qty', 'N/A'))}
        row_data["Last Seen"] = {"raw": item.get('Last Seen', 'N/A'), "display": item.get('Last Seen', 'N/A')}
        rows.append(row_data)
    
    widths = {key: len(key) for key in rows[0].keys()}
    for row in rows:
        for key, value in row.items():
            widths[key] = max(widths[key], len(value['display']))

    pages = []
    page_header = f"### {title}\n"
    page_footer = f"\n**Total Price:** {total_price}p"
    
    current_page_content = ""
    for row in rows:
        line_parts = []
        for key in row.keys():
            raw_value = row[key]['raw']
            display_value = row[key]['display']
            padding_bonus = 2 if key in ["Mod", "Seller"] else 0
            padding = " " * (widths[key] - len(display_value) + padding_bonus)
            line_parts.append(f"{raw_value}{padding}")
        
        line = " | ".join(line_parts) + "\n"
        
        if len(page_header) + len(current_page_content) + len(line) + len(page_footer) > 2000:
            pages.append(f"{page_header}{current_page_content}")
            current_page_content = ""
        current_page_content += line
    
    if current_page_content or not pages:
        pages.append(f"{page_header}{current_page_content}{page_footer}")

    if len(pages) > 1:
        for i, page in enumerate(pages):
            page_number_text = f"*(Page {i+1}/{len(pages)})*\n"
            if len(page) + len(page_number_text) <= 2000:
                 pages[i] = page_number_text + page
    
    return pages

@client.tree.command(name="pricecheck", description="Checks the price of one or more mods on warframe.market")
@app_commands.describe(
    mods="A list of mods to price check, separated by commas or new lines.",
    online_only="Only include sellers who are currently online (default: False)",
    last_seen="Only include sellers seen in the last X hours (default: 24)",
    show_reputation="Show the seller's reputation (default: False)",
    show_quantity="Show the quantity of the item the seller has (default: False)"
)
async def pricecheck(interaction: discord.Interaction, mods: str, online_only: bool = False, last_seen: int = 24, show_reputation: bool = False, show_quantity: bool = False):
    await interaction.response.defer(thinking=True)
    
    mod_list = parse_mod_list(mods)
    if not mod_list:
        await interaction.followup.send("Please provide at least one mod name.", ephemeral=True)
        return

    all_mod_data = []
    for mod in mod_list:
        data = fetch_mod_data(mod, online_only, last_seen)
        if data:
            if isinstance(data, list):
                all_mod_data.extend(data)
            else:
                all_mod_data.append(data)

    rank_0_data = [d for d in all_mod_data if d.get('Rank') == 0]
    max_rank_data = [d for d in all_mod_data if d.get('Rank') != 0]

    rank_0_total = sum(d.get('Lowest Price', 0) for d in rank_0_data if isinstance(d.get('Lowest Price'), int))
    max_rank_total = sum(d.get('Lowest Price', 0) for d in max_rank_data if isinstance(d.get('Lowest Price'), int))

    is_first_message = True

    rank_0_pages = create_paginated_aligned_markdown(rank_0_data, "Rank 0 Mod Prices", rank_0_total, show_reputation, show_quantity)
    for page in rank_0_pages:
        if is_first_message:
            await interaction.followup.send(page)
            is_first_message = False
        else:
            await interaction.channel.send(page)

    max_rank_pages = create_paginated_aligned_markdown(max_rank_data, "Max Rank Mod Prices", max_rank_total, show_reputation, show_quantity)
    for page in max_rank_pages:
        if is_first_message:
            await interaction.followup.send(page)
            is_first_message = False
        else:
            await interaction.channel.send(page)

@client.tree.command(name="refresh_data", description="[Admin] Forces a refresh of the local item data cache from the API.")
@app_commands.default_permissions(administrator=True)
async def refresh_data(interaction: discord.Interaction):
    await interaction.response.defer(thinking=True, ephemeral=True)
    success = load_or_fetch_item_map(force_refresh=True)
    if success:
        await interaction.followup.send("Item data cache has been successfully refreshed.", ephemeral=True)
    else:
        await interaction.followup.send("Failed to refresh item data cache. Check the console for errors.", ephemeral=True)

# --- Watchlist Functionality ---
def load_watchlist():
    if not os.path.exists(WATCHLIST_FILE):
        return {}
    try:
        with open(WATCHLIST_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except json.JSONDecodeError:
        log_message("WARNING: Could not decode watchlist.json. Starting with an empty watchlist.")
        return {}

def save_watchlist(watchlist):
    with open(WATCHLIST_FILE, 'w', encoding='utf-8') as f:
        json.dump(watchlist, f, indent=4)

def get_cheapest_ingame_order(item_name):
    """Fetches the cheapest 'ingame' order for any rank of an item."""
    log_message(f"WATCHLIST: Searching for item '{item_name}'.")
    item_info = ITEM_MAP.get(item_name.lower())
    if not item_info:
        close_matches = get_close_matches(item_name.lower(), ITEM_MAP.keys(), n=1, cutoff=0.6)
        if close_matches:
            item_info = ITEM_MAP[close_matches[0]]
            log_message(f"WATCHLIST: No exact match for '{item_name}', found close match '{item_info['item_name']}'.")
        else:
            log_message(f"WATCHLIST: No match found for '{item_name}'.")
            return None

    url_name = item_info['url_name']
    try:
        response = requests.get(f"{API_BASE_URL}/items/{url_name}/orders", headers=HEADERS)
        response.raise_for_status()
        orders = response.json()['payload']['orders']

        ingame_sell_orders = [o for o in orders if o['order_type'] == 'sell' and o['user']['status'] == 'ingame']
        
        if not ingame_sell_orders:
            log_message(f"WATCHLIST: No 'ingame' sellers found for '{item_name}'.")
            return None

        cheapest_order = min(ingame_sell_orders, key=lambda o: o['platinum'])
        user = cheapest_order['user']
        
        log_message(f"WATCHLIST: Found cheapest 'ingame' seller for '{item_name}': {user['ingame_name']} at {cheapest_order['platinum']}p.")

        return {
            'price': cheapest_order['platinum'],
            'seller': user['ingame_name'],
            'item_name': item_info['item_name']
        }
    except Exception as e:
        log_message(f"WATCHLIST ERROR for {item_name}: {e}")
        return None

async def watchlist_checker():
    await client.wait_until_ready()
    while not client.is_closed():
        await asyncio.sleep(60) # Check every 60 seconds
        watchlist = load_watchlist()
        if not watchlist:
            continue

        unique_items = set()
        for user_items in watchlist.values():
            for item_name in user_items.keys():
                unique_items.add(item_name)
        
        if not unique_items:
            continue
            
        log_message(f"WATCHLIST: Starting check for {len(unique_items)} unique items...")

        for item_name in unique_items:
            order_data = get_cheapest_ingame_order(item_name)
            await asyncio.sleep(2) # To respect API rate limits

            if order_data:
                found_price = order_data['price']
                seller_name = order_data['seller']
                correct_item_name = order_data['item_name']
                
                for user_id, user_items in list(watchlist.items()):
                    actual_key = next((k for k in user_items if k.lower() == item_name.lower()), None)
                    if actual_key:
                        target_price = user_items[actual_key]['price']
                        
                        if found_price <= target_price:
                            channel_id = user_items[actual_key]['channel_id']
                            item_uid = user_items[actual_key]['uid']
                            channel = client.get_channel(channel_id)
                            if channel:
                                try:
                                    log_message(f"WATCHLIST: Found a deal for user {user_id} on '{correct_item_name}'. Notifying...")
                                    # FIX: Changed notification to request removal by UID
                                    await channel.send(f"<@{user_id}> **{correct_item_name}** is available for **{found_price}p** from `/w {seller_name}`! (Your target: {target_price}p). To remove this alert, type `yes {item_uid}`.")
                                except discord.Forbidden:
                                    log_message(f"WATCHLIST ERROR: Could not send message to channel {channel_id}. Missing permissions.")
                                except Exception as e:
                                    log_message(f"WATCHLIST ERROR: An error occurred sending notification: {e}")
        log_message("WATCHLIST: Check complete.")


@client.tree.command(name="notify", description="Adds items to your price watchlist.")
@app_commands.describe(items="Items and prices, e.g., 'Primed Continuity 100, Vitality 5'")
async def notify(interaction: discord.Interaction, items: str):
    await interaction.response.defer(ephemeral=True)
    watchlist = load_watchlist()
    user_id = str(interaction.user.id)
    
    if user_id not in watchlist:
        watchlist[user_id] = {}

    parsed_items = re.findall(r'([^,]+?)\s+(\d+)', items)
    
    if not parsed_items:
        await interaction.followup.send("Invalid format. Please use 'item name price, item2 price2'.", ephemeral=True)
        return

    added_items_log = []
    
    current_max_uid = 0
    if user_id in watchlist:
        for item_data in watchlist[user_id].values():
            if item_data.get('uid', 0) > current_max_uid:
                current_max_uid = item_data['uid']

    for item_name, price in parsed_items:
        item_name = item_name.strip()
        current_max_uid += 1
        new_uid = current_max_uid
        
        watchlist[user_id][item_name] = {
            'price': int(price), 
            'channel_id': interaction.channel_id,
            'uid': new_uid
        }
        added_items_log.append(f"'{item_name}' at {price}p (UID: {new_uid})")

    save_watchlist(watchlist)
    log_message(f"NOTIFY: User {interaction.user.name} ({user_id}) added to watchlist: {', '.join(added_items_log)}")
    await interaction.followup.send(f"Added to your watchlist: {', '.join(added_items_log)}", ephemeral=True)

@client.tree.command(name="vlist", description="View your current watchlist.")
async def view_list(interaction: discord.Interaction):
    watchlist = load_watchlist()
    user_id = str(interaction.user.id)

    if user_id not in watchlist or not watchlist[user_id]:
        await interaction.response.send_message("Your watchlist is empty.", ephemeral=True)
        return

    embed = discord.Embed(title=f"{interaction.user.display_name}'s Watchlist", color=discord.Color.blue())
    
    description = ""
    # Sort by UID for consistent display
    sorted_items = sorted(watchlist[user_id].items(), key=lambda item: item[1]['uid'])
    
    for item_name, data in sorted_items:
        description += f"**{item_name}** - Price: `{data['price']}p` - UID: `{data['uid']}`\n"
        
    embed.description = description
    await interaction.response.send_message(embed=embed, ephemeral=True)

# Define the command group in the global scope
list_group = app_commands.Group(name="list", description="Manage your watchlist.")

@list_group.command(name="clear", description="Clear your entire watchlist.")
async def list_clear(interaction: discord.Interaction):
    watchlist = load_watchlist()
    user_id = str(interaction.user.id)

    if user_id in watchlist:
        del watchlist[user_id]
        save_watchlist(watchlist)
        log_message(f"LIST CLEAR: User {interaction.user.name} ({user_id}) cleared their watchlist.")
        await interaction.response.send_message("Your watchlist has been cleared.", ephemeral=True)
    else:
        await interaction.response.send_message("Your watchlist is already empty.", ephemeral=True)

@list_group.command(name="del", description="Delete a specific item from your watchlist by its UID.")
@app_commands.describe(uid="The UID of the item to delete from your watchlist.")
async def list_del(interaction: discord.Interaction, uid: int):
    watchlist = load_watchlist()
    user_id = str(interaction.user.id)

    if user_id not in watchlist:
        await interaction.response.send_message("Your watchlist is empty.", ephemeral=True)
        return

    item_to_remove = None
    for item_name, data in watchlist[user_id].items():
        if data.get('uid') == uid:
            item_to_remove = item_name
            break
    
    if item_to_remove:
        del watchlist[user_id][item_to_remove]
        if not watchlist[user_id]: # If the list becomes empty, remove the user ID
             del watchlist[user_id]
        save_watchlist(watchlist)
        log_message(f"LIST DEL: User {interaction.user.name} ({user_id}) removed UID {uid} ('{item_to_remove}') from their watchlist.")
        await interaction.response.send_message(f"Removed **{item_to_remove}** (UID: {uid}) from your watchlist.", ephemeral=True)
    else:
        await interaction.response.send_message(f"Could not find an item with UID `{uid}` in your watchlist.", ephemeral=True)

@client.event
async def on_message(message):
    if message.author == client.user:
        return

    if message.content.lower().startswith('yes '):
        # FIX: Parse for a UID (number) instead of an item name (string)
        uid_str = message.content[4:].strip()
        if not uid_str.isdigit():
            return # Ignore if it's not a number

        try:
            uid_to_remove = int(uid_str)
        except ValueError:
            return # Ignore if it's not a valid integer

        watchlist = load_watchlist()
        user_id = str(message.author.id)
        
        if user_id in watchlist:
            item_key_to_remove = None
            # Find the item key associated with the UID
            for item_key, item_data in watchlist[user_id].items():
                if item_data.get('uid') == uid_to_remove:
                    item_key_to_remove = item_key
                    break
            
            if item_key_to_remove:
                log_message(f"ON_MESSAGE: User {message.author.name} ({user_id}) is removing '{item_key_to_remove}' via 'yes {uid_to_remove}'.")
                del watchlist[user_id][item_key_to_remove]
                if not watchlist[user_id]:
                    del watchlist[user_id]
                
                save_watchlist(watchlist)
                await message.channel.send(f"Removed **{item_key_to_remove}** (UID: {uid_to_remove}) from your watchlist.")

if __name__ == "__main__":
    if TOKEN is None:
        print(f"ERROR: Could not find token in {TOKEN_FILE}. Please create the file with the following format:")
        print("[discord]")
        print("token = YOUR_BOT_TOKEN_HERE")
    else:
        client.run(TOKEN)