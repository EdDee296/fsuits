"""Host-side deadlines shared by live play, validation and developer tools."""

import os


DEFAULT_BOT_DECISION_SECONDS = 1
LIFECYCLE_REPLY_SECONDS = 2
BOT_DECISION_ENV = 'PBOT_LIVE_BOT_SECONDS'
DECISION_REQUESTS = ('action_request', 'metrics_request')


def bot_decision_seconds():
    try:
        seconds = int(os.environ.get(BOT_DECISION_ENV, DEFAULT_BOT_DECISION_SECONDS))
        if seconds > 0:
            return seconds
    except ValueError:
        pass
    raise ValueError(f'{BOT_DECISION_ENV} must be a positive integer number of seconds.')
