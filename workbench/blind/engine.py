"""Bounded discovery and independent replay over the same guarded device protocol."""
import time
from .common import POLICY, canonical, put, require, sha
from .screen import catalog_rank, dismiss_update
from .device import OutsideTarget, now, valid_device_pairs, valid_diagnostic, valid_foreground_check


class Limit(Exception):
    pass


class Stopped(BaseException):
    pass


class UnknownAction(RuntimeError):
    """The driver cannot establish whether the last command took effect."""


def blank():
    return dict(frames=[], events=[], entries=[], states={}, end='', sessions=[],
                actions=0, depth=0, phase='准备', elapsed=0)


def feature_rows(run):
    # Scroll is transport. A feature is an independently identifiable entry.
    return [r for r in run['entries'] if r['entry']['kind'] == 'tap']


def cases_from(rows):
    return [dict(id='C'+r['id'][1:], feature=r['id'], module=r['module'],
                 label=r['entry']['label'], origin=r['from'], path=r['path'],
                 target=r.get('to'), precondition=r['path'][0]['source'],
                 evidence=r['proof'], runnable=r['status']=='observed',
                 reason=r['reason'], basis='首次探索观察，未提供业务规范') for r in rows]


def seal(folder, run, target):
    plan = {'target': target, 'cases': cases_from(feature_rows(run))}
    data = canonical(plan)
    path = folder / 'frozen.json'
    with path.open('xb') as f:
        f.write(data)
    path.chmod(0o400)
    run['plan_sha256'] = sha(data)
    put(folder/'run.json', run)
    return plan


def load_sealed(folder, digest):
    data = (folder / 'frozen.json').read_bytes()
    require(sha(data) == digest, '复测前用例摘要不一致')
    import json
    return json.loads(data)


class Engine:
    def __init__(self, folder, run, phone, guard, limits=POLICY):
        self.folder, self.run, self.phone, self.guard = folder, run, phone, guard
        self.limits = limits
        if getattr(phone, 'scoped', False) and hasattr(phone, 'retry_guard'):
            phone.retry_guard = self.budget
        self.current = self.frame = None
        self.start = time.monotonic()
        self.times = {}
        self.scrolled = set()
        self.unconfirmed_scroll = False
        self.exploring = False

    def save(self):
        if self.exploring:
            self.run['elapsed'] = round(time.monotonic()-self.start, 3)
        put(self.folder/'run.json', self.run)

    def budget(self):
        self.guard()
        if self.exploring:
            if self.run['actions'] >= self.limits['max_device_actions']:
                raise Limit('设备动作达到上限')
            if time.monotonic() - self.start >= self.limits['max_exploration_seconds']:
                raise Limit('探索时间达到上限')

    def _sample(self, launching):
        try:
            return self.phone.observe(launching)
        except OutsideTarget as exc:
            # Only a confirmed session start can spend the spare read. A tap,
            # an uncertain launch or a new barrier never earns another try.
            event = self.run['events'][-1] if self.run['events'] else {}
            if not (launching and getattr(self.phone, 'scoped', False)
                    and event.get('session_start') is True and event.get('kind') == 'launch'
                    and 'error' not in event and 'resampled' not in event
                    and exc.code == 'drift'):
                raise
            event['drift_checks'] = [list(exc.changes)]
            if exc.retry_spent:
                raise
            window = getattr(exc, 'window_ms', None)
            inventory = getattr(exc, 'inventory', None)
            try:
                self.budget()
            except Limit:
                raise OutsideTarget('drift') from None
        event['resampled'] = True
        self.save()
        try:
            return self.phone.observe(after_drift=True)
        except OutsideTarget as exc:
            if exc.code == 'drift':
                event['drift_checks'].append(list(exc.changes))
                if event.get('stage') == '探索' and len(self.run['events']) == 1 and not self.run['frames']:
                    data = dict(windows_ms=[window, getattr(exc, 'window_ms', None)])
                    if valid_diagnostic(data, event['drift_checks']):
                        full = dict(data, inventory=inventory)
                        event['launch_diagnostic'] = full if valid_diagnostic(full, event['drift_checks']) else data
            raise
        finally:
            rolls = getattr(self.phone, 'rolling_pairs', None)
            if rolls:
                event['rolling_pairs'] = rolls

    def capture(self, launching=False):
        name = 'frame-%04d' % (len(self.run['frames'])+1)
        pending = self.folder / 'pending.xml'
        try:
            screen, xml, png, front = self._sample(launching)
            if getattr(self.phone, 'scoped', False) and (
                    front != self.phone.package or screen.barrier or not screen.page or not screen.state):
                raise OutsideTarget()
        except BaseException:
            if pending.is_file():
                partial = self.folder / (name+'-partial.xml')
                pending.replace(partial)
                self.run['partial'] = dict(name=partial.name, xml=sha(partial.read_bytes()))
                self.save()
            raise
        put(self.folder/(name+'.xml'), xml)
        put(self.folder/(name+'.png'), png)
        pending.unlink(missing_ok=True)
        f = dict(name=name, at=now(), front=front, state=screen.state,
                 page=screen.page, title=screen.title, barrier=screen.barrier,
                 notice=screen.notice, xml=sha(xml), png=sha(png))
        self.run['frames'].append(f)
        self.current, self.frame = screen, name

    def move(self, op, stage, refresh=False, *, continuation=False):
        self.budget()
        # The first launch of each new session can start on another app's screen.
        # Only the launch receipt and the first in-scope frame belong in the evidence.
        initial = op == 'launch' and self.current is None and getattr(self.phone, 'scoped', False)
        if not initial and (refresh or self.current is None):
            self.capture()
        self.budget()
        kind = op if isinstance(op, str) else op['kind']
        event = dict(stage=stage, kind=kind, before=self.frame, source=None if initial else self.current.state,
                     at=now(), label=op if isinstance(op,str) else op['label'])
        if initial:
            event['session_start'] = True
        if kind == 'tap' and op.get('preparation') == 'dismiss_update':
            event.update(preparation='dismiss_update', entry_key=op['key'])
        if continuation:
            event['continuation'] = True
        self.run['events'].append(event)
        self.save()
        if self.exploring:
            self.run['actions'] += 1
        outside = acknowledged = False
        try:
            result = self.phone.operate(op, self.current)
            acknowledged = True
            if kind == 'scroll' and getattr(self.phone, 'scoped', False):
                require(type(result) is bool, '缺少滚动终点回执')
                event.update(can_scroll_more=result, entry_key=op['key'], container=op['container'])
        except OutsideTarget:
            outside = True
            event['error'] = '已离开采集范围'
            raise
        except Exception:
            # Even a timeout with an empty error string must stop discovery AND
            # replay. A later frame cannot substitute for an action receipt.
            event['error'] = self.run['end'] = '动作结果未知，停止派发'
            raise UnknownAction(event['error']) from None
        finally:
            try:
                uncertain = kind == 'launch' and getattr(self.phone, 'paired', False) and not acknowledged
                if not outside and not uncertain:
                    self.capture(kind == 'launch')
                    event.update(after=self.frame, target=self.current.state,
                                 barrier=self.current.barrier, notice=self.current.notice)
            except OutsideTarget as exc:
                check = getattr(exc, 'foreground_check', None)
                if (initial and getattr(self.phone, 'paired', False) and stage == '探索'
                        and len(self.run['events']) == 1 and not self.run['frames']
                        and exc.code == 'foreground' and valid_foreground_check(check)):
                    self.run['foreground_check'] = check.copy()
                    if check['stage'] == 'handoff' and hasattr(exc, 'handoff_trace'):
                        self.run['handoff_trace'] = exc.handoff_trace
                raise
            finally:
                if initial and getattr(self.phone, 'paired', False):
                    rows = getattr(self.phone, 'device_pairs', None)
                    rejected = len(event.get('drift_checks', [])) + len(event.get('rolling_pairs', []))
                    if (valid_device_pairs(rows) and rows[-1]['matched'] == ('after' in event)
                            and len(rows) == rejected + int('after' in event)):
                        event['device_pairs'] = [row.copy() for row in rows]
                self.save()
        if kind == 'launch':
            self.unconfirmed_scroll = False
        if kind == 'scroll' and event['source'] != event['target']:
            self.scrolled.add(event['target'])
        return event

    def open_root(self, stage):
        # An optional launch prompt is transport. Never try to dismiss it
        # mid-path, count it as a feature, or assume it recurs on replay.
        event = self.move('launch', stage, refresh=True)
        if getattr(self.phone, 'paired', False):
            operation = dismiss_update(self.current)
            if operation:
                event = self.move(operation, stage)
        return event

    def follow(self, path, stage):
        self.open_root(stage)
        for step in path:
            if self.current.barrier:
                break
            if self.current.state != step['source']:
                return '来源状态与首次观察不符'
            matches = [e for e in self.current.choices if e == step['entry'] and not e['reason']]
            if len(matches) != 1:
                return '定位失败或安全条件已改变'
            action = matches[0]
            event = self.move(action, stage)
            if self.current.barrier:
                break
            if action['kind'] == 'scroll' and getattr(self.phone, 'scoped', False):
                # A physical swipe can stop short. Only a recorded end of list
                # permits one more scroll, never a retry after an unknown action.
                expected = step['can_scroll_more']
                if (not self.exploring and expected is False and event['can_scroll_more'] is True
                        and self.current.choices.count(action) == 1):
                    event = self.move(action, stage, continuation=True)
                if self.current.barrier or event['can_scroll_more'] is not expected:
                    self.unconfirmed_scroll = True
                    return '滚动终点与首次观察不符'
            if self.current.state != step['target']:
                self.unconfirmed_scroll = action['kind'] == 'scroll'
                return '实际状态与冻结预期不符'
        return self.current.barrier

    def restore(self, state, path):
        # A repeated-looking viewport is not a verified position.
        if self.unconfirmed_scroll:
            return self.follow(path, '重访') or ('' if self.current.state == state else '无法重访来源状态')
        if self.current.state == state and not self.current.barrier:
            return ''
        # Back is not an inverse scroll. Relaunch and check every known edge.
        if not self.current.barrier and self.current.state not in self.scrolled:
            self.move('back', '返回')
            if self.current.state == state and not self.current.barrier:
                return ''
        why = self.follow(path, '重访')
        return why or ('' if self.current.state == state else '无法重访来源状态')

    def walk(self, path):
        src, evidence = self.current, self.frame
        depth = len(path)
        if src.barrier:
            return
        self.run['depth'] = max(self.run['depth'], depth)
        if self.times.get(src.state, 10**6) <= depth:
            return
        self.times[src.state] = depth
        self.run['states'][src.state] = dict(page=src.page, title=src.title,
                                              depth=depth, frame=evidence)
        todo = []
        for item in src.choices:
            prior = next((r for r in self.run['entries'] if r['from'] == src.state and
                          r['entry']['key'] == item['key']), None)
            if prior and prior['reason'] != '深度达到上限':
                continue
            row = prior or dict(id='F%04d'%(len(self.run['entries'])+1))
            if not prior:
                self.run['entries'].append(row)
            reason = item['reason'] or ('深度达到上限' if depth >= self.limits['max_depth'] else '')
            state = 'blocked' if reason.startswith('受阻') else 'skipped' if reason else 'new'
            action = dict(entry=item, source=src.state, target=None)
            row.update(module=src.title, entry=item, path=path+[action], status=state,
                       reason=reason, proof=[evidence], depth=depth+1)
            row['from'] = src.state
            if not reason:
                todo.append(row)
        self.save()
        # Rank only admitted actions. Discovery IDs and replay order are
        # independent of traversal priority. Leave archived B-01 order alone.
        def priority(row):
            item = row['entry']
            rank = catalog_rank(item['label']) if getattr(self.phone, 'scoped', False) else 0
            return item['kind'] == 'scroll', rank

        for row in sorted(todo, key=priority):
            self.budget()
            why = self.restore(src.state, path)
            if why:
                row.update(status='blocked', reason='无法安全恢复 · '+why)
                self.save()
                continue
            e = row['entry']
            if e not in self.current.choices:
                row.update(status='blocked', reason='控件已变化')
                continue
            try:
                event = self.move(e, '探索')
            except UnknownAction as exc:
                event = self.run['events'][-1]
                row.update(status='blocked', reason=str(exc), proof=[event['before'], event['after']],
                           to=self.current.state, observed=self.current.title)
                row['path'][-1]['target'] = self.current.state
                raise
            dest = self.current
            row.update(proof=[event['before'], event['after']], to=dest.state, observed=dest.title)
            row['path'][-1]['target'] = dest.state
            if 'can_scroll_more' in event:
                row['path'][-1]['can_scroll_more'] = event['can_scroll_more']
            if dest.barrier:
                row.update(status='blocked', reason=dest.barrier)
            elif src.state == dest.state:
                row.update(status='unchanged', reason='未观察到可验证的状态变化')
            elif dest.state in {s['source'] for s in path}:
                row.update(status='cycle', reason='回到上层，导航动作不计功能')
            else:
                row['status'] = 'observed'
                self.walk(row['path'])
            self.save()

    def discover(self):
        self.exploring = True
        self.start = time.monotonic()
        self.run['phase'] = '探索'
        try:
            self.open_root('探索')
            if self.current.barrier:
                self.run['end'] = '首屏受阻 · '+self.current.barrier
            else:
                landing = self.current
                self.walk([])
                self.run['end'] = '候选耗尽'
                if dismiss_update(landing):
                    self.run['end'] = '升级提示仍在，未确认业务首页，未再次关闭'
                elif getattr(self.phone, 'scoped', False) and landing.choices and all(
                        item['reason'] for item in landing.choices):
                    self.run['end'] = '首个页面没有可安全执行的导航，未确认业务首页'
        except Limit as exc:
            self.run['end'] = str(exc)
        finally:
            for row in self.run['entries']:
                if row['status'] == 'new':
                    row.update(status='skipped', reason=self.run['end'] or '任务中断')
            self.save()
            self.exploring = False

    def replay(self, plan):
        require(plan == load_sealed(self.folder, self.run['plan_sha256']) and
                plan['cases'] == cases_from(feature_rows(self.run)), '复测计划与探索结果不符')
        self.run['phase'] = '独立复测'
        by_id = {r['id']: r for r in feature_rows(self.run)}
        for test in plan['cases']:
            if not test['runnable']:
                continue
            self.guard()
            row = by_id[test['feature']]
            start = len(self.run['events'])
            failure = None
            try:
                why = self.follow(test['path'], test['id'])
            except UnknownAction as exc:
                if self.current is None or 'after' not in self.run['events'][-1]:
                    raise
                failure, why = exc, str(exc)
            matches = bool(not why and self.current.state == test['target'] and
                           sum(not e.get('continuation') and 'preparation' not in e
                               for e in self.run['events'][start:])
                           == 1+len(test['path']))
            blocked = failure or self.current.barrier
            row['replay'] = dict(status='passed' if matches else 'blocked' if blocked else 'failed',
                                 expected=test['target'], actual=self.current.state,
                                 observed=self.current.title, reason=why or '',
                                 proof=[k for e in self.run['events'][start:] for k in
                                        (e['before'], e['after']) if k is not None])
            self.save()
            if failure:
                raise failure
        # A known in-app difference is still a completed observation. Keep that
        # verdict and its partial path; only restore after the normal loop exit.
        # Stops, unsafe captures and ambiguous commands all propagate above.
        if getattr(self.phone, 'scoped', False) and any('replay' in r for r in by_id.values()):
            self._return_to_start()

    def _return_to_start(self):
        # A new driver session does not reset the foreground activity. Relaunch
        # once under the current lease, outside all frozen cases and DFS counts.
        run = self.run
        run['phase'] = '恢复首屏'
        # Only a verified preparation can move the replay root past frame 1.
        prepared = len(run['events']) > 1 and 'preparation' in run['events'][1]
        initial = run['frames'][1 if prepared else 0]
        expected = {k: initial[k] for k in ('name', 'page', 'state')}
        try:
            event = self.open_root('恢复首屏')
        except Exception:
            run['end'] = '恢复首屏受阻，未确认启动回执或页面证据'
            self.save()
            raise
        matched = (not self.current.barrier and self.current.page == initial['page']
                   and self.current.state == initial['state'])
        event.update(expected=expected, matched=matched)
        if not matched:
            event['error'] = run['end'] = '恢复首屏后页面或状态与首次启动不一致'
        self.save()
        require(matched, run['end'])
