// Offline transport rig. Neither driver nor UiAutomator2Server start/delete
// methods are replaced. No listener, Android process, ADB or socket is used.
import assert from 'node:assert/strict';
import {EventEmitter} from 'node:events';
import {createInterface} from 'node:readline/promises';
import {pathToFileURL} from 'node:url';
import path from 'node:path';
import './driver_peer.mjs';
const [root,jsonCaps,owner,endpoint,only]=process.argv.slice(2), caps=JSON.parse(jsonCaps);
assert.equal(caps['appium:udid'],'SYNTHETIC');
assert.equal(caps['appium:app'],undefined);
const load=p=>import(pathToFileURL(path.join(root,p)));
const {default:axios}=await load('node_modules/axios/index.js');
const {AndroidUiautomator2Driver}=await load('build/lib/driver.js');
const {sessionClaimHandler}=await load('build/lib/session-claim-handler.js');
sessionClaimHandler.getIpc=async()=>null;
const packages=['io.appium.uiautomator2.server','io.appium.uiautomator2.server.test'];
for(const scenario of ['normal','reverse','early','delete-failed','partial-start','missing-end','foreign-helper']){
  if(scenario!==only)continue;
  const d=new AndroidUiautomator2Driver(), events=[],unexpected=[];
  const gen='process-'+scenario;
  const owners=new Map(packages.map(p=>[p,null]));
  if(scenario==='foreign-helper') owners.set(packages[0],'foreign');
  let created=false,peerDeleted=false,outerId,firstError=null,cleanupKey;
  const fail=k=>{unexpected.push(k);throw Error('unexpected I/O: '+k);};
  for(const p of packages) if(owners.get(p)===null)events.push(['baseline_idle',p,owner]);
  axios.defaults.adapter=async cfg=>{
    assert.equal(cfg.method,'get');assert.match(cfg.url,/\/sessions$/);
    return {data:{value:[]},status:200,headers:{},config:cfg};
  };
  const device=new Proxy({
    curDeviceId:'SYNTHETIC',then:undefined,logcat:null,stopLogcat:async()=>{},
    getApiLevel:async()=>29,
    processExists:async p=>{assert.equal(p,packages[0]);return !peerDeleted && scenario!=='delete-failed';},
    forceStop:async p=>{
      assert.ok(packages.includes(p));
      if(!created && owners.get(p)===null){
        if(scenario==='reverse' && p===packages[0])await new Promise(r=>setImmediate(r));
        events.push(['preflight_stop_idle',p,owner]);
      }
      else if(created && owners.get(p)===gen){
        if(scenario==='reverse' && p===packages[0])await new Promise(r=>setImmediate(r));
        events.push(['stop_owned',p,gen]);owners.set(p,null);
      }
      else { events.push(['foreign_stop_attempt',p]);throw Error('not owned'); }
    },
    createSubProcess:argv=>{
      assert.equal(argv.at(-1),packages[1]+'/androidx.test.runner.AndroidJUnitRunner');
      const proc=new EventEmitter();
      proc.start=async()=>{
        if([...owners.values()].some(v=>v!==null))throw Error('fixture_foreign_helper');
        created=true;for(const p of packages)owners.set(p,gen);
        events.push(['start',gen,packages[1]]);proc.isRunning=true;
      };
      proc.stop=async()=>{proc.isRunning=false;events.push(['exit',gen]);proc.emit('exit',0,null);};
      return proc;
    }
  },{get:(o,k)=>k in o?o[k]:fail(String(k))});
  d.getDeviceInfoFromCaps=async()=>({udid:'SYNTHETIC'});d.createADB=async()=>device;
  d.getLaunchInfo=async()=>({appPackage:caps['appium:appPackage']});
  d.getDeviceDetails=async()=>({}); d.notifyBiDiContextChange=async()=>{};
  d.allocateSystemPort=async()=>{d.systemPort=d.opts.systemPort;};
  for(const k of ['allocateMjpegServerPort','releaseSystemPort','releaseMjpegServerPort','stopChromedriverProxies'])
    d[k]=async()=>{};
  const init=d.initUiAutomator2Server.bind(d);
  d.initUiAutomator2Server=async()=>{
    const server=await init();
    server.jwproxy.command=async(url,method)=>{
      if(method==='GET'&&url==='/status')return {};
      if(method==='POST'&&url==='/session'){
        if(scenario==='partial-start')throw Error('fixture_partial_start');
        events.push(['peer_post',gen]);return {};
      }
      if(method==='DELETE'&&url==='/'){
        if(scenario==='delete-failed')throw Error('fixture_peer_delete_failed');
        peerDeleted=true;events.push(['peer_delete',gen,cleanupKey]);return null;
      }
      return fail('http '+method+' '+url);
    };
    return server;
  };
  try {
    [outerId]=await d.createSession({alwaysMatch:{...caps}});
    if(scenario==='early') cleanupKey='0'.repeat(32);
    else {
      const input=createInterface({input:process.stdin,terminal:false});
      const next=input[Symbol.asyncIterator]().next();
      console.log('HOST_CREATED '+JSON.stringify(outerId));
      const cmd=JSON.parse((await next).value);
      assert.equal(cmd.route,'/session/'+outerId); cleanupKey=cmd.nonce;
      input.close();
    }
    events.push(['cleanup_dispatch','/session/'+outerId,cleanupKey]);
    await d.deleteSession();
  }
  catch(e){ firstError=e.message; }
  if(scenario==='partial-start')assert.equal(firstError,'fixture_partial_start');
  else if(scenario==='foreign-helper')assert.equal(firstError,'fixture_foreign_helper');
  else {assert.ok(outerId);assert.equal(firstError,null);}
  if(scenario==='delete-failed')assert.equal(peerDeleted,false); // swallowed by real core DELETE
  if(scenario!=='missing-end' && created)
    for(const p of packages)if(owners.get(p)===null)events.push(['terminal_idle',p,gen]);
  assert.deepEqual(unexpected,[]);
  console.log('HOST_RECEIPT '+JSON.stringify({scenario,firstError,outerId,binding:[owner,endpoint,
    outerId?'/session/'+outerId:null],generation:gen,events}));
}
