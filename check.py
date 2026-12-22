import re
import os
import glob
import sc2reader
from sc2reader.engine.plugins import APMTracker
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
    except requests.exceptions.ConnectionError as ex:
        print("Connection reset")
        print("You may be hitting SC2Pulse rate limiting")
        exit(1)

    if res.status_code != 200:
        print(f"[HTTP {res.status_code}] URL: {res.url}")
        print(f"Error detail: {res.text}\n")
        exit(1)
    return res.json()

@dataclass
class Rating:
    mmr: int = 0
    league: str = ""
    tier: int | None = None

    @classmethod
    def read(cls, team: dict) -> "Rating | None":
        mmr = team.get("rating")
        if not mmr: return None
        return cls(
            mmr=mmr,
            league=LEAGUE_MAP[team["league"]["type"]],
            tier=team.get("tierType"),
        )

    def __str__(self):
        if self.mmr == 0:
            return f"<unrated>"
        result =  f"{self.mmr} {self.league}"
        if self.tier is not None:
            result += " " + str(self.tier)
        return result

@dataclass
class RaceStats:
    name: str
    games_n: int
    rating: Rating | None
    peak: Rating | None
    peak_date: str

@dataclass
class SmurfingStats:
    matchup: str
    name: str
    games_n: int
    games_checked_n: int
    games_vs_player_n: int
    best_race: RaceStats
    this_race: RaceStats
    experience: str | None
    abandoned_n: int
    got_abandoned_n: int
    winrates: dict[str, float]
    games_n_by_matchup: dict[str, int]
    avg_win_duration: float
    avg_loss_duration: float
    apm: int
    duration: int

LEAGUE_MAP = {
    0: "Bronze",
    1: "Silver",
    2: "Gold",
    3: "Platinum",
    4: "Diamond",
    5: "Master",
    6: "Grandmaster"
}

def fetch_stats(replay_path: str, toon_id: int, reverse_player: bool) -> SmurfingStats:
    replay = sc2reader.load_replay(replay_path, load_level=4)
    player = next(p for p in replay.players if p.toon_id == toon_id)
    if not player or player.is_observer:
        print("Not your replay")
        exit(1)

    opponent = next(p for p in replay.players if p != player)
    if reverse_player:
        player, opponent = opponent, player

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
            break
    else:
        print("Opponent not found")
        exit(1)

    search_data = safe_get("/characters", {"query": player.name})
    player_char_id = None
    for item in search_data:
        char_info = item["members"]["character"]
        if (char_info["battlenetId"] == player.toon_id and
            char_info["realm"] == player.subregion and
            char_info["region"].lower() == str(player.region).lower()
        ):
            player_char_id = char_info["id"]
            break

    seasons_data = safe_get("/seasons")
    season_map = {}
    for season in seasons_data:
        season_map[season["pulseSeasonId"]] = season["start"][:10]

    teams = safe_get("/character-teams", {"characterId": char_id, "queue": "LOTV_1V1"})

    peak = Rating(mmr=0, league="", tier=None)
    local_peak = Rating(mmr=0, league="", tier=None)
    min_season_n = 1000000

    for t in teams:
        season_n = t["season"]
        if season_n < min_season_n:
            min_season_n = season_n

        rating = Rating.read(t)
        if rating is None: continue

        team_race = list(t["members"][0]["raceGames"])[0].lower()
        if season_n in season_map:
            this_date = f"S{season_n}: {season_map[season_n]}+"
        else:
            this_date = f"S{season_n}"

        if rating.mmr > peak.mmr:
            peak = rating
            peak_date = this_date
            peak_race = team_race
        
        if team_race == opponent_race and rating.mmr > local_peak.mmr:
            local_peak = rating
            local_peak_date = this_date

    total_games_n = 0
    local_career_games = 0
    best_race_career_games = 0
    for t in teams:
        race = list(t["members"][0]["raceGames"])[0].lower()
        games_n = t["wins"] + t["losses"]
        if race == peak_race:
            best_race_career_games += games_n
        if race == opponent_race:
            local_career_games += games_n
        total_games_n += games_n

    if min_season_n in season_map:
        diff = relativedelta(date.today(), date.fromisoformat(season_map[min_season_n]))
        experience = f"{diff.years}y {diff.months}m"
    else:
        experience=None

    cursor = None
    abandoned_n = 0
    got_abandoned_n = 0
    total_games_to_check = 100
    total_games_checked_n = 0
    wins = {}
    losses = {}
    games_n_by_matchup = {}
    best_rating = None
    local_rating = None

    total_wins_secs = 0
    total_wins_n = 0
    total_losses_secs = 0
    total_losses_n = 0

    games_vs_player_n = 0

    for page_i in range(math.ceil(total_games_to_check / 20)):
        params = {"characterId": char_id, "type": "_1V1"}
        if cursor:
            params["after"] = cursor

        matches = safe_get("/character-matches", params)
        for match in matches["result"]:
            total_games_checked_n += 1
            info = match["match"]
            duration = info["duration"]
            part = next(
                p for p in match["participants"]
                if p["participant"]["playerCharacterId"] == char_id
            )
            other_part = next((
                p for p in match["participants"]
                if p["participant"]["playerCharacterId"] != char_id
            ), None)

            if other_part and other_part["participant"]["playerCharacterId"] == player_char_id:
                games_vs_player_n += 1

            decision = part["participant"]["decision"]
            assert decision == "WIN" or decision == "LOSS"
            is_win = decision == "WIN"

            if not duration or duration < 60:
                if is_win:
                    got_abandoned_n += 1
                else:
                    abandoned_n += 1
            else:
                if is_win:
                    total_wins_secs += duration
                    total_wins_n += 1
                else:
                    total_losses_secs += duration
                    total_losses_n += 1

            team = part["team"]
            if not team: continue

            race = list(team["members"][0]["raceGames"])[0].lower()
            if race == peak_race and best_rating is None:
                best_rating = Rating.read(team)
            if race == opponent_race and local_rating is None:
                local_rating = Rating.read(team)

            if other_part and (other_team := other_part["team"]):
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

    if total_wins_n > 0:
        avg_win_duration = total_wins_secs / total_wins_n
        avg_loss_duration = total_losses_secs / total_losses_n
    else:
        avg_win_duration = 0
        avg_loss_duration = 0

    return SmurfingStats(
        matchup=matchup,
        name=opponent.name,
        games_n=total_games_n,
        games_checked_n=total_games_checked_n,
        games_vs_player_n=games_vs_player_n,
        this_race=RaceStats(
            name=opponent_race,
            games_n=local_career_games,
            rating=local_rating,
            peak=local_peak,
            peak_date=local_peak_date,
        ),
        best_race=RaceStats(
            name=peak_race,
            games_n=best_race_career_games,
            rating=local_rating,
            peak=peak,
            peak_date=peak_date,
        ),
        experience=experience,
        abandoned_n=abandoned_n,
        got_abandoned_n=got_abandoned_n,
        winrates=winrates,
        games_n_by_matchup=games_n_by_matchup,
        avg_win_duration=avg_win_duration,
        avg_loss_duration=avg_loss_duration,
        apm=int(opponent.avg_apm),
        duration=replay.real_length.seconds,
    )

def format_matchup(matchup_str: str) -> str:
    return matchup_str[0].upper() + matchup_str[1].lower() + matchup_str[2].upper()

def format_duration(total_secs: float) -> str:
    return f"{int(total_secs) // 60}m"

def get_toon_id(path: str) -> int:
    return int(re.search(r"Accounts\\\d+\\[^\\]+-(\d+)", path).group(1))

def main():
    sc2reader.engine.register_plugin(APMTracker())
    sc2_accounts_path = os.path.expanduser(r"~\OneDrive\Документы\StarCraft II\Accounts")
    search_pattern = os.path.join(sc2_accounts_path, "**", "*.SC2Replay")
    replay_files = glob.glob(search_pattern, recursive=True)
    replay_files.sort(key=os.path.getmtime)
    
    if not replay_files:
        print("No replay files found")
        exit(1)
        
    reverse = False
    if len(sys.argv) > 1:
        arg = sys.argv[1]
    else:
        arg = None

    if arg == "select":
        last_replays = replay_files[-20:][::-1]
        for i, path in enumerate(last_replays):
            replay = sc2reader.load_replay(path, load_level=4)
            toon_id = get_toon_id(path)
            player = next(p for p in replay.players if p.toon_id == toon_id)
            opponent = next(p for p in replay.players if p != player)
            if replay.winner:
                winners = [p for p in replay.winner.players]
                if player in winners:
                    status = termcolor.colored("win", "green")
                elif opponent in winners:
                    status = termcolor.colored("loss", "red")
                else:
                    status = "tie"
            elif replay.real_length.seconds < 60:
                for event in replay.events:
                    if event.name == "PlayerLeaveEvent":
                        if player.name in str(event.player):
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
        toon_id = get_toon_id(replay_path)
        print()
    else:
        if arg == "yourself":
            reverse = True
        replay_path = replay_files[-1]
        toon_id = get_toon_id(replay_path)

    stats = fetch_stats(replay_path, toon_id, reverse)
    
    print(f"Matchup:                {format_matchup(stats.matchup)}")
    print(f"Opponent:               {stats.name} ({stats.this_race.name})")

    BASELINE_APMS = {
        "Bronze":      {"protoss": 55,  "terran": 60,  "zerg": 75},
        "Silver":      {"protoss": 75,  "terran": 80,  "zerg": 105},
        "Gold":        {"protoss": 100, "terran": 105, "zerg": 140},
        "Platinum":    {"protoss": 130, "terran": 135, "zerg": 180},
        "Diamond":     {"protoss": 165, "terran": 170, "zerg": 220},
        "Master":      {"protoss": 210, "terran": 220, "zerg": 280},
        "Grandmaster": {"protoss": 280, "terran": 300, "zerg": 380}
    }

    apm = stats.apm
    if (stats.duration > 60
        and (rating := stats.this_race.rating)
        and (apm_for_league := BASELINE_APMS.get(rating.league))
    ):
        if stats.this_race.name == "random":
            baseline_apm = sum(apm_for_league.values()) / 3
        else:
            baseline_apm = apm_for_league[stats.this_race.name]

        if apm > baseline_apm * 1.5:
            apm = termcolor.colored(apm, "red")
        elif apm < baseline_apm / 1.5:
            apm = termcolor.colored(apm, "light_blue")
    print(f"APM:                    {apm}")

    games_n = stats.games_n
    if games_n < 250 or games_n > 10000:
        games_n = termcolor.colored(games_n, "red")
    print(f"Total Career 1v1 Games: {games_n}")

    if stats.experience:
        print(f"Experience:             {stats.experience}")

    def display_race(r: RaceStats):
        align = (7 - len(r.name)) * " "
        r_name = r.name.capitalize()
        print(f"{r_name} games:{align}          {r.games_n}")

        if not r.rating:
            print(f"{r_name} rating:{align}         unrated")
        else:
            mmr_drop = r.rating.mmr - r.peak.mmr
            if mmr_drop <= -500:
                mmr_drop = termcolor.colored(str(mmr_drop), "red")
            print(f"{r_name} rating:{align}         {r.rating} ({mmr_drop})")

        print(f"{r_name} peak:{align}           {r.peak}, {r.peak_date}")

    r_name = stats.this_race.name.capitalize()
    br_name = stats.best_race.name.capitalize()
    if stats.best_race.name != stats.this_race.name:
        print(termcolor.colored(f"{r_name} offrace", "yellow"))
        display_race(stats.this_race)
        print(f"{br_name} main")

    display_race(stats.best_race)
    if stats.best_race.games_n / stats.games_n > .98:
        align = (7 - len(br_name)) * " "
        print(f"{br_name}:{align}                {termcolor.colored("Only race", "yellow")}")

    abandoned_n = stats.abandoned_n
    if abandoned_n > stats.got_abandoned_n:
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
        print(f"{format_matchup(opponent_matchup)} winrate:            missing")

    for this_matchup in stats.winrates:
        if this_matchup == opponent_matchup: continue
        display_matchup(this_matchup)

    print("Win vs loss duration:   {0} vs {1} ({2}-oriented)".format(
        format_duration(stats.avg_win_duration),
        format_duration(stats.avg_loss_duration),
        stats.avg_win_duration > stats.avg_loss_duration and "macro" or "cheese",
    ))

    if stats.games_vs_player_n > 1:
        print(f"Games vs player:        {termcolor.colored(stats.games_vs_player_n, "yellow")}")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled.")

