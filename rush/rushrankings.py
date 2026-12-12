"""
Calculator for the Rush Rankings of the OpenDominion game.

The Rush Rankings are a scoring system made for players who take on a "blackops" role,
also known as "bloppers". The regular OpenDominion game does not value this role in its
rankings since the game's primary goal is to be the largest and most powerful dominion.
These rankings honor those who do not play to be the largest, but who play to support
and raise their realm mates to the win by building and focusing on info and black ops.

This script scrapes the Valhalla pages of the OpenDominion website (opendominion.net)
and builds the scores and rankings based on the information found there.

The V1 ranking set is used until Round 35 (technical number 51),
the V2 ranking set is used on Round 36
The V3 ranking set is used on Round 37 and 38
The V4 ranking set is used on Round 39+.
"""

__author__ = "Serge Beaumont (AgFx)"
__credits__ = ["Rush", ]
__version__ = "1.0"

import re
import statistics
from dataclasses import dataclass

from rush.rankingscraper import load_stats, get_all_land_sizes


@dataclass
class Category:
    """Represents a scoring category with its configuration and calculation logic."""
    name: str
    rankings: list[str]
    calculation: str
    weight: float
    small_land_max_penalty: float = 0.0
    small_land_penalty_threshold: float | None = None
    small_land_penalty_exponent: float = 0.5
    scaling_style: str = 'linear'
    description: str = ''

    @classmethod
    def from_config(cls, name: str, config_dict: dict) -> 'Category':
        """Create a Category instance from a configuration dictionary."""
        return cls(
            name=name,
            rankings=config_dict['rankings'],
            calculation=config_dict['calculation'],
            weight=config_dict['weight'],
            small_land_max_penalty=config_dict.get('small_land_max_penalty', 0.0),
            small_land_penalty_threshold=config_dict.get('small_land_penalty_threshold', None),
            small_land_penalty_exponent=config_dict.get('small_land_penalty_exponent', 0.5),
            scaling_style=config_dict.get('scaling_style', 'linear'),
            description=config_dict.get('description', '')
        )

    def has_penalty(self) -> bool:
        """Check if this category has a land penalty configured."""
        return self.small_land_max_penalty > 0

    def calculate_base_score(self, stats: dict, player_name: str) -> float:
        """Calculate the base score (before penalties) for a player in this category."""
        if self.calculation == 'average':
            total = 0
            for stat_name in self.rankings:
                if player_name in stats[stat_name]:
                    total += stats[stat_name][player_name].fs_score
            return total / len(self.rankings) * self.weight

        elif re.fullmatch(r'average of best (\d+)', self.calculation):
            best = int(re.search(r'average of best (\d+)', self.calculation).group(1))
            ranking_scores = []
            for stat_name in self.rankings:
                if player_name in stats[stat_name]:
                    ranking_scores.append(stats[stat_name][player_name].fs_score)
            best_scores = sorted(ranking_scores, reverse=True)[:best]
            return sum(best_scores) / best * self.weight

        else:
            raise Exception(f"Unknown calculation method: {self.calculation}")


def is_blop_stat(stat_name: str) -> bool:
    """Used to filter the relevant rankings in the scraper."""
    blop_keywords = [
        'Wizard',
        'Spies',
        'Thieves',
        'Masters',
        'Saboteurs',
        'Snare',
        'Spy',
        'Assassins',
        'Bounties',
        'Largest Dominions']
    for kw in blop_keywords:
        if kw in stat_name:
            return True
    return False


def is_dom_stat(stat_name: str) -> bool:
    """Filter out realm, pack, and solo rankings - only include individual dominion stats."""
    exclude_keywords = ['Realm', 'Pack', 'Solo']
    for kw in exclude_keywords:
        if kw in stat_name:
            return False
    return True


def all_player_names(stats: dict) -> set:
    players = set()
    for stat in stats.values():
        players.update(stat.keys())
    players.discard("Bot")
    return players


def sanitize_name_for_csv(name: str) -> str:
    """Replace commas in player names with underscores to prevent CSV parsing issues."""
    return name.replace(',', '_')


def load_categories(config: dict) -> list[Category]:
    """Convert config dictionary to list of Category objects."""
    return [Category.from_config(name, cat_config) for name, cat_config in config.items()]


def score_categories(config: dict, stats: dict, name: str, land_sizes: dict = None) -> dict:
    """Score a specific player on all categories of the scoring system for the round."""
    categories = load_categories(config)
    result = dict()

    # Calculate min/max land once if penalties are used
    min_land = min(land_sizes.values()) if land_sizes else 0
    max_land = max(land_sizes.values()) if land_sizes else 0

    for category in categories:
        # Calculate base score
        category_score = category.calculate_base_score(stats, name)

        # Apply penalty if configured
        if category.has_penalty() and land_sizes and name in land_sizes:
            category_score = apply_low_land_penalty(
                category_score,
                land_sizes[name],
                min_land,
                max_land,
                category.small_land_max_penalty,
                category.small_land_penalty_threshold,
                category.small_land_penalty_exponent
            )

        result[category.name] = category_score
    return result


def calculate_player_score(config: dict, stats: dict, name: str, land_sizes: dict = None) -> float:
    """The player's total score is the sum total of all the scoring categories."""
    player_score = sum([cs for cs in score_categories(config, stats, name, land_sizes).values()])
    return round(player_score, 3)


def blop_scores_for_round(config: dict, round_number: int, with_categories=False) -> list:
    """Calculate the scores for all players in a specific round."""
    # Build scaling methods dict from config
    scaling_methods = {}
    for category_name, category_config in config.items():
        scaling_style = category_config.get('scaling_style', 'linear')
        for stat_name in category_config['rankings']:
            scaling_methods[stat_name] = scaling_style

    stats = load_stats(round_number, stat_filter=is_dom_stat, scaling_methods=scaling_methods)
    players = all_player_names(stats)

    # Get land sizes for known players only
    all_land_sizes = get_all_land_sizes(round_number, stat_filter=is_dom_stat)
    land_sizes = {player: land for player, land in all_land_sizes.items()
                  if player in players}

    if with_categories:
        return [(player, calculate_player_score(config, stats, player, land_sizes), score_categories(config, stats, player, land_sizes)) for player in players]
    else:
        return [(player, calculate_player_score(config, stats, player, land_sizes)) for player in players]


def round_scores(config: dict, round_number: int, out_dir: str, with_categories=False):
    """Output the round scores in a CSV format that can be imported into a spreadsheet."""
    blop_scores = blop_scores_for_round(config, round_number, with_categories)
    top_blop = sorted((p for p in blop_scores if p[1] != 0), key=lambda e: e[1], reverse=True)

    # Get land sizes for all players
    all_land_sizes = get_all_land_sizes(round_number)

    with open(f'{out_dir}/Top (Black) Oppers Round {round_number}{" (Cats)" if with_categories else ""}.txt', 'w') as f:
        if with_categories:
            print(top_blop[0][2].keys())
            print([config[c]['weight'] for c in top_blop[0][2].keys()])
        for p in top_blop:
            player_name = p[0]
            sanitized_name = sanitize_name_for_csv(player_name)
            land_size = all_land_sizes.get(player_name, 0)
            if with_categories:
                f.write(f"{sanitized_name}, {land_size}, {p[1]}, {', '.join([str(v) for v in p[2].values()])}\n")
            else:
                f.write(f"{sanitized_name}, {land_size}, {p[1]}\n")


class Player:
    def __init__(self, name: str, round_numbers: list):
        self.name = name
        self.round_scores = {nr: 0 for nr in round_numbers}

    def add_round_score(self, nr, score):
        self.round_scores[nr] = score

    @property
    def total_score(self):
        return round(sum(self.round_scores.values()), 3)

    @property
    def average_score(self):
        return round(self.total_score / len(self.round_scores), 3)

    def scores_text(self):
        nrs = sorted(self.round_scores.keys(), reverse=True)
        sorted_scores = [str(round(self.round_scores[nr], 3)) for nr in nrs]
        return ','.join(sorted_scores)


def apply_low_land_penalty(score: float, player_land: float, min_land: float, max_land: float, max_penalty: float = 0.5, threshold: float = None, exponent: float = 0.5) -> float:
    """
    Apply gradual penalty to a single score based on land size.
    The penalty curve is land_ratio ** exponent: below 1 is concave (mild near the threshold),
    1 is linear, above 1 is convex (harsh near the threshold).

    Args:
        score: The original score to adjust
        player_land: The player's land size
        min_land: Minimum land size in the round
        max_land: Maximum land size in the round
        max_penalty: Maximum penalty to apply (e.g., 0.5 for 50% reduction at smallest size)
        threshold: Optional land size threshold. If specified, no penalty is applied above this
                  value, and penalty scales from 0% at threshold to max_penalty at min_land.
                  If None, uses max_land as the threshold (original behavior).
        exponent: Shape of the penalty curve.

    Returns:
        Adjusted score with penalty applied
    """
    if max_penalty < 0:
        raise ValueError(f"max_penalty must be >= 0, got {max_penalty}")
    if max_penalty == 0:
        return score  # No penalty configured

    # Use threshold if specified, otherwise fall back to max_land
    effective_max = threshold if threshold is not None else max_land

    # No penalty if player is at or above threshold
    if player_land >= effective_max:
        return score

    if effective_max < min_land:
        raise ValueError(f"effective_max ({effective_max}) must be >= min_land ({min_land})")
    if effective_max == min_land:
        raise ValueError(f"effective_max equals min_land ({effective_max}) - invalid land data")
    if player_land < min_land:
        raise ValueError(f"player_land ({player_land}) is below min_land ({min_land})")

    # Land ratio: 0 at min_land, 1 at effective_max
    land_ratio = (player_land - min_land) / (effective_max - min_land)

    multiplier = 1.0 - max_penalty * (1 - land_ratio ** exponent)

    return score * multiplier


def multiple_round_scores(config_versions_per_round: dict, round_numbers: list | tuple, out_dir: str):
    player_scores = dict()
    for nr in round_numbers:
        print(f'== ROUND {nr} ==')
        blop_scores = blop_scores_for_round(config_versions_per_round[nr], nr)
        for player, score in blop_scores:
            if player not in player_scores:
                player_scores[player] = Player(player, round_numbers)
            player_scores[player].add_round_score(nr, score)
    top_blop_sorted = sorted((p for p in player_scores.values() if p.total_score != 0), key=lambda e: e.total_score, reverse=True)

    with open(f'{out_dir}/R{round_numbers[0]} Last {len(round_numbers)} Rounds - full.txt', 'w') as f:
        for player in top_blop_sorted:
            sanitized_name = sanitize_name_for_csv(player.name)
            f.write(f"{sanitized_name},{player.total_score},{player.average_score},{player.scores_text()}\n")

