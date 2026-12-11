import os
import glob
import sc2reader
import time
import requests
from pprint import pp
import math
import sys
import termcolor
from datetime import date
from dateutil.relativedelta import relativedelta
from dataclasses import dataclass

API_URL = "https://sc2pulse.nephest.com/sc2/api"

def safe_get(endpoint: str, params=None) -> dict:
    try:
        res = requests.get(f"{API_URL}{endpoint}", params=params)
    except ConnectionError as ex:
        print("Connection reset")
        exit(1)

    if res.status_code != 200:
        print(f"[HTTP {res.status_code}] URL: {res.url}")
        print(f"Error detail: {res.text}\n")
        exit(1)
    return res.json()

PLAYER_NAME = "girvel"

@dataclass
class RaceStats:
    name: str
    games_n: int
    mmr: int | None  # TODO mmr + league is a dataclass, do a format function
    league: str | None
    peak_mmr: int
    peak_date: str
    peak_league: str

@dataclass
class SmurfingStats:
    matchup: str
    name: str
    games_n: int
    games_checked_n: int
    best_race: RaceStats
    this_race: RaceStats
    experience: str | None
    abandoned_n: int
    got_abandoned_n: int
    winrates: dict[str, float]
    games_n_by_matchup: dict[str, int]

LEAGUE_MAP = {
    0: "Bronze",
    1: "Silver",
    2: "Gold",
    3: "Platinum",
    4: "Diamond",
    5: "Master",
    6: "Grandmaster"
}

def fetch_stats(replay_path: str) -> SmurfingStats:
    replay = sc2reader.load_replay(replay_path, load_level=2)
    player = next(p for p in replay.players if p.name == PLAYER_NAME)
    opponent = next(p for p in replay.players if p.name != PLAYER_NAME)

    matchup = player.pick_race[0].lower() + "v" + opponent.pick_race[0].lower()
    opponent_race = opponent.pick_race.lower()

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

    seasons_data = safe_get("/seasons")
    season_map = {}
    for season in seasons_data:
        season_map[season["pulseSeasonId"]] = season["start"][:10]

    teams = safe_get("/character-teams", {"characterId": char_id, "queue": "LOTV_1V1"})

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
        
        if race == opponent_race and mmr > max_local_mmr:
            max_local_mmr = mmr
            max_local_mmr_date = this_date
            max_local_mmr_league = league

        if season_n < min_season_n:
            min_season_n = season_n

    total_career_games = 0
    local_career_games = 0
    best_race_career_games = 0
    for t in teams:
        race = list(t["members"][0]["raceGames"])[0].lower()
        games_n = t["wins"] + t["losses"]
        if race == max_mmr_race:
            best_race_career_games += games_n
        if race == opponent_race:
            local_career_games += games_n
        total_career_games += games_n

    if min_season_n in season_map:
        diff = relativedelta(date.today(), date.fromisoformat(season_map[min_season_n]))
        experience = f"{diff.years}y {diff.months}m"
    else:
        experience=None

    cursor = None
    abandoned_n = 0
    got_abandoned_n = 0
    total_games_to_check = 100
    total_games_checked = 0
    wins = {}
    losses = {}
    games_n_by_matchup = {}
    local_mmr = None
    local_league = None
    best_mmr = None
    best_league = None

    for page_i in range(math.ceil(total_games_to_check / 20)):
        params = {"characterId": char_id, "type": "_1V1"}
        if cursor:
            params["after"] = cursor

        matches = safe_get("/character-matches", params)
        for match in matches["result"]:
            total_games_checked += 1
            info = match["match"]
            duration = info["duration"]
            part = next(p for p in match["participants"] if p["participant"]["playerCharacterId"] == char_id)

            decision = part["participant"]["decision"]
            assert decision == "WIN" or decision == "LOSS"
            is_win = decision == "WIN"

            if not duration or duration < 60:
                if is_win:
                    got_abandoned_n += 1
                else:
                    abandoned_n += 1

            team = part["team"]
            if team:
                race = list(team["members"][0]["raceGames"])[0].lower()
                if race == max_mmr_race and best_mmr is None:
                    best_mmr = team["rating"]
                    best_league = LEAGUE_MAP[team["league"]["type"]]
                    tier = t.get("tierType")
                    if tier:
                        best_league = best_league + " " + str(tier)
                if race == opponent_race and local_mmr is None:
                    local_mmr = team["rating"]
                    local_league = LEAGUE_MAP[team["league"]["type"]]
                    if tier:
                        local_league = local_league + " " + str(tier)

            other_part = next((p for p in match["participants"] if p["participant"]["playerCharacterId"] != char_id), None)
            if other_part:
                other_team = other_part["team"]
                if team and other_team:
                    other_race = list(other_team["members"][0]["raceGames"])[0].lower()
                    this_matchup = race[0] + "v" + other_race[0]

                    games_n_by_matchup[this_matchup] = games_n_by_matchup.get(this_matchup, 0) + 1
                    if is_win:
                        wins[this_matchup] = wins.get(this_matchup, 0) + 1
                    else:
                        losses[this_matchup] = losses.get(this_matchup, 0) + 1

        cursor = matches["navigation"]["after"]

    winrates = {}
    for this_matchup in wins.keys() | losses.keys():
        wins_n = wins.get(this_matchup, 0)
        losses_n = losses.get(this_matchup, 0)
        winrates[this_matchup] = wins_n / (wins_n + losses_n)

    return SmurfingStats(
        matchup=matchup,
        name=opponent.name,
        games_n=total_career_games,
        games_checked_n=total_games_checked,
        this_race=RaceStats(
            name=opponent_race,
            games_n=local_career_games,
            mmr=best_mmr,
            league=best_league,
            peak_mmr=max_local_mmr,
            peak_date=max_local_mmr_date,
            peak_league=max_local_mmr_league,
        ),
        best_race=RaceStats(
            name=max_mmr_race,
            games_n=best_race_career_games,
            mmr=local_mmr,
            league=local_league,
            peak_mmr=max_mmr,
            peak_date=max_mmr_date,
            peak_league=max_mmr_league,
        ),
        experience=experience,
        abandoned_n=abandoned_n,
        got_abandoned_n=got_abandoned_n,
        winrates=winrates,
        games_n_by_matchup=games_n_by_matchup,
    )

def format_matchup(matchup_str: str) -> str:
    return matchup_str[0].upper() + matchup_str[1].lower() + matchup_str[2].upper()

if __name__ == "__main__":
    sc2_accounts_path = os.path.expanduser(r"~\OneDrive\Документы\StarCraft II\Accounts")
    search_pattern = os.path.join(sc2_accounts_path, "**", "*.SC2Replay")
    replay_files = glob.glob(search_pattern, recursive=True)
    replay_files.sort(key=os.path.getmtime)
    
    if not replay_files:
        print("No replay files found")
        exit(1)
        
    if len(sys.argv) > 1 and sys.argv[1] == "select":
        last_replays = replay_files[-20:][::-1]
        for i, path in enumerate(last_replays):
            replay = sc2reader.load_replay(path, load_level=4)
            opponent = next(p.name for p in replay.players if PLAYER_NAME not in p.name)
            if replay.winner:
                winners = [p.name for p in replay.winner.players]
                if PLAYER_NAME in winners:
                    status = termcolor.colored("win", "green")
                elif opponent in winners:
                    status = termcolor.colored("loss", "red")
                else:
                    status = "tie"
            elif replay.real_length.seconds < 60:
                for event in replay.events:
                    if event.name == "PlayerLeaveEvent":
                        if PLAYER_NAME in str(event.player):
                            status = termcolor.colored("loss - abandoned", "red")
                        else:
                            status = termcolor.colored("win - abandoned", "green")
                        break
                else:
                    status = "???"
            else:
                status = "???"

            print(f"{i+1:>2}. {replay.map_name}, {status} vs {termcolor.colored(opponent, "yellow")}")

        replay_n = int(input("Replay #"))
        replay_path = last_replays[replay_n - 1]
    else:
        replay_path = replay_files[-1]

    stats = fetch_stats(replay_path)
    
    print(f"Matchup:                {format_matchup(stats.matchup)}")
    print(f"Opponent:               {stats.name} ({stats.this_race.name})")

    games_n = stats.games_n
    if games_n < 250 or games_n > 10000:
        games_n = termcolor.colored(games_n, "red")
    print(f"Total Career 1v1 Games: {games_n}")

    if stats.experience:
        print(f"Experience:             {stats.experience}")

    br = stats.best_race
    if stats.best_race.name != stats.this_race.name:
        align = (7 - len(stats.this_race.name)) * " "
        r = stats.this_race
        print(termcolor.colored(f"{r.name} offrace", "green"))
        print(f"{r.name} games:{align}          {r.games_n}")
        print(f"{r.name} rating:{align}         {r.mmr} {r.league}")
        print(f"{r.name} peak:{align}           {r.peak_mmr} {r.peak_league}, {r.peak_date}")
        print(f"{br.name} main")
    align = (7 - len(stats.best_race.name)) * " "
    print(f"{br.name} games:{align}          {br.games_n}")
    print(f"{br.name} rating:{align}         {br.mmr} {br.league}")
    print(f"{br.name} peak:{align}           {br.peak_mmr} {br.peak_league}, {br.peak_date}")

    abandoned_n = stats.abandoned_n
    if abandoned_n > 2:
        abandoned_n = termcolor.colored(abandoned_n, "red")

    print(f"Abandoned:              {abandoned_n}/{stats.games_checked_n}")
    print(f"Got abandoned:          {stats.got_abandoned_n}/{stats.games_checked_n}")

    def display_matchup(m):
        print("{matchup} winrate:            {winrate:.2f}% ({games_n})".format(
            matchup=format_matchup(m),
            winrate=stats.winrates[m] * 100,
            games_n=stats.games_n_by_matchup[m],
        ))

    opponent_matchup = stats.matchup[::-1]
    if opponent_matchup in stats.winrates:
        display_matchup(opponent_matchup)
    else:
        print(f"{format_matchup(m)} missing")

    for this_matchup in stats.winrates:
        if this_matchup == opponent_matchup: continue
        display_matchup(this_matchup)
        
