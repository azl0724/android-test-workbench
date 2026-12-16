"""Offline checks for the single-file viewer."""

import json
import unittest
from html.parser import HTMLParser

from workbench.experience.preview import render


class Document(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.tags = []
        self.payload = []
        self.in_data = False
        self.feed(markup)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self.in_data = tag == "script" and dict(attrs).get("id") == "data"

    def handle_data(self, value):
        if self.in_data:
            self.payload.append(value)

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_data = False


class PreviewTests(unittest.TestCase):
    def test_untrusted_strings_round_trip_as_data(self):
        hostile = '</ScRiPt><img src=x onerror="alert(1)"><script><!-- & 中文'
        data = dict(version="sample", target=hostile, note=hostile,
                    baseline=dict(commit="sample", pairs=0),
                    current=None, entries=[], trials=[])
        page = Document(render(data))
        self.assertEqual(json.loads("".join(page.payload)), data)
        self.assertEqual(sum(tag == "script" for tag, _ in page.tags), 2)
        self.assertFalse(any(tag == "img" for tag, _ in page.tags))

    def test_standalone(self):
        page = Document(render(dict(version="sample", target="Clone", note="",
                                   baseline=dict(commit="sample", pairs=0),
                                   current=None, entries=[], trials=[])))
        sections = {attrs.get("id") for tag, attrs in page.tags if tag == "section"}
        self.assertTrue({"trials", "current", "history"} <= sections)
        for tag, attrs in page.tags:
            self.assertNotIn("src", attrs)
            if "href" in attrs:
                self.assertTrue(attrs["href"].startswith("#"))


class ImportTests(unittest.TestCase):
    def test_local_import_controls(self):
        page = Document(render({}))
        controls = {attrs["id"]: attrs for _, attrs in page.tags if "id" in attrs}
        self.assertEqual(controls["load"]["type"], "file")
        self.assertIn("disabled", controls["reset"])
        self.assertIn("results", controls)

    def test_validation_when_node_available(self):
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is optional for offline script checks")
        markup = render({})
        validator = markup[markup.index("function check("):markup.index("function compareHistory(")]
        tests = r"""
const assert = require('node:assert/strict');
const history = Array.from({length:32}, (_,i) => ({id:'F'+String(i).padStart(4,'0')}));
const chain = Array.from({length:11}, (_,i) => ({id:'L'+String(i+1).padStart(2,'0')}));
const proof = {name:'frame-0001',xml:'0'.repeat(64),png:'1'.repeat(64)};
const run = {before:proof,after:{...proof,name:'frame-0002'},actual:'ok',passed:true};
const doc = {version:'clone-v1',target:'com.pengyou.cloneapp',
 cases:[...history,...chain,{id:'N0123456789abcdef'}].map(({id}) => ({
   id,label:'test',module:'module',expected:'ok',precondition:'ready',steps:['step'],
   reason:'',status:'verified',runnable:true,first:{...run,session:'a'},replay:{...run,session:'b',
     before:{...proof,name:'frame-0003'},after:{...proof,name:'frame-0004'}}
 })),
 coverage:{known:33,executed:33,verified:33,failed:0,blocked:0,
   baseline_known:32,baseline_executed:32,baseline_verified:32}};
validateImport(doc,history);
for (const alias of [' b ', '\uFEFFb', '\u0085b', 'b\u001c']) {
 const copy = JSON.parse(JSON.stringify(doc));
 copy.cases.forEach(row => row.replay.session=alias);
 assert.throws(()=>validateImport(copy,history));
}
for (const mutate of [
 d=>d.target='other', d=>d.version='other', d=>d.cases.splice(33,1),
 d=>d.cases[0].id='F8888', d=>d.cases[0].id='F0001', d=>d.cases[43].id='Nxyz',
 d=>d.cases[0].first.session='b', d=>d.cases[0].replay=null,
 d=>d.cases[0].first.passed='true', d=>d.cases[0].first.passed=false,
 d=>d.cases[0].first.before.name='frame-0002', d=>d.cases[0].replay.before=d.cases[0].first.before,
 d=>d.cases[0].first.after.xml='2'.repeat(64), d=>d.cases[0].first.before.png='bad', d=>d.cases[0].status='ok',
 d=>d.cases[0].steps=[42], d=>d.cases[0].runnable=1, d=>d.cases[0].extra=true,
 ...Object.keys(doc.coverage).map(key=>d=>d.coverage[key]++)
]) {
 const copy = JSON.parse(JSON.stringify(doc));
 mutate(copy);
 assert.throws(()=>validateImport(copy,history));
}
"""
        subprocess.run([node, "-"], input=validator + tests, text=True, check=True, timeout=10)
