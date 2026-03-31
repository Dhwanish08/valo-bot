Project: Project Radiant (Valorant Server Companion)
Architecture & Tech Stack

Before writing a single line of logic, you need to set up the foundation. I highly recommend Python with discord.py (or pycord) for this. Python handles background tasks (like the store checker) beautifully and has excellent wrappers for Valorant's unofficial APIs.

    Development Environment: Your local Windows machine.

    Production Environment: Termux (Android).

    Core API: HenrikDev Valorant API (Free, no Riot key needed for match/rank data).

    Auth API: valclient (Python library for securely handling user logins for the Store Checker).

The Development Roadmap

To avoid getting overwhelmed, you must build this in phases. Do not start Phase 2 until Phase 1 works flawlessly.
Phase 1: The Local Setup & Utilities (The Easy Wins)

Get the bot online on your Windows machine and build the commands that don't require external APIs. This verifies your Discord token and permissions are working.

    Initialize: Create your bot in the Discord Developer Portal, invite it to your server, and write the basic on_ready event.

    Build /valstrat: Create an array of funny rules. Use a random number generator to pick one and return it.

    Build /crosshair: Hardcode a dictionary mapping pro player names to their crosshair codes.

Phase 2: The Data Fetcher (Ranks & Leaderboard)

This is where we connect to HenrikDev's API. Tracking just your gang of four means we can skip complex databases for now and keep things lightweight.

    Build /rank [Riot ID]: Write a function that makes an HTTP GET request to Henrik's API, parses the JSON response, and returns the Rank and RR inside a clean Discord Embed.

    Build /leaderboard: Hardcode the Riot IDs of your four friends. Create a command that loops through those four IDs, fetches their current RR, sorts them from highest to lowest, and outputs the ranking.

Phase 3: The Auto-Match Tracker (The Roast Module)

This requires asynchronous background tasks.

    The Loop: Create a background loop (@tasks.loop in discord.py) that pings the recent match API for your group's Riot IDs every 3 to 5 minutes.

    The Logic: Store the Match ID of the last game checked. If the loop finds a new Match ID, it pulls the post-game stats, formats a Discord Embed highlighting the K/D/A (especially the bottom fragger), and sends it to your general chat.

Phase 4: The Holy Grail (Daily Store Checker)

Save this for last, as dealing with Riot's authentication is the hardest part.

    Authentication: Use a library like valclient. You will need to build a secure way for your friends to pass their Riot username/password to the bot (via Discord Direct Messages, never in a public channel) so it can generate an auth token.

    The Store Ping: Create a background loop that triggers every day right after the store resets. It logs in, checks the daily offers, compares them against a saved wishlist, and pings the user if there is a match.