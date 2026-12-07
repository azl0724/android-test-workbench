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
  const core=join(process.env.WB_HOST_DRIVER_CANDIDATE,'build/lib/uiautomator2-server/core.js');
  const {UiAutomator2Server}=await import(pathToFileURL(core));
  const {SubProcess}=createRequire(core)('teen_process');
  Object.assign(server,{jwproxy:{},log:{debug(){}},adb:{createSubProcess(args){
    assert.deepEqual(args.slice(0,4),['shell','am','instrument','-w']);
    assert.match(args.at(-1),/^io\.appium\.uiautomator2\.server\.test\//);
    // Only I/O boundary substituted: the concrete driver constructs and starts
    // its real wrapper. The executable is a local Node fixture, never adb.
    const wrapper=new SubProcess(process.execPath,childArgs);
    observer.expectWrapper(wrapper); return wrapper;
  }}});
  submitted=UiAutomator2Server.prototype.startInstrumentationProcess.call(server);
} else {
  const wrapper={proc:null}; observer.expectWrapper(wrapper);
  server.instrumentationProcess=wrapper; wrapper.proc=spawn(process.execPath,childArgs);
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
  const stale=arm(), fresh={proc:null}; stale.expectWrapper(fresh); server.instrumentationProcess=fresh; fresh.proc=child;
  assert.throws(()=>stale.capture(),/missing_fresh/); assert.equal(stale.record().state,'observation_lost');
} finally { if(child.exitCode===null && child.signalCode===null) child.stdin.end(); }

const s={instrumentationProcess:null}, late=armInstrumentation(s,binding);
const w={proc:null}; late.expectWrapper(w);
const second=spawn(process.execPath,childArgs); s.instrumentationProcess=w; w.proc=second;
const contested={instrumentationProcess:null}, other=armInstrumentation(contested,binding);
other.expectWrapper({proc:null}); contested.instrumentationProcess=w;
assert.throws(()=>other.capture(),/missing_fresh/); assert.equal(other.record().state,'observation_lost');
await once(second,'spawn'); late.capture(); second.stdin.end(); await once(second,'close');
assert.equal(late.record().state,'observation_lost'); assert.equal(late.record().pid,null);
assert.equal(late.record().deviceTerminal,'unknown');
console.log('host child observed; device ownership and terminal unknown');
