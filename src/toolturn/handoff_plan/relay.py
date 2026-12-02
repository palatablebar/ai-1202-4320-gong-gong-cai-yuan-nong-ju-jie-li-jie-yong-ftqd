from ..primitives import Problem, key

# 续翻链最多回溯多少张已回执，防止人为构造的超长链把查询拖垮。
RELAY_DEPTH_CAP = 256


def offered_keys(response):
    """一张回执里真正向轮值管理员出示过的农具键（本页 rows）。"""
    return tuple(entry['key'] for entry in response.get('rows', ()))


def walk(connection, owner, follows, loader, current_request=None):
    """沿 follows 反向走完同身份的续翻链，汇总历次已出示的农具。

    每张回执只记录它本页真正出示过的键；已被报修撤回或时段占满的旧备选
    自然不会再进候选，但它的键仍留在已出示集合里，保证同一条续翻链无重。
    新上架或提前归还后重新合规的农具会被实时召回，再由这里统一去重。
    """
    if not follows:
        return frozenset(), 0
    start = key(follows, 'follows')
    if current_request is not None and start == current_request:
        raise Problem('SELF_REFERENCE', 'follows', 409)
    seen = set()
    visited = set()
    hops = 0
    cursor = start
    while cursor:
        if cursor in visited:
            raise Problem('FOLLOW_UP_LOOP_DETECTED', 'follows', 409)
        visited.add(cursor)
        packet = loader(connection, owner, cursor)
        if packet is None:
            raise Problem('UNKNOWN_PREVIOUS_REQUEST', 'follows', 404)
        hops += 1
        if hops > RELAY_DEPTH_CAP:
            raise Problem('FOLLOW_UP_CHAIN_TOO_LONG', 'follows', 409)
        seen.update(offered_keys(packet['result']))
        nxt = packet['result'].get('continuation', {}).get('follows')
        # 首张（无前驱）回执的 continuation 指向自身，那不是链的下一跳。
        cursor = None if not nxt or nxt == cursor else nxt
    return frozenset(seen), hops
