# -*- coding: utf-8 -*-
"""《开放空间》本地服务端 —— 经济系统：物品构造 / 发放 / 消耗 / 奖励抽取

全部基于 gwnet 的消息类构造 ItemDetail 等结构；与 state.PlayerState 配合。
"""
import random, time
import gwnet
import configs


def item_tag(item_id):
    return configs.item_tag(item_id)


def make_detail(item_id, num, is_new=True):
    """构造 ItemDetail{mainItem{itemId,itemTag,isNew,baseItem{itemId,num}}}。"""
    d = gwnet.new_message('ItemDetail')
    mi = d.mainItem
    mi.itemId = int(item_id)
    mi.itemTag = item_tag(item_id)
    mi.isNew = bool(is_new)
    mi.baseItem.itemId = int(item_id)
    mi.baseItem.num = int(num)
    return d


def make_base_item(item_id, num):
    b = gwnet.new_message('BaseItem')
    b.itemId = int(item_id)
    b.num = int(num)
    return b


def grant(state, items, is_new=True):
    """发放 [(itemId,num)]，返回 [ItemDetail]。"""
    out = []
    for iid, num in items:
        iid = int(iid); num = int(num)
        if num <= 0:
            continue
        state.grant(iid, num)
        out.append(make_detail(iid, num, is_new))
    return out


def spend(state, item_id, num):
    return state.spend(item_id, num)


def roll_weighted(choices):
    """choices: [(value, weight)]，按权重抽一个。"""
    total = sum(w for _, w in choices)
    if total <= 0:
        return choices[0][0] if choices else None
    r = random.uniform(0, total)
    acc = 0
    for v, w in choices:
        acc += w
        if r <= acc:
            return v
    return choices[-1][0]


def roll_reward_pool(pool_id):
    """gacha.json RewardPool 抽取：返回 itemId。"""
    items = configs.reward_pool_items(pool_id)
    if not items:
        return None
    return random.choice(items)


def roll_generic_pool(pool_id):
    """reward.json RewardPool -> RewardItemPool 抽取：返回 (itemId, num)。"""
    loot = configs.reward_pool_loot(pool_id)
    if not loot:
        return None
    x = random.choice(loot)
    return x['itemId'], random.randint(x['min'], x['max'])


CHAR_CARD_IDS = None


def char_card_set():
    """角色卡牌物品 ID 集合（character.ItemID）。"""
    global CHAR_CARD_IDS
    if CHAR_CARD_IDS is None:
        CHAR_CARD_IDS = {}
        for cid, r in configs.characters().items():
            CHAR_CARD_IDS[int(r.get('ItemID') or 0)] = int(cid)
    return CHAR_CARD_IDS


def grant_card(state, item_id):
    """发放抽卡结果 item_id：若是角色卡 → 新角色入队 / 重复转碎片；返回 [ItemDetail]。"""
    cards = char_card_set()
    if item_id in cards:
        cid = cards[item_id]
        if not state.char(cid):
            state.add_char(cid, 1)
            return [make_detail(item_id, 1)]
        frag = configs.char_fragment_item(cid)
        n = 30
        if frag:
            state.grant(frag, n)
            return [make_detail(frag, n)]
        return [make_detail(item_id, 1)]
    state.grant(item_id, 1)
    return [make_detail(item_id, 1)]


def push_pack(state, changed=None, with_equips=False, with_fashions=False):
    """构造 1400 PackNotice body（changed=[(id,num)] 只发变更，None=全量）。返回 message。

    with_equips=True 时追加全部装备实例（武器/防具/挂画）——官方登录 burst 的
    1400 就是「货币 + 装备实例」一起下发，客户端要靠它把 1006 里 equipmentPresets
    引用的 instanceId 还原成真实装备，否则角色/背包 UI 读不到装备。
    """
    m = gwnet.new_message('PackNotice')
    m.status = gwnet.STATUS_OK
    if changed is None:
        snap = state.items_snapshot()
        items = [(k, v) for k, v in snap.items()]
    else:
        items = changed
    for iid, num in items:
        d = make_detail(iid, num, True)
        m.items.append(d)
    if with_equips:
        import equips
        for d in equips.all_item_details(state):
            m.items.append(d)
    if with_fashions:
        # 时装也以背包物品（itemTag=Fashion + outfit 子消息）下发：客户端
        # Inutan/BagModel.cs:2289-2336 只认这种形态，看到就 AddFashions 建拥有列表。
        import fashions
        seen = {int(it.mainItem.itemId or 0) for it in m.items}
        for d in fashions.all_item_details(state):
            iid = int(d.mainItem.itemId or 0)
            if iid and iid in seen:
                continue
            m.items.append(d)
            if iid:
                seen.add(iid)
        # 角色当前/default 外观对应的时装必须出现在“已拥有”列表里。
        # 空背包新档通常关闭了「时装全解锁」，衣柜为空；客户端找不到
        # hair/clothes 时会回落成基础外观（橙发+白T+红短裤）。
        for cid_s in (state.d.get('characters') or {}):
            try:
                cid = int(cid_s)
            except (TypeError, ValueError):
                continue
            for fid in fashions.default_ids(cid):
                if fid in seen:
                    continue
                m.items.append(fashions.item_detail(fid, st=state))
                seen.add(fid)
    return m


def now_ms():
    return int(time.time() * 1000)

def pack_of(items):
    """构造只含指定 [(itemId, num)] 的 1400 PackNotice（用于主动推送奖励）。"""
    return push_pack(None, changed=list(items))


def pack_abs(state, item_ids):
    """构造只含指定物品、num=存档当前**绝对数量**的 1400 PackNotice。

    ★ 协议口径：PackNotice 的 baseItem.num 是「变更后的总数」，不是增量。
    BagsSystem.OnInventoryNotice → BagModel.AddItem 里直接
    `itemModel2.Count = itemModel.Count`；把奖励数量当 1400 发会把背包数量
    改成奖励数（例如领 7 个道具后显示 7 个），消耗也不掉。
    消耗到 0 的物品要显式发 num=0，客户端才会清掉对应格子。
    """
    ids = []
    for iid in item_ids:
        iid = int(iid)
        if iid > 0 and iid not in ids:
            ids.append(iid)
    return push_pack(state, changed=[(iid, state.item_count(iid)) for iid in ids])
