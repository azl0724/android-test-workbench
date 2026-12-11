import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
import {join} from 'node:path';
let adapter, make;
if (process.argv[2]) {
  await import('./driver_peer.mjs');
  const load = file => import(pathToFileURL(join(process.argv[2],'build/lib/uiautomator2-server',file)));
  adapter = await load('owned-peer.js');
  const {UiAutomator2Server} = await load('core.js');
  make = adb => new UiAutomator2Server({debug(){}}, {adb, host:'127.0.0.1',systemPort:8297,disableWindowAnimation:false});
} else {
  adapter = await import('../scripts/owned_peer_session.mjs');
  make = adb => ({adb, host:'127.0.0.1',jwproxy:{},instrumentationProcess:null,
    startSession(caps){return adapter.startOwned(this,caps);},
    deleteSession(){return adapter.finishOwned(this);}});
}
for (const mode of ['none','healthy','lost','foreign','changed','accepted','wrongPeer','missingExit']) {
  const calls=[];
  const adb={forceStop(){calls.push('unsafe');throw Error('unexpected');}};
  const server=make(adb), instance={}, peer={};
  const owner=Object.freeze({adb,proxy:server.jwproxy,
    async launch(){calls.push('launch');if(mode==='foreign')throw Error('occupied');return instance;},
    async open(i){assert.equal(i,instance);calls.push('post');return mode==='lost'?null:peer;},
    async close(i,p){
      assert.equal(i,instance);assert.equal(p,peer);calls.push('delete');
      return {instance:i,peer:mode==='wrongPeer'?{}:p,status:mode==='accepted'?202:200,value:null};
    },
    async exited(i,p){
      assert.equal(i,instance);assert.equal(p,peer);calls.push('exit');
      return mode==='missingExit'?null:i;
    }
  });
  if(mode!=='none')adapter.attachOwnedPeer(server,owner);
  if(['foreign','lost','none'].includes(mode)){
    await assert.rejects(server.startSession({}),/occupied|peer_unverified|claim_unavailable/);
  }else{
    await server.startSession({});
    if(mode==='changed')server.adb={};
  }
  if(mode==='healthy')await server.deleteSession();
  else await assert.rejects(server.deleteSession(),/unverified/);
  await assert.rejects(server.deleteSession(),/unverified/);
  const n={none:0,foreign:1,lost:2,changed:2,accepted:3,wrongPeer:3,healthy:4,missingExit:4}[mode];
  assert.deepEqual(calls,['launch','post','delete','exit'].slice(0,n));
  if(mode!=='none')assert.throws(()=>adapter.attachOwnedPeer(server,owner),/invalid_owner/);
}
