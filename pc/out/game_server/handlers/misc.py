# -*- coding: utf-8 -*-
"""杂项：GM 码 / 简单命令。"""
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
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(1, (_R + r'/out/server_skel'))
import gwnet, economy, stage_unlock
from . import on

# 这两个星云树（徽章 / 能力）图文引导会铺满全屏，但目标按钮在本地服
# 的预解锁状态下不可点，遮罩无法关闭。固定回“已显示”跳过；其它引导不受影响。
_BROKEN_GUIDE_KEYS = {
    '引导图片_引导界面-点击徽章按钮_能力',
    '引导图片_引导界面-点击徽章能力按钮',
}


def _err(name):
    m = gwnet.new_message(name)
    m.status = 2
    return m


@on(1013)
async def h_gm_code(sess, head, msg):
    """GM 码格式：'<itemId> <num>' 或 'add <itemId> <num>'。"""
    st = sess.state
    rsp = gwnet.new_message('GmCodeRsp')
    if os.environ.get('GS_PUBLIC') == '1' and os.environ.get('GS_ALLOW_GM') != '1':
        rsp.status = 2
        rsp.result = 'GM disabled on public server'
        sess.send(1014, rsp, head.packet_id)
        sess.log('GM code denied on public server')
        return
    rsp.status = gwnet.STATUS_OK
    param = (msg.param or '').strip()
    toks = param.split()
    done = []
    try:
        if toks and toks[0].lower() in ('add', 'give'):
            toks = toks[1:]
        if len(toks) >= 1:
            iid = int(toks[0])
            num = int(toks[1]) if len(toks) > 1 else 1
            economy.grant(st, [(iid, num)])
            ri = rsp.reward_infos.add()
            ri.item_id = iid
            ri.num = num
            ri.level = 1
            done.append('%d x%d' % (iid, num))
            await sess.push(1400, economy.push_pack(st))
    except ValueError:
        pass
    rsp.result = 'grant ok: ' + ', '.join(done) if done else 'no grant (usage: <itemId> <num>)'
    sess.send(1014, rsp, head.packet_id)
    sess.log('GM code "%s" -> %s' % (param, rsp.result))


@on(1211)
async def h_set_archive(sess, head, msg):
    """SetArchiveInfo：客户端把引导完成标志存服务端。"""
    st = sess.state
    key = msg.key or ''
    value = msg.value or ''
    st.archive_set(key, value)
    rsp = gwnet.new_message('SetArchiveInfoRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.key = key
    rsp.value = value
    sess.send(1212, rsp, head.packet_id)
    sess.log('archive set %s = %r' % (key, value))


@on(1213)
async def h_get_archive(sess, head, msg):
    """GetArchiveInfo：下发服务端档案。

    关键键：BlessingTreeTutotal='1'（祈愿树 9 页教学不再弹）。
    “引导图片_*” 是客户端一次性图文引导（UIGuideSystem.CreateGuideModule(isOnce=true)）：
    空值 = 没看过，客户端会实例化引导 prefab；非空 = 已看过，直接跳过。
    这里默认放行，客户端看完后自己会发 SetArchiveInfo（1211）记录，下次就不再弹。
    星云树的两个徽章能力引导会全屏遮挡且目标不可点，固定跳过（见 _BROKEN_GUIDE_KEYS）。
    控制面板「引导 / 解锁」可关闭图文引导；旧的 GUIDE_IMAGES_OFF 空文件仍兼容，
    存在时优先静音。
    """
    st = sess.state
    key = msg.key or ''
    value = st.archive_get(key)
    _off = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'GUIDE_IMAGES_OFF')
    if key.startswith('引导图片_'):
        if (not stage_unlock.get('guide_images') or key in _BROKEN_GUIDE_KEYS
                or os.path.exists(_off)):
            value = '已显示'
    elif key == 'BlessingTreeTutotal':
        # 默认静音；面板开启教学后放行。客户端若自己记录了非 '1' 的完成值，
        # 就尊重它，避免每次登录都重复弹。
        if not stage_unlock.get('blessing_tree_tutorial'):
            value = '1'
        elif value == '1':
            value = ''
    rsp = gwnet.new_message('GetArchiveInfoRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.key = key
    rsp.value = value
    sess.send(1214, rsp, head.packet_id)
    sess.log('archive get %s -> %r' % (key, value))


@on(1933)
async def h_send_chat(sess, head, msg):
    """聊天发送：单人服没有其他玩家，只把文本回显给发送者。

    客户端 UIChatSystem.<SendMessageData>b__0 要求 status==OK，并用 rsp.text
    作为气泡/频道列表里显示的消息内容；此前落 generic OK 会得到空文本。
    """
    rsp = gwnet.new_message('SendChatMsgRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.text = msg.text or ''
    sess.send(1934, rsp, head.packet_id)
    sess.log('chat send -> %r' % rsp.text)
