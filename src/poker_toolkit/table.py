"""Local simulator table built on PokerKit's public game API."""

from random import Random
from warnings import catch_warnings, simplefilter

from pokerkit import Card, Mode, NoLimitTexasHoldem
from pbot_wire.schema import validate_action


STACK = 200
SMALL_BLIND = 1
BIG_BLIND = 2


def shuffled_cards(seed):
    cards = [rank + suit for rank in '23456789TJQKA' for suit in 'cdhs']
    Random(seed).shuffle(cards)
    return tuple(cards)


class Table:
    def __init__(self, button, deck):
        self.button = button
        game = NoLimitTexasHoldem((), True, 0, (SMALL_BLIND, BIG_BLIND), BIG_BLIND, mode=Mode.CASH_GAME)
        self.state = game(STACK, 2)
        self.state.deck_cards.clear()
        self.state.deck_cards.extend(Card.parse(''.join(deck)))
        self.events = []
        self.holes = [[], []]
        self.shown = set()
        self.folder = self.disclose = None
        self.advance()

    def seat(self, position):
        return (self.button + 1 + position) % 2

    def order(self, values):
        return list(values if self.button == 1 else reversed(values))

    @property
    def street(self):
        return {0: 'preflop', 3: 'flop', 4: 'turn', 5: 'river'}[len(self.board)]

    @property
    def board(self):
        return [repr(card) for column in self.state.board_cards for card in column]

    @property
    def actor(self):
        index = self.state.actor_index
        return self.disclose if index is None else self.seat(index)

    def balances(self):
        return dict(stacks=self.order(self.state.stacks), bets=self.order(self.state.bets),
                    pot=self.state.total_pot_amount)

    def record(self, kind, before, *, player=None, cards=None, action=None, amount=None):
        self.events.append(dict(index=len(self.events), kind=kind, street=self.street, player=player,
                                amount=amount, cards=cards or [], action=action, before=before,
                                after=self.balances(), refunds=[0, 0]))

    def advance(self):
        state = self.state
        # Pause for decisions. Record only information that can appear in a seat view.
        while self.actor is None and state.status:
            before = self.balances()
            player, cards, amount = None, None, None
            if state.can_post_blind_or_straddle():
                operation = state.post_blind_or_straddle()
                kind = 'blind_posted'
                player, amount = self.seat(operation.player_index), operation.amount
            elif state.can_deal_hole(1):
                operation = state.deal_hole(1)
                kind = 'hole_dealt'
                player, cards = self.seat(operation.player_index), list(map(repr, operation.cards))
                self.holes[player].extend(cards)
            elif state.can_collect_bets():
                operation = state.collect_bets()
                kind = 'wagers_collected'
            elif state.can_burn_card():
                state.burn_card(state.deck_cards[0])
                state.burn_cards.clear()
                continue
            elif state.can_deal_board():
                operation = state.deal_board(tuple(list(state.deck_cards)[:state.board_dealing_count]))
                kind, cards = 'board_dealt', list(map(repr, operation.cards))
            elif state.can_select_runout_count():
                state.select_runout_count(1)
                kind = 'runout_selected'
            elif state.showdown_index is not None:
                revealed = state.show_or_muck_hole_cards(True)
                kind, player = 'reveal', self.seat(revealed.player_index)
                cards = self.holes[player].copy()
                self.shown.add(player)
            elif state.can_kill_hand():
                operation = state.kill_hand()
                kind, player = 'hand_resolved', self.seat(operation.player_index)
            elif state.can_push_chips():
                state.push_chips()
                kind = 'pot_distributed'
            elif state.can_pull_chips():
                operation = state.pull_chips()
                kind, player = 'pot_awarded', self.seat(operation.player_index)
                amount = operation.amount
            else:
                raise RuntimeError('Local game could not advance.')
            self.record(kind, before, player=player, cards=cards, amount=amount)
        if not state.status and self.folder is not None:
            self.disclose = 1 - self.folder

    def legal(self):
        def option(kind, floor=None, ceiling=None):
            return dict(kind=kind, min_amount=floor, max_amount=ceiling)

        state = self.state
        if self.disclose is not None:
            return [option('show'), option('muck')]
        index = state.actor_index
        if index is None:
            return []
        owed = state.checking_or_calling_amount
        options = [option('fold'), option('call' if owed else 'check')]
        if state.can_complete_bet_or_raise_to():
            options.append(option('raise' if max(state.bets) else 'bet',
                                  state.min_completion_betting_or_raising_to_amount,
                                  state.max_completion_betting_or_raising_to_amount))
        total = state.bets[index] + state.stacks[index]
        if owed == state.stacks[index] or state.can_complete_bet_or_raise_to(total):
            options.append(option('all_in', total, total))
        return options

    def act(self, action):
        validate_action(action)
        kind = action['kind']
        legal = next((choice for choice in self.legal() if choice['kind'] == kind), None)
        if legal is None:
            raise ValueError('Illegal action. Choose an advertised legal action.')
        before, player = self.balances(), self.actor
        if self.disclose is not None:
            cards = self.holes[player].copy() if kind == 'show' else []
            if cards:
                self.shown.add(player)
            self.record('disclosure', before, player=player, cards=cards, action=action)
            self.disclose = None
            return
        state = self.state
        if kind == 'fold':
            with catch_warnings():
                simplefilter('ignore', UserWarning)
                state.fold()
            self.folder = player
        elif kind in ('call', 'check') or (kind == 'all_in' and state.checking_or_calling_amount == state.stacks[state.actor_index]):
            state.check_or_call()
        else:
            amount = action.get('amount', legal['max_amount'])
            if not legal['min_amount'] <= amount <= legal['max_amount']:
                raise ValueError('Bet or raise is outside the advertised bounds.')
            state.complete_bet_or_raise_to(amount)
        contributed = before['stacks'][player] - self.balances()['stacks'][player]
        self.record('action', before, player=player, amount=contributed, action=action)
        self.advance()

    def observe(self, seat):
        actor = self.actor
        return dict(viewer=seat, button=self.button, small_blind=SMALL_BLIND, big_blind=BIG_BLIND,
                    starting_stacks=[STACK, STACK], **self.balances(), community_cards=self.board,
                    hole_cards=[cards.copy() if i == seat or i in self.shown else None
                                for i, cards in enumerate(self.holes)],
                    actor=actor, phase='awaiting_show_muck' if self.disclose is not None else
                    'complete' if actor is None else 'betting', street=self.street,
                    legal_actions=self.legal() if seat == actor else [],
                    events=[event for event in self.events if event['kind'] != 'hole_dealt' or event['player'] == seat])

    def result(self):
        stacks = self.balances()['stacks']
        winners = [i for i, stack in enumerate(stacks) if stack == max(stacks)]
        return dict(winners=winners, starting_stacks=[STACK, STACK], final_stacks=stacks,
                    net_chips=[stack - STACK for stack in stacks],
                    reason='showdown' if self.folder is None else 'fold')
