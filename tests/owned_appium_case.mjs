// Real Appium router + detached core. Only synthetic dispatch and Android peers.
import {Socket} from 'node:net';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
import {createInterface} from 'node:readline';
import './driver_peer.mjs';
const [root,...fds]=process.argv.slice(2);
const load = file => import(pathToFileURL(join(root,file)));
const {default:appium}=await import('appium/driver.js');
const {UiAutomator2Server}=await load('core.js');
const {lifecycleRoutes}=await load('owned-routes.js');
const input=createInterface({input:process.stdin})[Symbol.asyncIterator]();
const {caps,mode}=JSON.parse((await input.next()).value);
const emit=value=>process.stdout.write(JSON.stringify(value)+'\n');
const adb={},scope={},instance={},peer={},ctrl=new AbortController();
const core=new UiAutomator2Server({debug(){}},
    {adb,host:'127.0.0.1',systemPort:0,disableWindowAnimation:false});
const station=Object.freeze({
  scope,peer,adb,proxy:core.jwproxy,signal:ctrl.signal,deadline:performance.now()+8000,
  creationDigest:createHash('sha256').update(
    '{"capabilities":{"firstMatch":[{"platformName":"Android"}],"alwaysMatch":{}}}').digest('hex'),
  launch(s){if(s!==scope)throw Error();emit('launch');return instance;},
  takeStream(s,p,i,phase){
    if(s!==scope||i!==instance||p!==peer)throw Error();
    emit(phase);
    return new Socket({fd:Number(fds.shift()),readable:true,writable:true});
  },
  exited(i,p,s,id){
    if(s!==scope||i!==instance||p!==peer||id!=='uia2-7')throw Error();
    emit('exited');
    return mode==='lost-exit'?null:instance;
  }
});
const routes=lifecycleRoutes(core,station,caps,...fds.splice(2).map(fd=>new Socket({fd:Number(fd)})));
const server=await appium.server({hostname:'127.0.0.1',port:0,basePath:'',allowCors:false,
    routeConfiguringFunction(app,opts){
      app.use((req,res,next)=>{
        if(!req.headers['x-workbench-observe']&&!req.headers['x-workbench-navigate'])
          emit(req.headers['x-workbench-create']??req.headers['x-workbench-cleanup']);
        const json=res.json;
        res.json=function(data){
          if(data?.value?.sessionId)emit({id:data.value.sessionId});
          return json.call(this,data);
        };
        next();
      });
      routes(app,opts);
    }});
emit(server.address().port);
await input.next();
ctrl.abort();
await server.close();
process.stdin.destroy();
process.exit(0);
