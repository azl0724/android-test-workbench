import assert from 'node:assert/strict';
import {Socket} from 'node:net';
import {createHash} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {join} from 'node:path';

const [root,mode,...fds]=process.argv.slice(2);
const load = file => import(pathToFileURL(join(root,file)));
const {attachWirePeer}=await load('owned-wire.js');
const {ownedProgress,startOwned,finishOwned}=await load('owned-peer.js');
const adb={};
let server;
if (mode.startsWith('core-')) {
  await import('./driver_peer.mjs');
  const {UiAutomator2Server}=await load('core.js');
  server=new UiAutomator2Server({debug(){}},
    {adb,host:'127.0.0.1',systemPort:0,disableWindowAnimation:false});
} else {
  server={adb,host:'127.0.0.1',jwproxy:{},instrumentationProcess:null,
    startSession(caps){return startOwned(this,caps);},
    deleteSession(){return finishOwned(this);}};
}
const pump=mode==='core-pump';
const scenario=pump?'healthy':mode.replace(/^core-/,'');
const lines=pump?(await import('node:readline')).createInterface({input:process.stdin})[Symbol.asyncIterator]():null;
const scope={},peer={},instance={},ctrl=new AbortController();
const events=[];
const station=Object.freeze({
  creationDigest:createHash('sha256').update(
    '{"capabilities":{"firstMatch":[{"platformName":"Android"}],"alwaysMatch":{}}}').digest('hex'),
  adb,scope,peer,proxy:server.jwproxy,signal:ctrl.signal,
  deadline:performance.now()+(scenario==='stall'?300:4000),
  launch(s){assert.equal(s,scope); events.push('launch'); return instance;},
  takeStream(s,p,i,phase){
    assert.equal(s,scope);assert.equal(i,instance);assert.equal(p,peer);
    events.push(phase);
    const socket=new Socket({fd:Number(fds.shift()),readable:true,writable:true});
    if (scenario==='cancel') ctrl.abort();
    return socket;
  },
  exited(i,p,s,id){
    assert.equal(s,scope);assert.equal(i,instance);assert.equal(p,peer);
    assert.equal(id,'uia2-7');
    events.push('exit');
    return scenario==='no-exit'?null:instance;
  },
});
const owner=attachWirePeer(server,station);
if(pump) assert.equal((await lines.next()).value,'POST');
const opened=server.startSession({platformName:scenario==='changed'?'other':'Android'});
if (['cancel','wrong-id','duplicate','short-post','stall','changed'].includes(scenario)) {
  await assert.rejects(opened,/wire_unverified/);
  assert.deepEqual(events,scenario==='changed'?[]:['launch','opening']);
} else {
  await opened;
  if(pump){
    console.log('opened');
    assert.equal((await lines.next()).value,'DELETE');
  }
  if(scenario==='healthy') await server.deleteSession();
  else await assert.rejects(server.deleteSession(),/unverified/);
  const expected=['launch','opening','closing'];
  if (['healthy','no-exit'].includes(scenario)) expected.push('exit');
  assert.deepEqual(events,expected);
}
assert.equal(ownedProgress(server,owner).phase,scenario==='healthy'?'closed':'uncertain');
await assert.rejects(server.deleteSession(),/unverified/);
assert.throws(()=>attachWirePeer(server,station),/unverified/);
if(pump){console.log('deleted');process.stdin.destroy();}
