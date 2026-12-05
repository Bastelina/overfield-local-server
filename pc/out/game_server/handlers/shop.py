# -*- coding: utf-8 -*-
"""商店：1675 商品列表 / 1677 购买（原生实现，纯配置驱动，无 pcap 复用）。

配置模型（out/config_json/shop.json）：
  Info  商店页 {ID, UIIndex, TextID, IconID, GridID, ItemIDs, NewShopType}
  Grid  格子组 {ID, Items:[{GridID, Index, ShopPoolID, BuyMaxCount, NewShopRefreshType, RefreshTime, GoodsID}]}
  Pool  奖池   {ID, Items:[{ItemID, ItemNum, Index, Discount, ShopCurrencyItem:[{CurrencyID, Price}]}]}
官方抓包佐证（out/analysis/capture_decoded）：
  c2s_1675_ShopInfoReq {shopId: 400} -> s2c_1676_ShopInfoRsp 里
  grids[].id = shopId、gridId = Grid.Items[].GridID、poolId = ShopPoolID、poolIndex = 1。
"""
import os as _os
def _find_root(_p=__file__):
    _d = _os.path.dirname(_os.path.abspath(_p))
    while True:
        if _os.path.isdir(_os.path.join(_d, 'out')) and _os.path.isdir(_os.path.join(_d, 'scripts')):
            return _d
        _n = _os.path.dirname(_d)
        if _n == _d:
            raise RuntimeError('portable root not found')
        _d = _n
_R = _find_root()
_G = _os.path.join(_os.path.dirname(_R), 'Game')
_LAU = _os.path.dirname(_os.environ.get('LOCALAPPDATA') or _os.path.join(_os.path.expanduser('~'), 'AppData', 'Local'))
_PY = _os.path.join(_R, 'python')
_PYEXE = _os.path.join(_PY, 'python.exe')
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(1, (_R + r'/out/server_skel'))
import gwnet, configs, economy
from . import on


def _bought(st, shop_id, grid_id):
    return int((st.d.get('shop') or {}).get('%d:%d' % (shop_id, grid_id), 0))


def _set_bought(st, shop_id, grid_id, n):
    st.d.setdefault('shop', {})['%d:%d' % (shop_id, grid_id)] = int(n)
    st.dirty = True


def _grid_msg(shop_id, item, st):
    """配置里的一个格子 -> Pb.ShopGrid。"""
    g = gwnet.new_message('ShopGrid')
    g.id = int(shop_id)
    g.gridId = int(item.get('GridID') or 0)
    g.poolId = int(item.get('ShopPoolID') or 0)
    pool = configs.shop_pool(g.poolId)
    g.poolIndex = int(pool[0].get('Index') or 1) if pool else 1
    g.buyTimes = _bought(st, shop_id, g.gridId)
    g.updateTime = 0
    return g


@on(1675)
async def h_shop_info(sess, head, msg):
    shop_id = int(msg.shopId)
    st = sess.state
    rsp = gwnet.new_message('ShopInfoRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.shopId = shop_id
    for item in configs.shop_grid_items(shop_id):
        rsp.grids.append(_grid_msg(shop_id, item, st))
    sess.send(1676, rsp, head.packet_id)
    sess.log('shop %d -> %d grids' % (shop_id, len(rsp.grids)))


@on(1677)
async def h_shop_buy(sess, head, msg):
    st = sess.state
    shop_id = int(msg.shopId)
    grid_id = int(msg.gridId)
    times = max(1, int(msg.buyTimes or 1))
    rsp = gwnet.new_message('ShopBuyRsp')
    rsp.shopId = shop_id

    item = None
    for it in configs.shop_grid_items(shop_id):
        if int(it.get('GridID') or 0) == grid_id:
            item = it
            break
    pool = configs.shop_pool(int(item.get('ShopPoolID') or 0)) if item else []
    if item is None or not pool:
        rsp.status = 2
        sess.send(1678, rsp, head.packet_id)
        sess.log('shop buy %d/%d denied (bad grid)' % (shop_id, grid_id))
        return

    maxc = int(item.get('BuyMaxCount') or -1)
    bought = _bought(st, shop_id, grid_id)
    if maxc >= 0 and bought + times > maxc:
        rsp.status = 2
        sess.send(1678, rsp, head.packet_id)
        sess.log('shop buy %d/%d denied (limit %d, bought %d)' % (shop_id, grid_id, maxc, bought))
        return

    pi = pool[0]
    prices = configs.shop_currency_price(pi)
    total = [(cid, price * times) for cid, price in prices if cid]
    # 先整体校验货币，避免扣一半
    for cid, need in total:
        if st.item_count(cid) < need:
            rsp.status = 2
            sess.send(1678, rsp, head.packet_id)
            sess.log('shop buy %d/%d denied (need %d x%d)' % (shop_id, grid_id, cid, need))
            return
    for cid, need in total:
        st.spend(cid, need)

    grants = []
    item_id = int(pi.get('ItemID') or 0)
    if item_id:
        grants.append((item_id, int(pi.get('ItemNum') or 1) * times))
    add_id = int(pi.get('AddItemID') or 0)
    if add_id:
        grants.append((add_id, int(pi.get('AddItemNum') or 0) * times))
    details = economy.grant(st, grants) if grants else []
    _set_bought(st, shop_id, grid_id, bought + times)

    rsp.status = gwnet.STATUS_OK
    rsp.grids.CopyFrom(_grid_msg(shop_id, item, st))
    for d in details:
        rsp.items.append(d)
    sess.send(1678, rsp, head.packet_id)
    sess.log('shop buy %d/%d x%d -> %s' % (shop_id, grid_id, times,
             ','.join('%d:%d' % g for g in grants)))
    await sess.push(1400, economy.pack_abs(
        st, [cid for cid, _ in total] + [iid for iid, _ in grants]))
