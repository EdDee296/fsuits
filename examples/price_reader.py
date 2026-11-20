"""A teaching strategy with six signals. Replace the price rule with your own inference."""

PRICE_CEILING_PCT = 25


def read_price(game):
    """Measure the immediate price of calling from this player's observation."""
    seat = game['viewer']
    kinds = {action['kind'] for action in game['legal_actions']}
    owed = max(0, game['bets'][1 - seat] - game['bets'][seat])
    call = min(owed, game['stacks'][seat]) if 'call' in kinds else 0
    price = 100 * call / (game['pot'] + call) if call else 0
    return kinds, call, price


def decide(game):
    kinds, _, price = read_price(game)
    if 'muck' in kinds:
        return 'muck'
    if 'check' in kinds:
        return 'check'
    return 'call' if price <= PRICE_CEILING_PCT else 'fold'


def metrics(game, ids):
    _, call, price = read_price(game)
    seat = game['viewer']
    signals = {
        'chips_to_call': call,
        'price_pct': price,
        'price_margin_pct': PRICE_CEILING_PCT - price,
        'pot_bb': game['pot'] / game['big_blind'],
        'stack_bb': game['stacks'][seat] / game['big_blind'],
        'on_button': int(game['button'] == seat),
    }
    return {key: signals[key] for key in ids}
