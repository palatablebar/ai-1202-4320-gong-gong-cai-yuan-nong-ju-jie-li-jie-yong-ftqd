from toolturn.handoff_plan.relay import RELAY_DEPTH_CAP, walk
from toolturn.primitives import Problem
from unittest import TestCase


def receipt(keys, nxt):
    return {'result': {'rows': [{'key': k} for k in keys],
                       'continuation': {'follows': nxt}}}


class FakeStore:
    def __init__(self, packets):
        self.packets = packets

    def __call__(self, connection, owner, request):
        return self.packets.get(request)


class TestRelayWalk(TestCase):
    def setUp(self):
        # c -> b -> a -> 首张（continuation 指向 a 自身，链在此终止）
        self.store = FakeStore({
            'a': receipt(['k1'], 'a'),
            'b': receipt(['k2'], 'a'),
            'c': receipt(['k3', 'k1'], 'b'),
        })

    def test_walk_collects_every_offered_key_once(self):
        seen, hops = walk(None, 'owner', 'c', self.store)
        self.assertEqual(seen, {'k1', 'k2', 'k3'})
        self.assertEqual(hops, 3)

    def test_walk_without_follows_is_empty(self):
        self.assertEqual(walk(None, 'owner', None, self.store), (frozenset(), 0))

    def test_unknown_previous_request_is_named(self):
        with self.assertRaisesRegex(Problem, 'UNKNOWN_PREVIOUS_REQUEST'):
            walk(None, 'owner', 'missing', self.store)

    def test_self_reference_is_rejected_before_lookup(self):
        with self.assertRaisesRegex(Problem, 'SELF_REFERENCE'):
            walk(None, 'owner', 'solo', FakeStore({}), current_request='solo')

    def test_cycle_is_detected(self):
        cyclic = FakeStore({
            'a': receipt(['k1'], 'b'),
            'b': receipt(['k2'], 'a'),
        })
        with self.assertRaisesRegex(Problem, 'FOLLOW_UP_LOOP_DETECTED'):
            walk(None, 'owner', 'a', cyclic)

    def test_chain_depth_is_capped(self):
        packets = {}
        for index in range(RELAY_DEPTH_CAP + 5):
            nxt = f'n{index - 1}' if index else 'n0'
            packets[f'n{index}'] = receipt([f'k{index}'], nxt)
        with self.assertRaisesRegex(Problem, 'FOLLOW_UP_CHAIN_TOO_LONG'):
            walk(None, 'owner', f'n{RELAY_DEPTH_CAP + 4}', FakeStore(packets))
