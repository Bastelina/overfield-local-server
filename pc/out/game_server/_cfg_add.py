# ---------------- 能力徽章 AbilityBadge（achieve.json: NewFunctionOfAchievement=9 / 501xxxxx） ----------------
def ability_badge_achieves():
    """{achieveId: countParam}：能力徽章成就（50100000..50199999 且 NewFunctionOfAchievement=9）。"""
    out = {}
    for r in rows('achieve', 'Achieve'):
        aid = int(r.get('ID') or 0)
        if 50100000 <= aid < 50200000 and r.get('NewFunctionOfAchievement') == 9:
            out[aid] = int(r.get('CountParam') or 1)
    return out


# ---------------- 考古图鉴 ArchaeologyAchieve（archaeologyachieve.json） ----------------
def archaeology_achieve_groups():
    """[{type: EArchaeologyType, items: [{id, reward_id}]}]

    配置 NewArchaeologyType 与 EArchaeologyType 数值一致（官方 s2c_4524 已核对：
    150000101=TreasureMap(1)、150000401=Utensil(2)、150000301=Furniture(3)、
    150000201=Shovel(4)、1500005xx 无类型=Book(0)）。
    """
    groups = []
    for r in rows('archaeologyachieve', 'ArchaeologyAchieve'):
        items = [{'id': int(i['AchieveID']), 'reward_id': int(i.get('RewardID') or 0)}
                 for i in (r.get('Items') or []) if i.get('AchieveID')]
        if not items:
            continue
        groups.append({'type': int(r.get('NewArchaeologyType') or 0), 'items': items})
    return groups


def archaeology_achieve_map():
    """{achieveId: rewardId}。"""
    out = {}
    for g in archaeology_achieve_groups():
        for it in g['items']:
            out[it['id']] = it['reward_id']
    return out
