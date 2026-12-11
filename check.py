import os
import glob
import sc2reader
import time
import requests
import pprint
import math
import sys
import termcolor
from datetime import date
from dateutil.relativedelta import relativedelta

API_URL = "https://sc2pulse.nephest.com/sc2/api"

def safe_get(endpoint, params=None):
    try:
        res = requests.get(f"{API_URL}{endpoint}", params=params)
    except ConnectionError as ex:
        print(ex)
        exit(1)

    if res.status_code != 200:
        print(f"[HTTP {res.status_code}] URL: {res.url}")
        print(f"Error detail: {res.text}\n")
        exit(1)
    return res.json()

def format_matchup(matchup_str):
    return matchup_str[0].upper() + matchup_str[1].lower() + matchup_str[2].upper()

if __name__ == "__main__":
    sc2_accounts_path = os.path.expanduser(r"C:\Users\widau\OneDrive\Документы\StarCraft II\Accounts")

    search_pattern = os.path.join(sc2_accounts_path, "**", "*.SC2Replay")
    replay_files = glob.glob(search_pattern, recursive=True)
    replay_files.sort(key=os.path.getmtime)
    
    if not replay_files:
        print("No replay files found")
        exit(1)
        
    if len(sys.argv) > 1 and sys.argv[1] == "select":
        last_replays = replay_files[-20:][::-1]
        for i, path in enumerate(last_replays):
            replay = sc2reader.load_replay(path, load_level=2)
            name_1 = replay.players[0].name
            if name_1 != "girvel":
                name_1 = termcolor.colored(name_1, "red")
            name_2 = replay.players[1].name
            if name_2 != "girvel":
                name_2 = termcolor.colored(name_2, "red")
            print(f"{i:>2}. {replay.map_name} {name_1} vs {name_2}")

        replay_n = int(input("Replay #"))
        replay_path = last_replays[replay_n]
    else:
        replay_path = replay_files[-1]
    
    replay = sc2reader.load_replay(replay_path, load_level=2)
    player = next(p for p in replay.players if p.name == "girvel")
    opponent = next(p for p in replay.players if p.name != "girvel")
    matchup = player.pick_race[0].lower() + "v" + opponent.pick_race[0].lower()
    print(f"Matchup:                {format_matchup(matchup)}")
    region_ids = {"us": 1, "eu": 2, "kr": 3, "tw": 3, "cn": 5}
    region_id = region_ids[str(opponent.region).lower()]
    print(f"Opponent:               {opponent.name} ({opponent.pick_race})")

    race_ids = {"Terran": 1, "Protoss": 2, "Zerg": 3, "Random": 4}
    race_id = race_ids[opponent.pick_race]
    this_race = opponent.pick_race.lower()
    this_race_align = (7 - len(this_race)) * " "
    legacy_uid = f"201-0-{region_id}-{opponent.subregion}.{opponent.toon_id}.{race_id}"

    search_data = safe_get("/characters", {"query": opponent.name})
    for item in search_data:
        char_info = item["members"]["character"]
        if (char_info["battlenetId"] == opponent.toon_id and
            char_info["realm"] == opponent.subregion and
            char_info["region"].lower() == str(opponent.region).lower()
        ):
            char_id = char_info["id"]
            char_data = item
            break
    else:
        print("Opponent not found")
        exit(1)

    total_games_n = char_data.get('totalGamesPlayed', 'Unknown')
    if total_games_n < 250 or total_games_n > 10000:
        total_games_n = termcolor.colored(total_games_n, "red")
    print(f"Total Career 1v1 Games: {total_games_n}")

    seasons_data = safe_get("/seasons")
    season_map = {}
    for season in seasons_data:
        season_map[season["id"]] = season["start"][:10]

    teams = safe_get("/character-teams", {"characterId": char_id, "queue": "LOTV_1V1"})

    LEAGUE_MAP = {
        0: "Bronze",
        1: "Silver",
        2: "Gold",
        3: "Platinum",
        4: "Diamond",
        5: "Master",
        6: "Grandmaster"
    }

    max_mmr = 0
    max_local_mmr = 0
    min_season_n = 1000000
    for t in teams:
        mmr = t.get("rating")
        if not mmr: continue

        race = list(t["members"][0]["raceGames"])[0].lower()
        season_n = t["season"]
        if season_n in season_map:
            this_date = f"S{season_n}: {season_map[season_n]}+"
        else:
            this_date = f"S{season_n}"
        league = LEAGUE_MAP.get(t["league"]["type"], "unknown")
        tier = t.get("tierType")
        if tier:
            league = league + " " + str(tier)

        if mmr > max_mmr:
            max_mmr = mmr
            max_mmr_race = race
            max_mmr_date = this_date
            max_mmr_league = league
        
        if race == this_race and mmr > max_local_mmr:
            max_local_mmr = mmr
            max_local_mmr_date = this_date
            max_local_mmr_league = league

        if season_n < min_season_n:
            min_season_n = season_n

    if min_season_n in season_map:
        diff = relativedelta(date.today(), date.fromisoformat(season_map[min_season_n]))
        experience = f"{diff.years}y {diff.months}m"
        print(f"Experience:             {experience}")

    print(f"Max MMR:                {max_mmr} {max_mmr_league} ({max_mmr_race.lower()}, {max_mmr_date})")
    print(f"Max {this_race} MMR:{this_race_align}        {max_local_mmr} {max_local_mmr_league} ({max_local_mmr_date})")

    cursor = None
    smurfed_n = 0
    got_smurfed_n = 0
    total_games_to_check = 100
    total_games_checked = 0
    wins = {}
    losses = {}

    for page_i in range(math.ceil(total_games_to_check / 20)):
        params = {"characterId": char_id, "type": "_1V1"}
        if cursor:
            params["after"] = cursor

        matches = safe_get("/character-matches", params)
        for match in matches["result"]:
            if total_games_checked == 0:
                pprint.pp(match)
            total_games_checked += 1
            info = match["match"]
            duration = info["duration"]
            part = next(p for p in match["participants"] if p["participant"]["playerCharacterId"] == char_id)

            decision = part["participant"]["decision"]
            assert decision == "WIN" or decision == "LOSS"
            is_win = decision == "WIN"

            if not duration or duration < 60:
                if is_win:
                    got_smurfed_n += 1
                else:
                    smurfed_n += 1

            other_part = next((p for p in match["participants"] if p["participant"]["playerCharacterId"] != char_id), None)
            if not other_part: continue
            team = part["team"]
            other_team = other_part["team"]
            if team and other_team:
                race = list(team["members"][0]["raceGames"])[0].lower()
                other_race = list(other_team["members"][0]["raceGames"])[0].lower()
                this_matchup = race[0] + "v" + other_race[0]

                if is_win:
                    wins[this_matchup] = wins.get(this_matchup, 0) + 1
                else:
                    losses[this_matchup] = losses.get(this_matchup, 0) + 1

        cursor = matches["navigation"]["after"]

    if smurfed_n > 2:
        smurfed_n = termcolor.colored(smurfed_n, "red")

    print(f"Smurfed:                {smurfed_n}/{total_games_checked}")
    print(f"Got smurfed:            {got_smurfed_n}/{total_games_checked}")

    opponent_matchup = matchup[::-1]
    wins_n = wins.get(opponent_matchup, 0)
    losses_n = losses.get(opponent_matchup, 0)

    def display_matchup(displayed_matchup):
        wins_n = wins.get(displayed_matchup, 0)
        losses_n = losses.get(displayed_matchup, 0)
        if wins_n + losses_n == 0:
            print(f"{format_matchup(displayed_matchup)} missing")
        else:
            print(f"{format_matchup(displayed_matchup)} winrate:            {wins_n / (wins_n + losses_n) * 100:.2f}%")

    display_matchup(opponent_matchup)

    for this_matchup in wins.keys() | losses.keys():
        if this_matchup == opponent_matchup: continue
        display_matchup(this_matchup)
        
