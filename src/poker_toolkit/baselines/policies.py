"""Version 1 local opponents. All inputs come from the player's observation."""
from collections import Counter

RANKS = '23456789TJQKA'
DECK = tuple(rank + suit for suit in 'cdhs' for rank in RANKS)
CONTEXT_METRICS = ('call_chips', 'pot_odds_pct', 'pot_bb', 'stack_bb')


def height(card):
    return RANKS.index(card[0]) + 2


def straight_high(values):
    distinct = set(values)
    if 14 in distinct:
        distinct.add(1)
    for high in range(14, 4, -1):
        if all(value in distinct for value in range(high - 4, high + 1)):
            return high
    return 0


def rank(cards):
    """Best hand as a comparable tuple. Partial boards expose made groups."""
    values = sorted(map(height, cards), reverse=True)
    counts = Counter(values)
    quads = [v for v in counts if counts[v] == 4]
    trips = [v for v in counts if counts[v] >= 3]
    pairs = [v for v in counts if counts[v] >= 2]
    flush = []
    for suit, count in Counter(card[1] for card in cards).items():
        if count >= 5:
            flush = sorted((height(card) for card in cards if card[1] == suit), reverse=True)
            break
    straight_flush = straight_high(flush) if flush else 0
    if straight_flush:
        return (8, straight_flush)
    if quads:
        return (7, quads[0], *[v for v in values if v != quads[0]][:1])
    if trips and len(pairs) >= 2:
        return (6, trips[0], next(v for v in pairs if v != trips[0]))
    if flush:
        return (5, *flush[:5])
    straight = straight_high(values)
    if straight:
        return (4, straight)
    if trips:
        return (3, trips[0], *[v for v in values if v != trips[0]][:2])
    if len(pairs) >= 2:
        return (2, *pairs[:2], *[v for v in values if v not in pairs[:2]][:1])
    if pairs:
        return (1, pairs[0], *[v for v in values if v != pairs[0]][:3])
    return (0, *values[:5])


def value_hand(hole, board):
    high, low = sorted(map(height, hole), reverse=True)
    if not board:
        return ((high == low and high >= 7) or (high == 14 and low >= 12)
                or (high == 13 and low == 12 and hole[0][1] == hole[1][1]))
    made = rank([*hole, *board])
    if made[0] == 1:
        return made[1] >= max(map(height, board)) and made[1] in (high, low)
    if made[0] < 2:
        return False
    # Ignore kickers when deciding if our cards improved a board-only group.
    significant = {2: 3, 3: 2, 4: 2, 5: 6, 6: 3, 7: 2, 8: 2}[made[0]]
    return made[:significant] > rank(board)[:significant]


def sample_deal(board, hole, rng):
    seen = set(board) | set(hole)
    draws = rng.sample([card for card in DECK if card not in seen], 2 + 5 - len(board))
    return draws[:2], [*board, *draws[2:]]


def estimate(game, rng):
    hole = game['hole_cards'][game['viewer']]
    score = 0
    for _ in range(48):
        opponent, board = sample_deal(game['community_cards'], hole, rng)
        ours = rank([*hole, *board])
        theirs = rank([*opponent, *board])
        score += (ours > theirs) + 0.5 * (ours == theirs)
    return score / 48


def call_cost(game):
    seat = game['viewer']
    return min(game['stacks'][seat], max(0, game['bets'][1-seat] - game['bets'][seat]))


def metric_values(game, ids):
    call = call_cost(game) if any(a['kind'] == 'call' for a in game['legal_actions']) else 0
    pot = game['pot']
    blind = game['big_blind']
    values = dict(call_chips=call, pot_odds_pct=100 * call / (pot + call) if call else 0,
                  pot_bb=pot / blind, stack_bb=game['stacks'][game['viewer']] / blind)
    return {key: values[key] for key in ids}


def bluff_chance(game, strong, price):
    return 15 if not strong and price <= game['big_blind'] else 0


def choose(style, game, rng, values=None):
    legal = {action['kind']: action for action in game['legal_actions']}
    if 'muck' in legal:
        return 'muck'
    passive = 'check' if 'check' in legal else 'call'
    if style == 'always-call':
        return passive
    price = call_cost(game)
    if style == 'pot-odds':
        if passive == 'check':
            return passive
        equity = estimate(game, rng)
        if values is not None:
            values['estimated_equity_pct'] = 100 * equity
        return 'call' if equity >= price / (game['pot'] + price) else 'fold'
    strong = value_hand(game['hole_cards'][game['viewer']], game['community_cards'])
    aggressive = legal.get('raise') or legal.get('bet')
    pressure = style == 'pressure'
    chance = bluff_chance(game, strong, price) if pressure and aggressive else 0
    if values is not None:
        values['value_hand'] = int(strong)
        if pressure:
            values['bluff_chance_pct'] = chance
    if aggressive:
        bluff = chance > 0 and rng.random() < chance / 100
        if strong or bluff:
            pot_after_call = game['pot'] + price
            target = max(game['bets']) + (pot_after_call if pressure else pot_after_call // 2)
            amount = max(aggressive['min_amount'], min(target, aggressive['max_amount']))
            return dict(kind=aggressive['kind'], amount=amount)
    return passive if strong or passive == 'check' else 'fold'

