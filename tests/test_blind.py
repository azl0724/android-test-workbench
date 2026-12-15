"""Only synthetic hierarchies here. Hardware results are separate artifacts."""
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from workbench.blind.common import POLICY, read, sha, put
from workbench.blind.engine import Engine, blank, load_sealed, seal, Stopped
from workbench.blind.report import report, stats
from workbench.blind.screen import interpret
from workbench.blind.service import Manager, Busy

PKG='org.example.test'
TARGET=dict(package=PKG, app_version='1', model='fixture')


def node(label, rid='button', more=''):
    return f'<node package="{PKG}" resource-id="{PKG}:id/{rid}" text="{label}" class="Button" clickable="true" enabled="true" {more}/>'


def view(children):
    return interpret('<hierarchy>'+children+'</hierarchy>', PKG, PKG)


class Phone:
    graph = {'root':{'菜单':'menu','帮助':'barrier','关于':'about','付款':'wrong','发送':'wrong'},
             'menu':{'设置':'preferences','详情':'details'},
             'preferences':{'删除':'wrong'},'details':{},'about':{}}

    def __init__(self):
        self.history=['root']
        self.log=[]

    def observe(self,launching=False):
        name=self.history[-1]
        body='<node package="'+PKG+'" text="'+name+'"/>'+''.join(
             node(s) for s in self.graph.get(name,{}))
        if name=='barrier':
            body='<node package="com.android.permissioncontroller"/>'
        return view(body), body.encode(), b'png-fixture', PKG

    def operate(self,action,source):
        self.log.append(action if isinstance(action,str) else action['label'])
        if action=='launch':
            self.history=['root']
        elif action=='back':
            self.history.pop()
        else:
            self.history.append(self.graph[self.history[-1]][action['label']])


class TestBlind(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        self.run_data=blank()
        self.phone=Phone()

    def start(self,**limits):
        engine=Engine(self.root,self.run_data,self.phone,lambda: None, {**POLICY,**limits})
        engine.discover()
        return engine

    def test_dynamic_and_states(self):
        a=view(node('菜单')+node('11:59'))
        b=view(node('菜单')+node('12:01'))
        c=view(node('菜单',more='selected="true"')+node('12:01'))
        self.assertEqual(a.state,b.state)
        self.assertNotEqual(a.state,c.state)
        self.assertEqual(a.page,c.page)

    def test_default_deny_and_nested_labels(self):
        for label in ['请支付','发消息','转账','继续','删除','publish','send','login','buy','下载','创建','未知','提交','授权','验证码','同意','update']:
            self.assertTrue(view(node(label)).choices[0]['reason'],label)
        self.assertTrue(view(node('菜单','button_delete')).choices[0]['reason'])
        self.assertTrue(view(node('设置',more='checkable="true"')).choices[0]['reason'])
        self.assertTrue(view(node('详情')*2).choices[0]['reason'])
        form=f'<node package="{PKG}" clickable="true" enabled="true"><node package="{PKG}" text="设置"/></node>'
        self.assertFalse(view(form).choices[0]['reason'])
        self.assertTrue(view(form.replace('设置','删除')).choices[0]['reason'])

    def test_permission_block_and_replay(self):
        self.start()
        run=self.run_data
        self.assertNotIn('付款',self.phone.log)
        self.assertNotIn('删除',self.phone.log)
        self.assertIn('关于',self.phone.log)
        self.assertIn('帮助',self.phone.log)
        self.assertEqual(run['end'],'候选耗尽')
        self.assertEqual(run['depth'],2)
        self.assertEqual(stats(run)['passed'],0)
        self.assertEqual([r['status'] for r in run['entries'] if r['entry']['label']=='帮助'],['blocked'])
        seal(self.root,run,TARGET)
        frozen=load_sealed(self.root,run['plan_sha256'])
        second=Phone()
        Engine(self.root,run,second,lambda:None).replay(frozen)
        self.assertNotIn('帮助',second.log)
        run['sessions']=[dict(alias=k,cleanup='confirmed') for k in ('one','two')]
        t=dict(target=TARGET,id='test',status='completed',commit='offline')
        report(self.root,t,run)
        self.assertEqual(t['summary']['passed'],4)
        self.assertTrue(t['summary']['minimum_met'])
        self.assertEqual(t['summary']['discovery'],'4/8 · 50.0%')
        self.assertEqual(sha((self.root/'frozen.json').read_bytes()),run['plan_sha256'])
        with ZipFile(self.root/'features.xlsx') as z:
            table=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
            self.assertEqual(len(table.findall('.//{*}row')),9)
        for c in read(self.root/'cases.json')['cases']:
            self.assertIn(c['feature'],(self.root/'report.html').read_text())
        self.assertIn('data:image/png;base64,',(self.root/'report.html').read_text())

    def test_mismatch_never_refills(self):
        self.start()
        plan=seal(self.root,self.run_data,TARGET)
        second=Phone()
        second.graph={**second.graph,'about':{'more':'unexpected'}}
        Engine(self.root,self.run_data,second,lambda:None).replay(plan)
        self.assertEqual(stats(self.run_data)['failed'],1)
        self.assertEqual(plan,load_sealed(self.root,self.run_data['plan_sha256']))
        self.assertRaises(RuntimeError,load_sealed,self.root,'modified')

    def test_budget(self):
        self.start(max_device_actions=2)
        self.assertEqual(len(self.phone.log),2)
        self.assertIn('上限',self.run_data['end'])
        self.assertTrue(all(r['status']!='new' for r in self.run_data['entries']))

    def test_return_is_not_a_business_feature(self):
        for label in ('返回','Back','Navigate up'):
            item=view(node(label)).choices[0]
            self.assertEqual(item['kind'],'back')
            self.assertTrue(item['reason'])
        self.assertFalse(view(node('','layout_icon_btn_help')).choices[0]['reason'])
        self.assertTrue(view(node('','layout_delete_btn_help')).choices[0]['reason'])

    def test_read_only_category_row_requires_semantics_and_structure(self):
        def choice(text, icon=True):
            pict=f'<node package="{PKG}" class="android.widget.ImageView"/>' if icon else ''
            return view(f'<node package="{PKG}" enabled="true" clickable="true">{pict}'
                        f'<node package="{PKG}" class="android.widget.TextView" text="{text}"/>'
                        f'{pict}</node>').choices[0]
        self.assertFalse(choice('书籍管理')['reason'])
        self.assertTrue(choice('书籍管理',False)['reason'])
        for label in ('迁移','购买记录','清空列表','修复中心','确认删除','普通文字'):
            self.assertTrue(choice(label)['reason'])
        self.assertTrue(view(node('','ic_btn_stop')).choices[0]['reason'])

    def test_depth(self):
        self.start(max_depth=1)
        self.assertNotIn('设置',self.phone.log)
        self.assertIn('关于',self.phone.log)
        self.assertEqual(self.run_data['depth'],1)

    def test_stop(self):
        def stop():
            raise Stopped()
        with self.assertRaises(Stopped):
            Engine(self.root,self.run_data,self.phone,stop).discover()
        self.assertFalse(self.phone.log)

    def test_lock_and_no_flow(self):
        m=Manager(self.root,'phone','0'*40)
        self.addCleanup(m.lease.close)
        with self.assertRaises(RuntimeError):
            m.create({'device':'phone','package':PKG,'flow':'any'})
        m.active='busy'
        self.assertRaises(Busy,m.create,{})

    def test_anr_and_no_attribution(self):
        xml='<node package="android" resource-id="android:id/aerr_wait"/>'
        self.assertIn('ANR',view(xml).barrier)
        self.assertIn('待核实',view(xml).barrier)

    def test_capture_retry_retains_xml_and_never_resends_action(self):
        from workbench.blind.device import Phone as RealPhone
        from unittest.mock import patch
        phone=RealPhone(self.root)
        phone.package=PKG
        xml='<hierarchy>'+node('菜单')+'</hierarchy>'
        with patch.object(phone,'source',return_value=xml), \
             patch.object(phone,'front',return_value=PKG), \
             patch.object(phone,'cmd',side_effect=TimeoutError('screenshot')) as command, \
             patch('workbench.blind.device.time.sleep'):
            engine=Engine(self.root,self.run_data,phone,lambda:None)
            self.assertRaises(TimeoutError,engine.discover)
        self.assertEqual([c.args for c in command.call_args_list],[('GET','/screenshot')]*2)
        self.assertEqual((self.root/self.run_data['partial']['name']).read_text(),xml)
        self.assertEqual(self.run_data['actions'],0)

    def test_recovery(self):
        k='0'*16
        folder=self.root/'exploration'/k
        folder.mkdir(parents=True)
        put(folder/'task.json',dict(target=TARGET,id=k,status='running',commit='offline'))
        put(folder/'run.json',blank())
        m=Manager(self.root,'phone','0'*40)
        self.addCleanup(m.lease.close)
        self.assertEqual(read(folder/'task.json')['status'],'failed')
        self.assertTrue((folder/'report.html').is_file())
