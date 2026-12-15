"""Reconstruct the blocked scope of the 18:16 check. These are never device receipts."""
from ..clone import lifecycle, report


BLOCK = "12 月 15 日 18:16 预检读取机型超时，未建会、未执行。"
EXPECT = {
    'F0002': '出现应用内搜索框，离开后恢复首页。',
    'F0003': '从首页进入用户中心，返回后恢复首页。',
    'F0005': '可进入选择页。若出现授权提示则记录并返回，不确认授权。',
    'F0007': '在搜索状态再次激活搜索，检查焦点和可观察变化。无变化不能判通过。',
    'F0008': '从搜索页进入用户中心，返回后保留原搜索状态。',
    'F0009': '从搜索状态检查是否进入选择页，遇到授权提示则返回。',
    'F0010': '回到首页，搜索框消失，原有清单不变。',
    'F0011': '仅在空搜索框输入临时词，回读完全一致，再清空并核对初始状态。',
    'F0017': '到达任务管理页，不操作任何既有任务。',
    'F0028': '出现常见问题页，能返回同一来源。',
    'F0033': '出现关于页，能返回同一来源。',
    'F0038': '确认隐私政策入口及页标题，不接受条款。',
}
RESTRICTED = {
    'F0014': '会员购买涉及支付。', 'F0015': '不提交兑换码。', 'F0016': '不迁移账户权益。',
    'F0018': '一键修复可能影响已有环境。', 'F0019': '未确认隐藏功能的影响范围。',
    'F0029': '不提交反馈。', 'F0030': '不触发分享或发送。', 'F0031': '不发布评分。',
    'F0032': '不更改全局语言。', 'F0039': '外部网站不在应用内验证范围。',
}


def blocked_cases(rows):
    chain = [lifecycle._case(i) for i in range(len(lifecycle.CHAIN))]
    for case in chain:
        case.update(module="预检受阻 · 分身全链路", reason=BLOCK)
    for row in rows:
        fid = row['id']
        why = RESTRICTED.get(fid, '')
        if fid in ('F0020','F0021','F0025','F0026'):
            why = '全局设置不属于测试分身专属选项，保留原值。'
        if fid not in EXPECT and not why:
            why = '须先证明用途和归属，未经确认只定位，不操作。'
        expected = EXPECT.get(fid, '只核对入口可见性，保持数据和设置原样。')
        chain.append(dict(id=fid, module='预检受阻 · ' + row['source'], label=row['label'],
                          precondition='原机身份核对通过，独占工作台会话。从 Clone App 首页开始。',
                          steps=row['steps'] + [why or expected], expected=expected, runnable=False,
                          status='blocked', reason=BLOCK + why, first=None, replay=None))
    return chain


def export(out, rows):
    payload = report.export(out, report.CONTRACT['target']['package'], blocked_cases(rows))
    if report.verify_exports(out) != payload:
        raise ValueError('预检输出不一致')
    return payload
