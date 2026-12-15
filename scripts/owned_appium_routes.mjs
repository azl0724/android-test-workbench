// Detached review build: lifecycle, scoped snapshot and bounded navigation. Not a listener or
// an admission mechanism. The host must own both the client and the core.
import {isDeepStrictEqual} from 'node:util';
import {Socket} from 'node:net';
import {createHash} from 'node:crypto';
import appium from 'appium/driver.js';
import {validatePolicyCaps} from '../workbench-policy.js';
import {UiAutomator2Server} from './core.js';
import {attachWirePeer} from './owned-wire.js';
import {ownedProgress,ownedSessionId} from './owned-peer.js';

const invalid = () => new Error('route_a_dispatch_unverified');

const claimed=new WeakSet();
async function confirm(pipe,req,nonce,station) {
  const remaining=station.deadline-performance.now();
  if (!(remaining>0 && remaining<=86400000)) throw invalid();
  const timer=setTimeout(()=>pipe.destroy(),Math.ceil(remaining));
  const socket=req.socket;
  const expected=JSON.stringify([req.method,req.originalUrl,nonce,socket.remotePort,socket.localPort]);
  try {
    let raw=Buffer.alloc(0);
    for await (const block of pipe) {
      if (raw.length+block.length>1024) throw invalid();
      raw=Buffer.concat([raw,block]);
    }
    if (!pipe.readableEnded || !raw.equals(Buffer.from(expected)) || socket.destroyed ||
        socket.remoteAddress!=='127.0.0.1' || socket.localAddress!=='127.0.0.1')
      throw invalid();
  } finally {
    clearTimeout(timer);
    pipe.destroy();
  }
}

function observe(pipe,claim,station) {
  return new Promise((resolve,reject)=>{
    const left=station.deadline-performance.now();
    if (!(left>0 && left<=86400000) || pipe.destroyed) return reject(invalid());
    let raw=Buffer.alloc(0);
    const timer=setTimeout(fail,Math.ceil(left));
    function clear(){
      clearTimeout(timer);
      pipe.off('data',receive).off('error',fail).off('close',fail);
    }
    function fail(){clear();pipe.destroy();reject(invalid());}
    function receive(chunk) {
      if(raw.length+chunk.length>65536)return fail();
      raw=Buffer.concat([raw,chunk]);
      const end=raw.indexOf(10);
      if(end<0)return;
      try {
        const reply=JSON.parse(new TextDecoder('utf8',{fatal:true}).decode(raw));
        if(end!==raw.length-1 || !Array.isArray(reply) || reply.length!==2 ||
           reply[0]!==claim[0])return fail();
        clear();
        resolve(reply[1]);
      } catch {fail();}
    }
    pipe.once('error',fail).once('close',fail).on('data',receive);
    pipe.write(JSON.stringify(claim)+'\n');
  });
}

// All six sockets are inherited privately from one lease owner. No ADB
// executable, stop operation, service address or launch command from HTTP.
export function ownedRouter(expected, signal, deadline, pipes, witness) {
  if (pipes.length!==6 || new Set(pipes).size!==6 || !(signal instanceof AbortSignal) ||
      signal.aborted || !(deadline>performance.now() && deadline<=performance.now()+86400000))
    throw invalid();
  const [open,close,createAuth,deleteAuth,reads,control]=pipes;
  for (const pipe of [open,close,control]) {
    if (!(pipe instanceof Socket) || claimed.has(pipe) || pipe.remoteAddress!==undefined ||
        !pipe.readable || !pipe.writable || pipe.connecting || pipe.bytesRead || pipe.bytesWritten)
      throw invalid();
    claimed.add(pipe);
  }
  const scope={},peer={},adb=Object.freeze({});
  const core=new UiAutomator2Server({debug(){}},
      {adb,host:'127.0.0.1',systemPort:0,disableWindowAnimation:false});
  const creationDigest=createHash('sha256').update(
    '{"capabilities":{"firstMatch":[{"platformName":"Android"}],"alwaysMatch":{}}}').digest('hex');
  let instance;
  const station=Object.freeze({
    scope,peer,adb,proxy:core.jwproxy,signal,deadline,creationDigest,
    async launch(s) {
      if (s!==scope || instance ||
          await observe(control,['launch',creationDigest],station)!==true) throw invalid();
      instance=Object.freeze({});
      return instance;
    },
    takeStream(s,p,i,phase) {
      if (s!==scope || p!==peer || !instance || i!==instance) throw invalid();
      if (phase==='opening') return open;
      if (phase==='closing') return close;
      throw invalid();
    },
    async exited(i,p,s,id) {
      if (s!==scope || p!==peer || !instance || i!==instance ||
          await observe(control,['exit',id],station)!==true) throw invalid();
      return instance;
    }
  });
  return lifecycleRoutes(core,station,expected,createAuth,deleteAuth,reads,witness);
}

export function lifecycleRoutes(core, station, expected, createPipe, deletePipe, reads, witness) {
  if (!(core instanceof UiAutomator2Server) || !Object.isFrozen(station)) throw invalid();
  for (const pipe of [createPipe,deletePipe,reads]) {
    if (!(pipe instanceof Socket) || claimed.has(pipe) || pipe.remoteAddress!==undefined ||
        !pipe.readable || pipe.connecting || pipe.bytesRead || pipe.bytesWritten) throw invalid();
    claimed.add(pipe);
  }
  const envelope = {alwaysMatch:structuredClone(expected),firstMatch:[{}]};
  const caps = validatePolicyCaps(envelope);
  if ('appium:app' in caps || caps['appium:disableSuppressAccessibilityService'] !== true)
    throw invalid();
  const owner = attachWirePeer(core,station);
  let phase='idle', session=null, pending=null;
  let dispatch;
  function publish(id) {
    if (witness) witness([...dispatch,id,ownedSessionId(core,owner)]);
    dispatch=undefined;
  }
  const current = state => {
    if (station.signal.aborted || performance.now() >= station.deadline ||
        ownedProgress(core,owner).phase !== state) throw invalid();
  };
  const target=caps['appium:appPackage'];
  const attrs='resource-id content-desc text class package clickable enabled displayed scrollable selected checked checkable';
  const settings={shouldUseCompactResponses:false,
    elementResponseAttributes:attrs.split(' ').map(k=>'attribute/'+k).join(',')};
  const find={using:'-android uiautomator',value:'new UiSelector().packageName('+JSON.stringify(target)+')'};
  async function read(op) {
    if(phase!=='reading'||pending?.claim[2]!==op)throw invalid();
    current('live');
    const {claim}=pending;
    pending=null;
    const result=await observe(reads,claim,station);
    current('live');
    if(phase!=='reading')throw invalid();
    phase='live';
    return result;
  }

  // Do not inherit the Android driver's discovery, install or package-stop
  // methods. BaseDriver owns only the outer W3C id. Never proxy arbitrary URLs.
  class LifecycleDriver extends appium.BaseDriver {
    async executeCommand(cmd,...args) {
      if (!(cmd==='createSession' && phase==='creating' ||
            cmd==='deleteSession' && phase==='deleting' ||
            phase==='reading' && cmd===pending?.command)) throw invalid();
      try {
        return await super.executeCommand(cmd,...args);
      } catch (err) {
        phase=phase==='reading'?'cleanup-only':'uncertain';
        throw err;
      }
    }
    async getCurrentPackage(){return await read('focus');}
    async updateSettings(){return await read('settings');}
    async findElements(){return await read('inventory');}
    async click(id){return await read('tap:'+id);}
    async back(){return await read('back');}
    async createSession(...args) {
      if (phase!=='creating' || !isDeepStrictEqual(validatePolicyCaps(...args),caps))
        throw invalid();
      phase='opening';
      const [id]=await super.createSession(...args);
      current('idle');
      // The peer receives no SDK options, endpoints, serial or package data.
      // attachWirePeer checks this exact payload against the station digest.
      await core.startSession({platformName:caps.platformName});
      current('live');
      session=id;
      publish(id);
      phase='live';
      return [id,{platformName:caps.platformName,automationName:caps['appium:automationName']}];
    }
    async deleteSession(id) {
      // BaseDriver timeouts have no dispatch pipe and must not stop a peer.
      if (phase!=='deleting' || !session || id!==session || this.sessionId!==id)
        throw invalid();
      phase='closing';
      current('live');
      await core.deleteSession();
      current('closed');
      await super.deleteSession(id);
      publish(id);
      phase='closed';
    }
  }
  const driver=new LifecycleDriver();
  const routes=appium.routeConfiguringFunction(driver);
  return (app,options)=>{
    app.use(async (req,res,next)=>{
      const creating=phase==='idle' && req.method==='POST' && req.originalUrl==='/session';
      const deleting=(phase==='live'||phase==='cleanup-only') && req.method==='DELETE' &&
        req.originalUrl==='/session/'+session;
      const deny=()=>res.status(403).end();
      const moving=Object.hasOwn(req.headers,'x-workbench-navigate');
      const channel=moving?'x-workbench-navigate':'x-workbench-observe';
      if(phase==='live' && req.headers[channel]){
        const nonce=req.headers[channel];
        const path='/session/'+session;
        const socket=req.socket;
        if(!/^[a-f0-9]{32}$/.test(nonce) || socket.localAddress!=='127.0.0.1' ||
            socket.remoteAddress!=='127.0.0.1' || req.originalMethod && req.originalMethod!==req.method ||
            Object.keys(req.headers).some(k=>k.startsWith('x-workbench-') && k!==channel))
          return deny();
        const click=req.originalUrl.slice(path.length).match(/^\/element\/([A-Za-z0-9_-]{1,128})\/click$/);
        const routes=moving?[
          ['POST','/back','back','back',{}],
          ...(click?[['POST',click[0],'click','tap:'+click[1],{}]]:[]),
        ]:[
          ['GET','/appium/device/current_package','getCurrentPackage','focus',null],
          ['POST','/appium/settings','updateSettings','settings',{settings}],
          ['POST','/elements','findElements','inventory',find],
        ];
        const entry=routes.find(([method,suffix,,,body])=>req.method===method &&
          req.originalUrl===path+suffix && (body?isDeepStrictEqual(body,req.body):req.headers['content-length']==='0'));
        if(!entry)return deny();
        pending={command:entry[2],claim:[nonce,path,entry[3],socket.remotePort,socket.localPort]};
        phase='reading';
        return next();
      }
      if (!(creating || deleting) || (req.originalMethod && req.originalMethod!==req.method) ||
          creating && !isDeepStrictEqual(req.body,{capabilities:envelope}) ||
          deleting && req.headers['content-length']!=='0') return deny();
      const name=creating?'x-workbench-create':'x-workbench-cleanup';
      const nonce=req.headers[name];
      if (!/^[a-f0-9]{32}$/.test(nonce??'') ||
          Object.keys(req.headers).some(k=>k.startsWith('x-workbench-') && k!==name))
        return deny();
      phase='checking';
      try {
        await confirm(creating?createPipe:deletePipe,req,nonce,station);
        current(creating?'idle':'live');
        dispatch=[req.method,nonce,req.socket.localPort];
        phase=creating?'creating':'deleting';
      } catch {
        phase='uncertain';
        return deny();
      }
      next();
    });
    routes(app,{...options,extraMethodMap:{
      '/session/:sessionId/appium/device/current_package':{GET:{command:'getCurrentPackage'}}
    }});
  };
}
