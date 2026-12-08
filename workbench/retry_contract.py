"""Host-only report replay: bind required selection and the ordered validated rules."""
from collections import Counter
import re


def encode(order, explicit):
    if (type(explicit) is not bool or not isinstance(order, list)
            or any(not isinstance(h, str) or not re.fullmatch('[0-9a-f]{64}', h) for h in order)
            or len(order) != len(set(order))):
        raise ValueError('复跑执行契约缺失或损坏')
    return '.'.join(['v2', 'explicit' if explicit else 'auto', *order])


def resolve(token, rules, hashes):
    version, selector, *order = token.split('.')
    explicit = selector == 'explicit'
    if (version != 'v2' or token != encode(order, explicit)
            or Counter(order) != Counter(hashes.values())):
        raise ValueError('复跑规则集合或选择契约与原报告不符')
    by_hash = {hashes[r['id']]: r for r in rules}
    return [by_hash[h] for h in order], explicit
