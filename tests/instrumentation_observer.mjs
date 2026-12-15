import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {join} from 'node:path';
import {armInstrumentation} from '../scripts/instrumentation-child-observer.mjs';

const [device, lease] = JSON.parse(await new Promise(resolve => {
  let s=''; process.stdin.setEncoding('utf8').on('data',x=>s+=x).on('end',()=>resolve(s));
}));
const binding={device,lease,session:'fixture-session'};
const server={instrumentationProcess:null};
const childArgs=['-e','process.stdin.resume(); process.stdin.on("end",()=>process.exit(7))'];
const arm=()=>armInstrumentation(server,binding);
server.instrumentationProcess={}; assert.throws(arm,/slot_not_empty/);
server.instrumentationProcess=null;
const observer=arm();
assert.throws(arm,/slot_not_empty/);
let submitted;
if (process.env.WB_HOST_DRIVER_CANDIDATE) {
  if (process.env.WB_HOST_DRIVER_RUNTIME) await import('./driver_peer.mjs');
  const core=join(process.env.WB_HOST_DRIVER_CANDIDATE,'build/lib/uiautomator2-server/core.js');
  const {UiAutomator2Server}=await import(pathToFileURL(core));
  const {SubProcess}=createRequire(core)('teen_process');
  Object.assign(server,{jwproxy:{},log:{debug(){}},adb:{createSubProcess(args){
    assert.deepEqual(args.slice(0,4),['shell','am','instrument','-w']);
    assert.match(args.at(-1),/^io\.appium\.uiautomator2\.server\.test\//);
    // Only I/O boundary substituted: the concrete driver constructs and starts
    // its real wrapper. The executable is a local Node fixture, never adb.
    const wrapper=new SubProcess(process.execPath,childArgs);
    observer.expectWrapper(wrapper);
    const start=wrapper.start.bind(wrapper);
    wrapper.start=(...args)=>observer.observeStart(()=>start(...args));
    return wrapper;
  }}});
  submitted=UiAutomator2Server.prototype.startInstrumentationProcess.call(server);
} else {
  const wrapper={proc:null}; observer.expectWrapper(wrapper);
  server.instrumentationProcess=wrapper;
  observer.observeStart(()=>{wrapper.proc=spawn(process.execPath,childArgs);});
}
const child=server.instrumentationProcess.proc;
try {
  const spawned=once(child,'spawn'), closed=once(child,'close');
  observer.capture(); assert.throws(()=>observer.capture(),/consumed/);
  await spawned; await submitted;
  assert.equal(observer.record().state,'spawned'); assert.equal(observer.record().pid,child.pid);
  child.stdin.end(); await closed;
  assert.equal(observer.record().state,'host_closed');
  assert.equal(observer.record().exitCode,7);
  assert.equal(observer.record().deviceTerminal,'unknown');
  server.instrumentationProcess=null;
  const stale=arm(), fresh={proc:null}; stale.expectWrapper(fresh); server.instrumentationProcess=fresh;
  stale.observeStart(()=>{fresh.proc=child;}); // assignment without a creation event
  assert.throws(()=>stale.capture()); assert.equal(stale.record().state,'observation_lost');
} finally { if(child.exitCode===null && child.signalCode===null) child.stdin.end(); }

const s={instrumentationProcess:null}, late=armInstrumentation(s,binding);
const w={proc:null}; late.expectWrapper(w);
s.instrumentationProcess=w; late.observeStart(()=>{w.proc=spawn(process.execPath,childArgs);}); const second=w.proc;
const contested={instrumentationProcess:null}, other=armInstrumentation(contested,binding);
other.expectWrapper({proc:null}); contested.instrumentationProcess=w;
assert.throws(()=>other.capture()); assert.equal(other.record().state,'observation_lost');
await once(second,'spawn'); late.capture(); second.stdin.end(); await once(second,'close');
assert.equal(late.record().state,'observation_lost'); assert.equal(late.record().pid,null);
assert.equal(late.record().deviceTerminal,'unknown');
// Old (not previously observed) child with a pending spawn notification;
// or replace the submitted child with another before capture. Neither can
// inherit the launch/close record or release the server slot.
for(const replace of [false,true]) {
  const srv={instrumentationProcess:null}, obs=armInstrumentation(srv,binding), wrap={proc:null};
  const old=spawn(process.execPath,childArgs), children=[old];
  obs.expectWrapper(wrap);srv.instrumentationProcess=wrap;
  obs.observeStart(()=>{wrap.proc=replace?spawn(process.execPath,childArgs):old;});
  if(replace){children.push(wrap.proc);wrap.proc=old;}
  const exits=children.map(c=>once(c,'close'));
  for(const c of children)c.stdin.end();
  assert.throws(()=>obs.capture());await Promise.all(exits);
  assert.equal(obs.record().state,'observation_lost');
  srv.instrumentationProcess=null;assert.throws(()=>armInstrumentation(srv,binding),/not_empty/);
}
console.log('host child observed; device ownership and terminal unknown');
