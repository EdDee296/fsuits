"""Check SDK callbacks and run paired local bot matchups."""

from contextlib import ExitStack, contextmanager
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from uuid import uuid4

from pbot_packages import Limits
from pbot_wire.deadlines import DECISION_REQUESTS, LIFECYCLE_REPLY_SECONDS, bot_decision_seconds
from pbot_wire.models import ProtocolError
from pbot_wire.reply import CORRELATION, RESPONSE_TYPES
from pbot_wire.schema import MetricLimits, validate_decision_metrics

from .process import BotProcess
from .runtime import PackageBot, capture, prepare
from .statistics import performance
from .table import BIG_BLIND, Table, shuffled_cards


class Role:
    def __init__(self, pipe, seat, match, segment, metrics, opponent, manifest):
        self.pipe = pipe
        self.seat = seat
        self.metrics = metrics
        self.match = match
        self.segment = segment
        self.session = uuid4().hex
        self.counter = 0
        self.version = manifest['compatibility']['protocol_version']
        self.catalog = {item['id']: {'label': item['label'], 'description': item['description']} for item in manifest['metrics']}
        self.limits = MetricLimits.from_environment()
        self.decision_timeout = bot_decision_seconds()
        initialize = dict(seat=seat, mode='metrics' if metrics else 'actions',
                          opponent_id=opponent, metric_ids=list(metrics), metric_slot_count=len(metrics))
        if self.version == 2:
            initialize['metric_limits'] = self.limits.as_dict()
        self.exchange('initialize', initialize)

    def exchange(self, kind, payload, hand_id=None):
        self.counter += 1
        request = dict(protocol_version=self.version, type=kind, request_id=str(self.counter), session_id=self.session,
                       match_id=self.match, segment_id=self.segment, hand_id=hand_id, payload=payload)
        timeout = 10 if kind == 'initialize' else LIFECYCLE_REPLY_SECONDS
        if kind in DECISION_REQUESTS:
            timeout = self.decision_timeout
        try:
            reply = self.pipe.exchange(request, timeout=timeout)
        except ProtocolError as error:
            hint = (' Write diagnostics to stderr and let the SDK own stdout.' if self.pipe.stdout_issue else '')
            raise ValueError(f'Seat {self.seat} {kind} failed ({error.code}).{hint}') from error
        if reply['type'] != RESPONSE_TYPES[kind] or any(reply[key] != request[key] for key in CORRELATION):
            raise ValueError(f'Seat {self.seat} returned an unexpected SDK reply during {kind}.')
        response = reply['payload']
        if 'values' in response:
            if self.version == 2:
                try:
                    validate_decision_metrics(response['values'], self.limits, catalog=self.catalog.keys(), selected=self.metrics)
                except ProtocolError as error:
                    raise ValueError(f'Return declared finite metrics within {self.limits.max_bytes} bytes and '
                                     f'{self.limits.max_values} values, including all selected IDs.') from error
            elif set(response['values']) != set(self.metrics):
                raise ValueError('Return one finite number for each selected metric ID.')
        return response


@contextmanager
def open_role(package, root, seat, match, segment, *, seed, metrics=(), opponent='local-opponent'):
    limits = Limits()
    captured = capture(PackageBot(package, strategy_seed=seed), root / 'archive.pbot', limits)
    launch = prepare(captured, root / 'runtime', limits, 120)
    pipe = BotProcess(launch.command, cwd=launch.cwd, env=launch.env, stderr_limit=1024 * 1024)
    graceful = False
    try:
        session = Role(pipe, seat, match, segment, metrics, opponent, captured.manifest)
        yield session
        session.exchange('close', {})
        graceful = True
    finally:
        pipe.close(graceful=graceful)
    if pipe.fault is not None or not pipe.cleaned_up:
        raise ValueError(f'Seat {seat} did not exit cleanly ({pipe.fault}).')


def play(deck, button, roles, hand_id, *, tracked_seat=None, records=None):
    table = Table(button, deck)
    for seat, role in roles.items():
        role.exchange('hand_start', {'observation': table.observe(seat)}, hand_id)
    while (seat := table.actor) is not None:
        role = roles.get(seat)
        values = {}
        if role is not None and not role.metrics:
            reply = role.exchange('action_request', {'observation': table.observe(seat)}, hand_id)
            action = {key: value for key, value in reply.items() if key != 'values'}
            values = reply.get('values', {})
        else:
            if role is not None:
                values = role.exchange('metrics_request', {'observation': table.observe(seat)}, hand_id)['values']
            kinds = {choice['kind'] for choice in table.legal()}
            action = {'kind': next(kind for kind in ('muck', 'check', 'call') if kind in kinds)}
        action_event_index = len(table.events)
        table.act(action)
        if seat == tracked_seat and values:
            records.append(dict(match_id=role.match, segment_id=role.segment, hand_number=int(hand_id) + 1,
                                decision_id=role.counter, action_event_index=action_event_index,
                                role='assistant' if role.metrics else 'defender', values=values))
    result = table.result()
    for seat, role in roles.items():
        role.exchange('hand_end', dict(observation=table.observe(seat), result=result), hand_id)
    return result


def check(package, selections):
    records = []
    with TemporaryDirectory(prefix='poker-check-') as directory:
        base = Path(directory)
        for number, selection in enumerate([(), *selections]):
            folder = base / str(number)
            folder.mkdir()
            with open_role(package, folder, 0, uuid4().hex, 'probe', seed=1, metrics=selection) as role:
                play(shuffled_cards(8), 0, {0: role}, '0', tracked_seat=0, records=records)
    return {'catalog': role.catalog, 'decisions': records}


def paired(candidate, opponent, blocks, pairs, seed):
    schedule = Random(seed)
    scores = []
    records = []
    for n in range(blocks):
        decks = [shuffled_cards(schedule.getrandbits(64)) for _ in range(pairs)]
        seeds = [schedule.getrandbits(63) for _ in range(2)]
        score, match = 0, f'local-{seed}-{n}'
        for swap in (0, 1):
            with TemporaryDirectory(prefix='poker-pair-') as directory, ExitStack() as stack:
                roles = {}
                for competitor, package in enumerate((candidate, opponent)):
                    sub = Path(directory) / str(competitor)
                    sub.mkdir()
                    seat = competitor ^ swap
                    roles[seat] = stack.enter_context(open_role(package, sub, seat, match, str(swap),
                                                   seed=seeds[competitor], opponent=('candidate' if competitor else 'opponent')))
                for index, deck in enumerate(decks):
                    result = play(deck, index % 2, roles, str(index), tracked_seat=swap, records=records)
                    score += result['net_chips'][swap]
        scores.append(score)
    result = performance(scores, pairs * 2, BIG_BLIND)
    if records:
        result['decision_metrics'] = {'catalog': roles[swap].catalog, 'decisions': records}
    return result
