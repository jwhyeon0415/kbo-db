"""MLB 팀 약자, 업체 B가 쓰는 전체 이름, 홈구장 시간대."""

from zoneinfo import ZoneInfo

_E, _C, _M, _A, _P = (ZoneInfo(f"America/{z}") for z in ("New_York", "Chicago", "Denver", "Phoenix", "Los_Angeles"))
TEAMS = {
    "ATH": ("Athletics", _P), "ATL": ("Atlanta Braves", _E), "AZ": ("Arizona Diamondbacks", _A),
    "BAL": ("Baltimore Orioles", _E), "BOS": ("Boston Red Sox", _E), "CHC": ("Chicago Cubs", _C),
    "CIN": ("Cincinnati Reds", _E), "CLE": ("Cleveland Guardians", _E), "COL": ("Colorado Rockies", _M),
    "CWS": ("Chicago White Sox", _C), "DET": ("Detroit Tigers", _E), "HOU": ("Houston Astros", _C),
    "KC": ("Kansas City Royals", _C), "LAA": ("Los Angeles Angels", _P), "LAD": ("Los Angeles Dodgers", _P),
    "MIA": ("Miami Marlins", _E), "MIL": ("Milwaukee Brewers", _C), "MIN": ("Minnesota Twins", _C),
    "NYM": ("New York Mets", _E), "NYY": ("New York Yankees", _E), "PHI": ("Philadelphia Phillies", _E),
    "PIT": ("Pittsburgh Pirates", _E), "SD": ("San Diego Padres", _P), "SEA": ("Seattle Mariners", _P),
    "SF": ("San Francisco Giants", _P), "STL": ("St. Louis Cardinals", _C), "TB": ("Tampa Bay Rays", _E),
    "TEX": ("Texas Rangers", _C), "TOR": ("Toronto Blue Jays", _E), "WSH": ("Washington Nationals", _E),
}  # fmt: skip
NAME = {code: name for code, (name, _) in TEAMS.items()}
CODE = {name: code for code, name in NAME.items()}
ZONE = {code: zone for code, (_, zone) in TEAMS.items()}
OUR_TEAM = "SEA"
