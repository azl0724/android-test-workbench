// Execute the generated core itself. No device, listener or network transport.
import assert from 'node:assert/strict';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
const {UiAutomator2Server}=await import(pathToFileURL(path.resolve(
  process.argv[2],'build/lib/uiautomator2-server/core.js')));
const {startSession,cleanupAutomationLeftovers,deleteSession}=UiAutomator2Server.prototype;
for(const [values,error,count] of [
  [[true],'helper_not_idle',1],[[false,true],'helper_not_idle',2],
  [[false,null],'helper_not_idle',2],[[false,false],'guest_start_claim_unavailable',2],
  [[false,Error('read_failed')],'read_failed',2]]){
  const reads=[];
  const server={cleanupAutomationLeftovers,adb:{async processExists(p){
    reads.push(p);const v=values[reads.length-1];if(v instanceof Error)throw v;return v;
  }}};
  await assert.rejects(startSession.call(server,{}),new RegExp(error));
  assert.deepEqual(reads,['io.appium.uiautomator2.server','io.appium.uiautomator2.server.test'].slice(0,count));
}
const noIO=new Proxy({}, {get(){throw Error('unexpected_io');}});
await assert.rejects(cleanupAutomationLeftovers.call(noIO,true),/retry_not_owned/);
await assert.rejects(deleteSession.call(noIO),/terminal_owner_unverified/);
console.log('5 start cases; strict retry and partial/unknown DELETE: no mutation');
