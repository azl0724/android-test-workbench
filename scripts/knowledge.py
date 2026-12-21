"""Read the repository's two Markdown tables. No model, network, or device."""
import argparse
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
TOPICS = ('探索', '断言', '视觉')
BJT = timezone(timedelta(hours=8))
WAIT, RUN = 30, 14
COLUMNS = ('问题', '项目关联', '原理', '源码与许可', '复用位置', '代价与收益', '最小实验', '建议')


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def refs(value, prefix):
    if value == '-':
        return []
    ids = value.split()
    check(ids and len(ids) == len(set(ids)) and
          all(re.fullmatch(prefix + '[0-9]{3,}', i) for i in ids), f'引用格式不符 {value}')
    return ids


def visible(text):
    """Only plain Markdown is authoritative. Preserve gaps at block boundaries."""
    lines, fence, comment = [], None, False
    for line in text.splitlines():
        if fence:
            if re.fullmatch(r' {0,3}' + fence[0] + '{' + str(len(fence)) + r',}\s*', line):
                fence = None
        elif comment or '<!--' in line:
            if not comment:
                check('|' not in line.split('<!--', 1)[0], '表内不允许行内注释')
            if '-->' in line:
                check('|' not in line.rsplit('-->', 1)[1], '表内不允许行内注释')
            comment = line.rfind('<!--') > line.rfind('-->') or '-->' not in line
        elif match := re.match(r' {0,3}(`{3,}|~{3,})', line):
            fence = match[1]
        elif not line.startswith(('    ', '\t', '>')):
            lines.append(line)
            continue
        lines.append('')
    check(not fence and not comment, '代码块或注释未闭合')
    return '\n'.join(lines)


TABLES = {
    'T': ('## 任务卡', '| 任务 | 主题 | R | ADR | defect | 负责人 | 动作 | 验收 |'),
    'R': ('## 研究记录', '| 编号 | 主题 | 来源 | 提出 | CTO 批准 | 完成研究 | 实验开始 | 有结论 | 采纳 ADR |'),
}


def records(text):
    lines = visible(text).splitlines()
    for kind, (title, header) in TABLES.items():
        check(lines.count(title) == lines.count(header) == 1, f'缺少或重复表头 {title}')
        i = lines.index(header)
        check(next((h for h in reversed(lines[:i]) if h.startswith('#')), '') == title
              and i + 1 < len(lines) and lines[i+1] == '| --- ' * (header.count('|') - 1) + '|',
              f'表格不在对应小节或缺少分隔行 {title}')
        gap = False
        for line in lines[i+2:]:
            if not line.strip():
                gap = True
                continue
            if gap:
                check(not re.match(r'^\s*\|?\s*[TR][0-9]+\s*\|', line), f'正式表中间有空行或注释 {title}')
                break
            check(line.startswith('|') and line[1:].lstrip().startswith(kind),
                  f'记录类型或首列分隔符错误 {title}')
            yield line


def analyze(text, today):
    research, tasks, weeks, archive = {}, {}, {}, {}
    for line in records(text):
        row = [s.strip() for s in line.rstrip()[1:-1].split('|')]
        key = row[0]
        check(line.rstrip().endswith('|') and re.fullmatch('[RT][0-9]{3,}', key)
              and all(row) and len(row) > 1 and row[1] in TOPICS, f'行格式错误 {key}')
        check(key not in tasks and key not in research, f'重复编号 {key}')
        if key.startswith('T'):
            check(len(row) == 8, f'缺少任务字段 {key}')
            tasks[key] = dict(topic=row[1], research=refs(row[2], 'R'), adr=refs(row[3], 'ADR-'),
                              defect=refs(row[4], 'DEF-'), owner=row[5], action=row[6], expect=row[7])
            continue
        check(len(row) == 9 and row[2] in ('主动', '需求'), f'研究字段不符 {key}')
        dates = [date.fromisoformat(v) if v != '-' else None for v in row[3:8]]
        proposed, approved, done, start, end = dates
        check(proposed and all(d is None or d <= today for d in dates), f'日期异常 {key}')
        for earlier, later in zip(dates, dates[1:]):
            check(later is None or earlier and earlier <= later, f'缺审批或日期倒置 {key}')
        if row[2] == '主动':
            week = proposed.isocalendar()[:2]
            weeks[week] = weeks.get(week, 0) + 1
            check(weeks[week] <= 2, f'主动建议超过每周两条 {key}')
        decision = refs(row[8], 'ADR-')
        check(not decision or end and len(decision) == 1, f'未有实验结论或采纳决策不唯一 {key}')
        research[key] = dict(topic=row[1], approved=approved, done=done, start=start, end=end,
                             adr=decision, track=row[2])
        if done and not start and (today - done).days >= WAIT:
            archive[key] = '未进实验'
        if start and not end and (today - start).days >= RUN:
            archive[key] = '实验无结论'
    for task, fields in tasks.items():
        for rid in fields['research']:
            check(rid in research and research[rid]['done'], f'{task} 引用未知或未完成研究 {rid}')
    finished = {i for i, r in research.items() if r['done']}
    used = {i for t in tasks.values() for i in t['research']} & finished
    adopted = {i for i in used if research[i]['adr']}
    return dict(completed=len(finished), eligible=len(used), adopted=len(adopted),
                rate=f'{len(adopted)}/{len(used)}' if used else '—', archive=archive,
                active=sorted(finished - archive.keys()), research=research, tasks=tasks,
                proposals=weeks.get(today.isocalendar()[:2], 0))


def validate(docs, report):
    def read(folder, key):
        p = docs / folder / (key + '.md')
        check(p.is_file() and not p.is_symlink(), f'引用文件缺失 {key}')
        return visible(p.read_text(encoding='utf-8'))

    pages = {p.stem for p in (docs / 'research').glob('R*.md') if p.stem != 'README'}
    check(pages == set(report['research']), '研究页与索引编号不一致')
    for key, entry in report['research'].items():
        body = read('research', key)
        check(re.search(r'https?://\S+', body) and body.startswith('# ' + key + ' '),
              f'缺编号或来源 {key}')
        if entry['done']:
            check(re.findall('^## (.+)$', body, re.M)[:8] == list(COLUMNS)
                  and all(s.strip() for s in re.split('^## .+$', body, flags=re.M)[1:9]),
                  f'研究八问不完整 {key}')
        elif not entry['approved']:
            check(len(body) <= 550 and '值得' in body and '## 最小实验' not in body,
                  f'未审批仅留半页建议和价值 {key}')
        if entry['end']:
            check('## 实验结论' in body and '证据' in body.split('## 实验结论')[-1],
                  f'实验缺证据 {key}')
        for decision in entry['adr']:
            record = read('decisions', decision)
            rulings = re.findall(r'^## CTO 裁定\n(.*?)(?=^#|\Z)', record, re.M | re.S)
            votes = [v for r in rulings for v in r.splitlines() if v.strip()]
            check(len(rulings) == 1 and '## 异议记录' in record.splitlines()
                  and all(re.fullmatch(r'采纳 R[0-9]{3,}', v) for v in votes)
                  and votes.count(f'采纳 {key}') == 1, f'缺明确采纳记录 {key}')
    for task in report['tasks'].values():
        for key in task['adr']:
            check('## 异议记录' in read('decisions', key), f'缺异议记录 {key}')
        for key in task['defect']:
            read('defects', key)


def context(report, task_id):
    check(task_id in report['tasks'], '任务卡不存在')
    task = report['tasks'][task_id]
    yield f"{task_id} · {task['owner']} · {task['action']}。验收要求为{task['expect']}。"
    for field, folder in [('research', 'research'), ('adr', 'decisions'), ('defect', 'defects')]:
        for key in task[field]:
            if key in report['archive']:
                yield f'{key} 已归档，仅保留历史引用'
                continue
            yield f'docs/{folder}/{key}.md'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--task', help='按任务卡载入显式引用和摘要')
    mode.add_argument('--topic', choices=TOPICS, help='起草新卡，按主题建议有效引用')
    args = parser.parse_args()
    docs = ROOT / 'docs'
    index = docs / 'knowledge-index.md'
    report = analyze(index.read_text(encoding='utf-8'), datetime.now(BJT).date())
    validate(docs, report)
    print('已完成 {completed}　任务引用 {eligible}　已采纳 {adopted}　采纳率 {rate}　'
          '本周主动建议 {proposals}/2'.format(**report))
    if args.task:
        for line in context(report, args.task):
            if line.startswith('docs/'):
                data = (ROOT / line).read_bytes()
                print(line, sha256(data).hexdigest())
                print(data.decode('utf-8'))
            else:
                print(line)
    else:
        for rid in report['active']:
            if not args.topic or report['research'][rid]['topic'] == args.topic:
                print('可参考', rid, report['research'][rid]['topic'], f'docs/research/{rid}.md')
        if args.topic:
            for folder in ('decisions', 'defects', 'test-design'):
                for path in sorted((docs / folder).glob('*.md')):
                    if f'适用主题　{args.topic}' in map(str.strip, path.read_text(encoding='utf-8').splitlines()):
                        print('可参考', path.stem, args.topic, path.relative_to(ROOT))
        else:
            for key, why in sorted(report['archive'].items()):
                print('自动归档', key, why)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit('索引检查失败 · ' + str(exc))
