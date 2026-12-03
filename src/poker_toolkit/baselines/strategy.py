"""SDK callbacks for a package with a fixed style argument."""
import os
import random
import sys

from policies import CONTEXT_METRICS, bluff_chance, call_cost, choose, estimate, metric_values, value_hand

style = sys.argv[2]
decision_metrics = sys.argv[3:] == ['--decision-metrics']
rng = random.Random(int(os.environ.get('PBOT_STRATEGY_SEED', '0')))


def decide(game):
    if not decision_metrics:
        return choose(style, game, rng)
    values = metric_values(game, CONTEXT_METRICS)
    action = choose(style, game, rng, values)
    action = {'kind': action} if isinstance(action, str) else action
    return action | {'values': values}


def metrics(game, ids):
    values = metric_values(game, [key for key in ids if key in CONTEXT_METRICS])
    if 'value_hand' in ids or 'bluff_chance_pct' in ids:
        strong = value_hand(game['hole_cards'][game['viewer']], game['community_cards'])
        if 'value_hand' in ids:
            values['value_hand'] = int(strong)
        if 'bluff_chance_pct' in ids:
            can_bet = any(action['kind'] in ('bet', 'raise') for action in game['legal_actions'])
            values['bluff_chance_pct'] = bluff_chance(game, strong, call_cost(game)) if can_bet else 0
    if 'estimated_equity_pct' in ids:
        values['estimated_equity_pct'] = 100 * estimate(game, rng)
    return values

