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
  const scope={},sessionId='fixture';
  const owner=Object.freeze({adb,proxy:server.jwproxy,scope,peer,signal:new AbortController().signal,deadline:performance.now()+5000,
    async launch(){calls.push('launch');if(mode==='foreign')throw Error('occupied');return instance;},
    async open(i){assert.equal(i,instance);calls.push('post');return mode==='lost'?null:
      {instance,scope,peer,status:200,sessionId,ok:true};},
    async close(i,p){
      assert.equal(i,instance);assert.equal(p,peer);calls.push('delete');
      return {instance:i,scope,sessionId,peer:mode==='wrongPeer'?{}:p,status:mode==='accepted'?202:200,value:null};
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

for (const mode of ['cancelLaunch','cancelOpen','abort','negative','notOk','wrongScope','wrongInstance',
                    'wrongPeer','missingSession','late','duplicate']) {
  const adb={},server=make(adb),scope={},instance={},peer={},calls=[];
  const controller=new AbortController();
  let resume,arrive;
  const waiting=new Promise(resolve=>{resume=resolve;});
  const entered=new Promise(resolve=>{arrive=resolve;});
  const owner=Object.freeze({adb,proxy:server.jwproxy,scope,peer,signal:controller.signal,
    deadline:performance.now()+(mode==='late'?100:5000),
    async launch(){calls.push('launch');if(mode==='cancelLaunch'){arrive();await waiting;}return instance;},
    async open(){
      calls.push('open');
      if(mode==='cancelOpen'||mode==='abort'){arrive();await waiting;}
      if(mode==='late')await new Promise(resolve=>setTimeout(resolve,120));
      return {scope:mode==='wrongScope'?{}:scope,instance:mode==='wrongInstance'?{}:instance,
        peer:mode==='wrongPeer'?{}:peer,sessionId:mode==='missingSession'?'':'fixture',
        status:mode==='negative'?500:200,ok:mode!=='notOk'};
    },
    async close(){calls.push('close');return {scope,instance,peer,status:200,value:null,sessionId:'fixture'};},
    async exited(){calls.push('exit');return instance;}
  });
  adapter.attachOwnedPeer(server,owner);
  const started=server.startSession({});
  if(mode==='duplicate'){
    await started;
    const other=make(adb);
    assert.throws(()=>adapter.attachOwnedPeer(other,Object.freeze({...owner,scope:{},proxy:other.jwproxy})),/invalid_owner/);
    assert.deepEqual(calls,['launch','open']);
    await server.deleteSession();
    assert.deepEqual(calls,['launch','open','close','exit']);
    continue;
  }
  if(mode.startsWith('cancel')||mode==='abort'){
    await entered;
    if(mode==='abort')controller.abort();
    else await assert.rejects(server.deleteSession(),/unverified/);
    assert.equal(adapter.ownedProgress(server,owner).recovery,true);
    resume();
  }
  await assert.rejects(started,/unverified/);
  await assert.rejects(server.deleteSession(),/unverified/);
  await assert.rejects(server.startSession({}),/unavailable/);
  assert.deepEqual(adapter.ownedProgress(server,owner),{phase:'uncertain',recovery:true,
    began:mode==='cancelLaunch'?'launch':'open'});
  assert.deepEqual(calls,mode==='cancelLaunch'?['launch']:['launch','open']);
}
