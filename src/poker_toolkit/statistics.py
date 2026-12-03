"""Descriptive scores and approximate intervals for fresh match blocks."""

from math import sqrt
from statistics import stdev


MIN_BLOCKS = 8
# Two-sided 95% Student t critical values, rounded up. Use the df=30
# value conservatively for larger samples. Indexed from 7 degrees of freedom.
_T95 = (2.364625, 2.306005, 2.262158, 2.228139, 2.200986, 2.178813,
        2.160369, 2.144787, 2.131450, 2.119906, 2.109816, 2.100923,
        2.093025, 2.085964, 2.079614, 2.073874, 2.068658, 2.063899,
        2.059539, 2.055530, 2.051831, 2.048408, 2.045230, 2.042273)


def big_blinds_per_100(chips, hands, big_blind):
    if (type(chips) is not int or type(hands) is not int or type(big_blind) is not int
            or hands <= 0 or big_blind <= 0):
        raise ValueError('score requires integer chips, positive hands and a positive big blind')
    return 100 * chips / (hands * big_blind)


def performance(block_chips, hands_per_block, big_blind):
    """Equal-length complete blocks, all for the same opponent."""
    rates = [big_blinds_per_100(chips, hands_per_block, big_blind) for chips in block_chips]
    count = len(rates)
    hands = hands_per_block * count
    chips = sum(block_chips)
    mean = big_blinds_per_100(chips, hands, big_blind)
    spread = stdev(rates) if count > 1 else None
    interval = None
    if count < MIN_BLOCKS:
        status = 'small_sample'
    elif spread == 0:
        status = 'zero_spread'
    else:
        radius = _T95[min(count - MIN_BLOCKS, len(_T95) - 1)] * spread / sqrt(count)
        interval = [mean - radius, mean + radius]
        status = ('observed_positive' if interval[0] > 0 else
                  'observed_negative' if interval[1] < 0 else 'inconclusive')
    return dict(net_chips=chips, played_hands=hands, big_blind=big_blind, bb_per_100=mean,
                uncertainty=dict(method='approximate-95-percent-t-on-block-scores', blocks=count,
                                 sd_bb_per_100=spread, status=status, interval=interval))
