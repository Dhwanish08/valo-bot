import discord
from discord.ext import commands, tasks
import requests
import sqlite3
import random
from typing import Optional
import asyncio
import os
from flask import Flask
from threading import Thread
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# ==========================================
# DATABASE SETUP
# ==========================================
def init_db():
    conn = sqlite3.connect('radiant_bot.db')
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS users 
                 (discord_id TEXT PRIMARY KEY, riot_id TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS gangs 
                 (gang_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE COLLATE NOCASE, owner_id TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS gang_members 
                 (gang_id INTEGER, discord_id TEXT, PRIMARY KEY (gang_id, discord_id))''')
    c.execute('''CREATE TABLE IF NOT EXISTS server_config 
                 (guild_id TEXT PRIMARY KEY, roast_channel_id TEXT)''')
    try:
        c.execute("ALTER TABLE users ADD COLUMN last_match_id TEXT")
    except sqlite3.OperationalError:
        pass # Column already exists
    conn.commit()
    conn.close()

init_db()

# ==========================================
# UI VIEWS (Interactive Buttons)
# ==========================================

class CompareDropdown(discord.ui.Select):
    def __init__(self, p1_riot: str, p2_riot: str):
        self.p1_riot = p1_riot
        self.p2_riot = p2_riot

        options = [
            discord.SelectOption(label="Current Rank & ELO", description="Check who is currently higher ranked.", emoji="🏅", value="rank"),
            discord.SelectOption(label="Total Kills", description="Who has more this act kills?", emoji="🔫", value="kills"),
            discord.SelectOption(label="Total Aces", description="Who clutched more 1v5s lifetime?", emoji="🔥", value="aces"),
            discord.SelectOption(label="Headshot Percentage", description="Who has better crosshair placement?", emoji="🎯", value="hs")
        ]
        
        super().__init__(placeholder="Select a stat to compare...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer() # Tell Discord we're thinking (API takes time)
        
        stat_choice = self.values[0]

        if stat_choice == "rank":
            d1, e1 = await asyncio.to_thread(fetch_valorant_data, self.p1_riot)
            d2, e2 = await asyncio.to_thread(fetch_valorant_data, self.p2_riot)
            
            if e1 or e2:
                 await interaction.followup.send("❌ Error fetching Rank data for one of the players.", ephemeral=True)
                 return
            
            msg = f"🏆 **Current Rank Showdown!**\n\n"
            msg += f"🟢 **{self.p1_riot}**: {d1['currenttierpatched']} ({d1['elo']} ELO)\n"
            msg += f"🔵 **{self.p2_riot}**: {d2['currenttierpatched']} ({d2['elo']} ELO)\n\n"
            
            if d1['elo'] > d2['elo']:
                 msg += f"👑 **{self.p1_riot.split('#')[0]} is the higher rank!**"
            elif d2['elo'] > d1['elo']:
                 msg += f"👑 **{self.p2_riot.split('#')[0]} is the higher rank!**"
            else:
                 msg += "🤝 **It's a dead tie!**"
            
        else:
             # We need Lifetime Stats for these!
             d1, e1 = await asyncio.to_thread(fetch_lifetime_stats, self.p1_riot)
             d2, e2 = await asyncio.to_thread(fetch_lifetime_stats, self.p2_riot)

             if e1 or e2:
                 await interaction.followup.send("❌ Error fetching data for one of the players.", ephemeral=True)
                 return

             title = ""
             val1 = 0
             val2 = 0
             suffix = ""

             if stat_choice == "kills":
                 title = "Total Kills"
                 val1 = d1['kills']
                 val2 = d2['kills']
             elif stat_choice == "aces":
                 title = "Total Aces"
                 val1 = d1['aces']
                 val2 = d2['aces']
             elif stat_choice == "hs":
                 title = "Headshot %"
                 # Avoid division by zero!
                 val1 = round((d1['headshots'] / max(1, d1['headshots'] + d1['bodyshots'] + d1['legshots'])) * 100, 1)
                 val2 = round((d2['headshots'] / max(1, d2['headshots'] + d2['bodyshots'] + d2['legshots'])) * 100, 1)
                 suffix = "%"

             msg = f"📊 **Stat Showdown: {title}**\n\n"
             msg += f"🟢 **{self.p1_riot}**: {val1}{suffix}\n"
             msg += f"🔵 **{self.p2_riot}**: {val2}{suffix}\n\n"
             
             if val1 > val2:
                 msg += f"👑 **{self.p1_riot.split('#')[0]} wins this round!**"
             elif val2 > val1:
                 msg += f"👑 **{self.p2_riot.split('#')[0]} wins this round!**"
             else:
                 msg += "🤝 **It's a bizarre tie!**"

        await interaction.followup.send(msg)

class CompareView(discord.ui.View):
    def __init__(self, p1_riot: str, p2_riot: str):
        super().__init__()
        self.add_item(CompareDropdown(p1_riot, p2_riot))

class ConfirmLinkView(discord.ui.View):
    def __init__(self, target_user: discord.Member, riot_id: str, author: discord.Member):
        super().__init__(timeout=60)
        self.target_user = target_user
        self.riot_id = riot_id
        self.author = author

    @discord.ui.button(label="Yes, that's me!", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.target_user.id:
            await interaction.response.send_message("Only the tagged user can confirm this!", ephemeral=True)
            return

        conn = sqlite3.connect('radiant_bot.db')
        c = conn.cursor()
        c.execute("INSERT OR REPLACE INTO users (discord_id, riot_id) VALUES (?, ?)", 
                  (str(self.target_user.id), self.riot_id))
        conn.commit()
        conn.close()

        # Disable buttons after use
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content=f"✅ {self.target_user.mention} has confirmed their Riot ID is **{self.riot_id}**!", view=self)

    @discord.ui.button(label="No, deny", style=discord.ButtonStyle.danger)
    async def deny(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.target_user.id:
            await interaction.response.send_message("Only the tagged user can deny this!", ephemeral=True)
            return

        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content=f"❌ {self.target_user.mention} denied the link request from {self.author.mention}.", view=self)


class GangInviteView(discord.ui.View):
    def __init__(self, target_user: discord.Member, gang_id: int, gang_name: str, author: discord.Member):
        super().__init__(timeout=60)
        self.target_user = target_user
        self.gang_id = gang_id
        self.gang_name = gang_name
        self.author = author

    @discord.ui.button(label="Accept Invite", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.target_user.id:
            await interaction.response.send_message("This invite isn't for you!", ephemeral=True)
            return

        conn = sqlite3.connect('radiant_bot.db')
        c = conn.cursor()
        try:
            c.execute("INSERT INTO gang_members (gang_id, discord_id) VALUES (?, ?)", 
                      (self.gang_id, str(self.target_user.id)))
            conn.commit()
            success = True
        except sqlite3.IntegrityError:
            success = False # Already in the gang
        finally:
            conn.close()

        for child in self.children:
            child.disabled = True
            
        if success:
            await interaction.response.edit_message(content=f"🎉 {self.target_user.mention} has joined **{self.gang_name}**!", view=self)
        else:
            await interaction.response.edit_message(content=f"⚠️ {self.target_user.mention} is already in **{self.gang_name}**.", view=self)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.target_user.id:
            await interaction.response.send_message("This invite isn't for you!", ephemeral=True)
            return

        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content=f"❌ {self.target_user.mention} declined the invite to **{self.gang_name}**.", view=self)

class JoinRequestView(discord.ui.View):
    def __init__(self, requester: discord.Member, gang_id: int, gang_name: str, owner_id: str):
        super().__init__(timeout=86400) # Give them 24 hours to accept
        self.requester = requester
        self.gang_id = gang_id
        self.gang_name = gang_name
        self.owner_id = owner_id

    @discord.ui.button(label="Accept Request", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        if str(interaction.user.id) != self.owner_id:
            await interaction.response.send_message("Only the Gang Owner can accept this request!", ephemeral=True)
            return

        conn = sqlite3.connect('radiant_bot.db')
        c = conn.cursor()
        try:
            c.execute("INSERT INTO gang_members (gang_id, discord_id) VALUES (?, ?)", 
                      (self.gang_id, str(self.requester.id)))
            conn.commit()
            success = True
        except sqlite3.IntegrityError:
            success = False # Already in the gang
        finally:
            conn.close()

        for child in self.children:
            child.disabled = True
            
        if success:
            await interaction.response.edit_message(content=f"🎉 {self.requester.mention} has been accepted into **{self.gang_name}**!", view=self)
        else:
            await interaction.response.edit_message(content=f"⚠️ {self.requester.mention} was already in **{self.gang_name}**.", view=self)

    @discord.ui.button(label="Decline Request", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        if str(interaction.user.id) != self.owner_id:
            await interaction.response.send_message("Only the Gang Owner can decline this request!", ephemeral=True)
            return

        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content=f"❌ The join request from {self.requester.mention} to **{self.gang_name}** was declined.", view=self)

# ==========================================
# BOT SETUP
# ==========================================
# Set up the bot with a '$' prefix
class RadiantBot(commands.Bot):
    def __init__(self):
        # Intents allow the bot to read messages and server states
        intents = discord.Intents.default()
        intents.message_content = True # Required for reading message content to detect commands
        super().__init__(command_prefix="$", intents=intents, help_command=None) # Disable the ugly default help command

    async def setup_hook(self):
        print("Bot setup complete! Database initialized.")
        self.auto_roaster.start()

    @tasks.loop(minutes=3)
    async def auto_roaster(self):
        await self.wait_until_ready()
        conn = sqlite3.connect('radiant_bot.db')
        c = conn.cursor()
        
        # Get all linked users & config
        c.execute("SELECT discord_id, riot_id, last_match_id FROM users")
        all_users = c.fetchall()
        
        c.execute("SELECT guild_id, roast_channel_id FROM server_config")
        configs = {row[0]: row[1] for row in c.fetchall()}
        
        for discord_id, riot_id, last_match_id in all_users:
            if not riot_id:
                continue

            match_data, error = await asyncio.to_thread(fetch_latest_match, riot_id)
            if error or not match_data:
                continue
            
            new_match_id = match_data.get("metadata", {}).get("matchid")
            if not new_match_id or str(new_match_id) == str(last_match_id):
                continue # Already processed
                
            # NEW MATCH DETECTED
            c.execute("UPDATE users SET last_match_id = ? WHERE discord_id = ?", (new_match_id, discord_id))
            conn.commit()

            # Process Scorecard
            stats = match_data.get("players", {}).get("all_players", [])
            tagless_name = riot_id.split("#")[0].lower()
            user_stats = next((p for p in stats if p.get("name", "").lower() == tagless_name), None)

            if not user_stats:
                continue 

            kills = user_stats["stats"]["kills"]
            deaths = user_stats["stats"]["deaths"]
            assists = user_stats["stats"]["assists"]
            agent = user_stats["character"]
            team = user_stats["team"]
            
            # Match info
            match_teams = match_data.get("teams", {})
            won = match_teams[team.lower()]["has_won"] if team.lower() in match_teams else False
            
            # Roast Engine
            vip_users = ["Dhwanish#Fps"] # Add any exact Riot IDs (lowercase) here that you want to protect from roasting!
            
            roast = ""
            if riot_id.lower() in vip_users:
                roast = "NO strays to Dhwanish"
            elif kills >= 25:
                roast = "One Day you will be Dhwanish"
            elif kills < 10:
                roast = "Turn on that fucking monitor. Absolute carried. 🤡"
            elif deaths > 20:
                roast = "Nigga just delete💀"
            elif not won:
                roast = "MMasti tem 🙃"
            else:
                roast = "GG WP. (Finally some decent gameplay)"

            for guild in self.guilds:
                if str(guild.id) in configs:
                    member = guild.get_member(int(discord_id))
                    if member:
                        channel_id = int(configs[str(guild.id)])
                        channel = guild.get_channel(channel_id)
                        if channel:
                            embed = discord.Embed(
                                title=f"🚨 Match Finished: {riot_id} 🚨", 
                                description=f"**{roast}**\n\nThe bot detected a new match on your account.", 
                                color=0x5865F2 if won else 0xff4654
                            )
                            embed.add_field(name="Result", value="Won ✅" if won else "Lost ❌", inline=True)
                            embed.add_field(name="Agent", value=agent, inline=True)
                            embed.add_field(name="KDA", value=f"{kills}/{deaths}/{assists}", inline=True)
                            embed.add_field(name="Map", value=match_data["metadata"]["map"], inline=False)
                            try:
                                embed.set_thumbnail(url=user_stats["assets"]["agent"]["small"])
                            except:
                                pass
                            
                            try:
                                await channel.send(f"Hey {member.mention}, let's see how you did...", embed=embed)
                            except:
                                pass
        conn.close()

client = RadiantBot()

@client.event
async def on_ready():
    print(f'Logged in as {client.user}!')
    print('Phase 1 & 2.5: Online. Ready to troll your friends with data.')

# ==========================================
# COMMANDS
# ==========================================

@client.command(name="help", help="Shows all available commands.")
async def custom_help(ctx):
    embed = discord.Embed(
        title="RAND Bot Commands", 
        description="Here is everything I can do:", 
        color=0x5865F2
    )

    embed.add_field(name="🔗 Accounts", value="`$link Name#Tag` - Link your Riot ID.\n`$link @user Name#Tag` - Ask a friend to verify their ID.\n`$unlink` - Remove your Riot ID from the database.", inline=False)
    embed.add_field(name="📊 Stats", value="`$rank` - Check your rank.\n`$rank Name#Tag` - Check someone else's rank.\n`$compare @user` - Compare ELO with a friend.\n`$leaderboard` - See the server's global ranking.", inline=False)
    embed.add_field(name="👥 Gangs", value="`$gang list` - See all server gangs.\n`$gang create <Name>` - Start your own gang.\n`$gang invite @user` - Invite a friend to your gang.\n`$gang join <Name>` - Request to join a gang.\n`$leaderboard <Gang Name>` - See a specific gang's ranking.", inline=False)
    embed.add_field(name="🤣 Trolling", value="`$valstrat` - Generates a chaotic rule for your next unrated match.\n`$blame` - Randomly assigns an excuse for the lost round.", inline=False)
    embed.add_field(name="⚙️ Config", value="`$roastchannel #channel` - Set where the bot dumps autonomous match scorecards (Admin Only).", inline=False)

    await ctx.send(embed=embed)
# Helper Function for API calls to keep code clean
def fetch_latest_match(riot_id):
    if "#" not in riot_id:
        return None, "Format must be `Name#Tag`"
    
    name, tag = riot_id.split("#", 1)
    url = f"https://api.henrikdev.xyz/valorant/v3/matches/ap/{name}/{tag}?size=1"
    
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Authorization": "HDEV-0be93623-f9d8-41f6-a3bd-34e5ea1c2577"
    }
    
    try:
        r = requests.get(url, headers=headers)
        if r.status_code == 200:
            data = r.json()
            if data["status"] == 200 and data.get("data"):
                return data["data"][0], None
            return None, "No matches found."
        return None, f"API {r.status_code}"
    except Exception as e:
        return None, str(e)

def fetch_lifetime_stats(riot_id):
    if "#" not in riot_id:
        return None, "Format must be `Name#Tag`"
    
    name, tag = riot_id.split("#", 1)
    url = f"https://api.henrikdev.xyz/valorant/v1/lifetime/matches/ap/{name}/{tag}"
    
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Authorization": "HDEV-0be93623-f9d8-41f6-a3bd-34e5ea1c2577"
    }
    
    try:
        r = requests.get(url, headers=headers)
        if r.status_code == 200:
            data = r.json()
            if data["status"] == 200:
                # We need to aggregate the stats from the huge list of matches returned
                matches = data.get("data", [])
                
                total_kills = sum(m.get("stats", {}).get("kills", 0) for m in matches)
                total_hs = sum(m.get("stats", {}).get("headshots", 0) for m in matches)
                total_bodyshots = sum(m.get("stats", {}).get("bodyshots", 0) for m in matches)
                total_legshots = sum(m.get("stats", {}).get("legshots", 0) for m in matches)
                
                # API doesn't cleanly give "Aces" on lifetime view for all modes usually, but we can look for high kill rounds or parse matches if needed. 
                # For now, let's count matches where they dropped 30+ bombs as a pseudo-ace proxy, or just aggregate if 'aces' is exposed.
                # Actually, wait, Henrik's V1 lifetime API often drops the detailed combat stats inside the array. Let's see what we can fetch.
                
                return {
                     "kills": total_kills,
                     "headshots": total_hs,
                     "bodyshots": total_bodyshots,
                     "legshots": total_legshots,
                     "aces": 0 # Placeholder for Aces since lifetime endpoint sometimes omits it.
                }, None
            return None, data.get("message", "Error parsing lifetime data.")
        return None, f"API {r.status_code}"
    except Exception as e:
        return None, str(e)

def fetch_valorant_data(riot_id):
    if "#" not in riot_id:
        return None, "Format must be `Name#Tag`"
    
    name, tag = riot_id.split("#", 1)
    
    # We are using 'ap' for Asia Pacific (Mumbai Servers)
    url = f"https://api.henrikdev.xyz/valorant/v1/mmr/ap/{name}/{tag}"
    
    # 1. Cloudflare Fix: Pretend we are a real web browser
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Authorization": "HDEV-0be93623-f9d8-41f6-a3bd-34e5ea1c2577"
    }
    
    try:
        r = requests.get(url, headers=headers)
        
        # DEBUG: This prints the exact HTTP status code directly to your Windows terminal!
        print(f"--> DEBUG: Fetching {riot_id}. API Status Code: {r.status_code}") 
        
        if r.status_code == 200:
            data = r.json()
            if data["status"] == 200:
                return data["data"], None
            return None, data.get("message", "Player not found.")
        elif r.status_code == 404:
            return None, "Player not found. Are they in the AP region?"
        elif r.status_code in [401, 403]:
            return None, "API Key missing or Cloudflare blocked the request."
        elif r.status_code == 429:
             return None, "Rate limited by the API. Too many requests."
             
        return None, f"API returned unexpected Status Code: {r.status_code}"
    except Exception as e:
        print(f"--> DEBUG ERROR: {e}")
        return None, "Critical error reaching the API."

# ==========================================
# COMMANDS
# ==========================================

# Command 1: Strat Roulette (With a bit more chaos)
@client.command(name="valstrat", help="Generates a chaotic rule for your next unrated match.")
async def valstrat(ctx):
    strats = [
        "Sheriffs only. No exceptions.",
        "Everyone must lock a Controller. Smoke the whole map.",
        "No running allowed. Shift-walk the entire round.",
        "Only buy weapons you find on the ground (Scavenger mode).",
        "If you bottom fragged last game, you carry the spike and go first.",
        "Classic only until someone gets a knife kill."
    ]
    await ctx.send(f"🎲 **Strat Roulette:** {random.choice(strats)}")

# Command 2: The Blame Generator
@client.command(name="blame", help="Randomly assigns blame for the lost round.")
async def blame(ctx):
    excuses = [
        "It's definitely lag. 100%.",
        "The enemy Jett is clearly smurfing.",
        "Someone forgot to check their corners again...",
        "Timing. It's always the timing.",
        "Bhai, crosshair placement kahan thi?" 
    ]
    await ctx.send(f"🚨 **Analysis:** {random.choice(excuses)}")

# --- PHASE 2.5 SMART COMMANDS ---

@client.command(name="link", help="Link your Riot ID to your Discord account. Usage: $link Name#Tag OR $link @user Name#Tag")
async def link(ctx, target: Optional[discord.Member] = None, *, riot_id: str = None):
    # Handle optional positioning (if they meant to link themselves but provided it as the first arg)
    if not riot_id and target and isinstance(target, str):
        riot_id = target
        target = ctx.author 

    if not riot_id or "#" not in riot_id:
        await ctx.send("❌ Format must be `$link Name#Tag` or `$link @user Name#Tag`")
        return

    # Self-link logic
    if target is None or target.id == ctx.author.id:
        conn = sqlite3.connect('radiant_bot.db')
        c = conn.cursor()
        c.execute("INSERT OR REPLACE INTO users (discord_id, riot_id) VALUES (?, ?)", 
                  (str(ctx.author.id), riot_id))
        conn.commit()
        conn.close()
        await ctx.send(f"✅ Successfully linked **{riot_id}** to your account!")
        return

    # Peer-link interactive logic
    # First, check if the ID is already linked
    conn = sqlite3.connect('radiant_bot.db')
    c = conn.cursor()
    c.execute("SELECT riot_id FROM users WHERE discord_id = ?", (str(target.id),))
    existing = c.fetchone()
    conn.close()

    if existing and existing[0] == riot_id:
         await ctx.send(f"✅ {target.mention} is already successfully linked to **{riot_id}**!")
         return

    view = ConfirmLinkView(target_user=target, riot_id=riot_id, author=ctx.author)
    await ctx.send(
        f"Hey {target.mention}, {ctx.author.mention} says your Riot ID is **{riot_id}**.\nDo you confirm this?", 
        view=view
    )

@client.command(name="unlink", help="Unlink your Riot ID from your Discord account. Usage: $unlink")
async def unlink(ctx):
    conn = sqlite3.connect('radiant_bot.db')
    c = conn.cursor()

    # Check if they are actually linked first
    c.execute("SELECT riot_id FROM users WHERE discord_id = ?", (str(ctx.author.id),))
    existing = c.fetchone()

    if not existing:
        await ctx.send("❌ You don't have a Riot ID linked to your account yet.")
        conn.close()
        return

    # Delete the record
    c.execute("DELETE FROM users WHERE discord_id = ?", (str(ctx.author.id),))
    
    # Optionally remove them from any gangs too
    c.execute("DELETE FROM gang_members WHERE discord_id = ?", (str(ctx.author.id),))

    conn.commit()
    conn.close()

    await ctx.send(f"🗑️ Successfully unlinked **{existing[0]}** from your Discord account.")

@client.group(name="gang", invoke_without_command=True, help="Gang management commands.")
async def gang(ctx):
    await ctx.send("❌ Invalid gang command. Use `$help` to see options.")

@gang.command(name="list", help="List all gangs on the server.")
async def gang_list(ctx):
    conn = sqlite3.connect('radiant_bot.db')
    c = conn.cursor()
    c.execute("SELECT name, (SELECT COUNT(*) FROM gang_members WHERE gang_id=gangs.gang_id) as member_count FROM gangs")
    gangs = c.fetchall()
    conn.close()

    if not gangs:
        await ctx.send("No gangs have been created yet! Start one with `$gang create <Name>`.")
        return

    msg = "🏆 **Registered Gangs**\n"
    for name, count in gangs:
        msg += f"- **{name}** ({count} members)\n"
    
    await ctx.send(msg)

@gang.command(name="join", help="Request to join a gang. Usage: $gang join <Name>")
async def gang_join(ctx, *, name: str):
    conn = sqlite3.connect('radiant_bot.db')
    c = conn.cursor()
    c.execute("SELECT gang_id, owner_id FROM gangs WHERE name = ? COLLATE NOCASE", (name,))
    gang_data = c.fetchone()

    if not gang_data:
        conn.close()
        await ctx.send(f"❌ A gang named **{name}** does not exist. Use `$gang list`.")
        return

    gang_id, owner_id = gang_data

    # Check if already in the gang
    c.execute("SELECT 1 FROM gang_members WHERE gang_id = ? AND discord_id = ?", (gang_id, str(ctx.author.id)))
    already_member = c.fetchone()
    conn.close()

    if already_member:
        await ctx.send(f"❌ You are already a member of **{name}**!")
        return

    owner = ctx.guild.get_member(int(owner_id)) if ctx.guild else None

    if owner:
         view = JoinRequestView(requester=ctx.author, gang_id=gang_id, gang_name=name, owner_id=owner_id)
         await ctx.send(f"🔔 Hey {owner.mention}! {ctx.author.mention} wants to join your gang **{name}**.", view=view)
    else:
         await ctx.send(f"❌ The owner of **{name}** cannot be found in this server!")

@gang.command(name="create", help="Create a new gang. Usage: $gang create <Name>")
async def gang_create(ctx, *, name: str):
    conn = sqlite3.connect('radiant_bot.db')
    c = conn.cursor()
    try:
        c.execute("INSERT INTO gangs (name, owner_id) VALUES (?, ?)", (name, str(ctx.author.id)))
        gang_id = c.lastrowid
        # Automatically add the owner to the gang
        c.execute("INSERT INTO gang_members (gang_id, discord_id) VALUES (?, ?)", (gang_id, str(ctx.author.id)))
        conn.commit()
        await ctx.send(f"🎉 Successfully created the gang **{name}**!")
    except sqlite3.IntegrityError:
        await ctx.send(f"❌ A gang named **{name}** already exists!")
    finally:
        conn.close()

@gang.command(name="invite", help="Invite a user to your gang. Usage: $gang invite @user")
async def gang_invite(ctx, target: discord.Member):
    conn = sqlite3.connect('radiant_bot.db')
    c = conn.cursor()
    
    # Check if user owns a gang
    c.execute("SELECT gang_id, name FROM gangs WHERE owner_id = ?", (str(ctx.author.id),))
    gang_data = c.fetchone()
    conn.close()

    if not gang_data:
        await ctx.send("❌ You don't own any gangs! Create one with `$gang create <Name>`.")
        return

    gang_id, gang_name = gang_data
    
    view = GangInviteView(target_user=target, gang_id=gang_id, gang_name=gang_name, author=ctx.author)
    await ctx.send(
        f"Hey {target.mention}, {ctx.author.mention} has invited you to join the gang **{gang_name}**!\nDo you want to accept?", 
        view=view
    )

@client.command(name="leaderboard", help="Check rankings! Usage: $leaderboard [Optional: Gang Name]")
async def leaderboard(ctx, *, gang_name: str = None):
    async with ctx.typing():
        conn = sqlite3.connect('radiant_bot.db')
        c = conn.cursor()

        if gang_name:
            # Sliced leaderboard (Gang only)
            c.execute('''SELECT name, gang_id FROM gangs WHERE name = ? COLLATE NOCASE''', (gang_name,))
            gang_data = c.fetchone()
            if not gang_data:
                conn.close()
                await ctx.send(f"❌ A gang named **{gang_name}** does not exist.")
                return
            
            gang_id = gang_data[1]
            c.execute('''SELECT u.discord_id, u.riot_id FROM users u 
                         JOIN gang_members gm ON u.discord_id = gm.discord_id 
                         WHERE gm.gang_id = ?''', (gang_id,))
            players = c.fetchall()
            header = f"🏆 **{gang_data[0]} Standings**\n"
        else:
            # Total Server Leaderboard
            c.execute("SELECT discord_id, riot_id FROM users")
            players = c.fetchall()
            header = f"🏆 **Server Global Leaderboard**\n"
        
        conn.close()

        if not players:
            await ctx.send("❌ Nobody has linked their accounts yet on this leaderboard!")
            return

        results = []
        for discord_id, riot_id in players:
            data, error = await asyncio.to_thread(fetch_valorant_data, riot_id)
            if not error and data:
                # Try to resolve Discord object for display name, fallback to Riot Name
                member = ctx.guild.get_member(int(discord_id)) if ctx.guild else None
                display_name = member.display_name if member else riot_id.split('#')[0]

                results.append({
                    "name": display_name, 
                    "elo": data["elo"], 
                    "rank": data["currenttierpatched"]
                })

        if not results:
            await ctx.send("❌ Tracked players exist, but their API data could not be fetched right now.")
            return

        # Sort from highest ELO to lowest
        results.sort(key=lambda x: x["elo"], reverse=True)

        msg = header
        for i, res in enumerate(results):
            icon = "👑" if i == 0 else f"#{i+1}"
            msg += f"{icon} **{res['name']}**: {res['rank']} ({res['elo']})\n"

        await ctx.send(msg)

@client.command(name="roastchannel", help="Set the channel where auto-roasts will be sent. Usage: $roastchannel #channel")
@commands.has_permissions(administrator=True)
async def roastchannel(ctx, channel: discord.TextChannel):
    conn = sqlite3.connect('radiant_bot.db')
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO server_config (guild_id, roast_channel_id) VALUES (?, ?)", 
              (str(ctx.guild.id), str(channel.id)))
    conn.commit()
    conn.close()
    await ctx.send(f"✅ Auto-match track roasts will now be sent autonomously to {channel.mention}!")

@client.command(name="rank", help="Check Rank. Usage: $rank OR $rank @user OR $rank Name#Tag")
async def rank(ctx, target: Optional[discord.Member] = None, *, riot_id: str = None):
    async with ctx.typing():
        target_id = None
        
        conn = sqlite3.connect('radiant_bot.db')
        c = conn.cursor()

        # 1. They pinged a friend
        if target:
            c.execute("SELECT riot_id FROM users WHERE discord_id = ?", (str(target.id),))
            res = c.fetchone()
            if res:
                target_id = res[0]
            else:
                conn.close()
                await ctx.send(f"❌ {target.display_name} hasn't linked an account yet!")
                return
        
        # 2. They provided a raw string ID
        elif riot_id:
            target_id = riot_id
            
        # 3. They asked for themselves
        else:
            c.execute("SELECT riot_id FROM users WHERE discord_id = ?", (str(ctx.author.id),))
            res = c.fetchone()
            if res:
                target_id = res[0]
            else:
                conn.close()
                await ctx.send("❌ You haven't linked an account! Use `$link Name#Tag`.")
                return
                
        conn.close()

        # Fetch Data
        data, error = await asyncio.to_thread(fetch_valorant_data, target_id)
        
        if error:
            await ctx.send(f"❌ Error: {error}")
            return

        # Build Response
        embed = discord.Embed(title=f"Stats: {target_id}", color=0xff4654)
        embed.add_field(name="Rank", value=data["currenttierpatched"], inline=True)
        embed.add_field(name="RR", value=f"{data['ranking_in_tier']} RR", inline=True)
        embed.set_thumbnail(url=data["images"]["small"])
        
        await ctx.send(embed=embed)


# RUN THE BOT
@client.command(name="compare", help="Compare stats with a friend using interactive UI menus. Usage: $compare @user")
async def compare(ctx, user2: discord.Member):
    conn = sqlite3.connect('radiant_bot.db')
    c = conn.cursor()
    
    curr = c.execute("SELECT riot_id FROM users WHERE discord_id = ?", (str(ctx.author.id),)).fetchone()
    if not curr:
        conn.close()
        await ctx.send("❌ You haven't linked your account yet! Use `$link Name#Tag` first.")
        return
        
    targ = c.execute("SELECT riot_id FROM users WHERE discord_id = ?", (str(user2.id),)).fetchone()
    conn.close()
    
    if not targ:
        await ctx.send(f"❌ {user2.display_name} hasn't linked their account yet!")
        return
        
    view = CompareView(p1_riot=curr[0], p2_riot=targ[0])
    await ctx.send(f"**{ctx.author.mention} vs {user2.mention}**\nWhat stats would you like to compare?", view=view)

# ==========================================
# HEALTH CHECK SERVER (For Render Free Tier)
# ==========================================
app = Flask('')

@app.route('/')
def home():
    return "Bot is alive! 🚀"

def run_flask():
    # Render provides the PORT as an environment variable
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)

def keep_alive():
    t = Thread(target=run_flask)
    t.start()

# RUN THE BOT
if __name__ == "__main__":
    # Start the web server in a separate thread
    keep_alive()
    
    # Use environment variable for security
    token = os.getenv('DISCORD_TOKEN')
    if not token:
        # Fallback for local testing (OPTIONAL)
        token = 'YOUR_BOT_TOKEN_HERE' 
        print("WARNING: Using hardcoded token. Set DISCORD_TOKEN environment variable for production.")
    
    client.run(token)