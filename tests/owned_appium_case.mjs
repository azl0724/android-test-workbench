// Real Appium router + detached core. Only synthetic dispatch and Android peers.
import {Socket} from 'node:net';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {createInterface} from 'node:readline';
import './driver_peer.mjs';
const [root,...fds]=process.argv.slice(2);
const load = file => import(pathToFileURL(join(root,file)));
const {default:appium}=await import('appium/driver.js');
const {ownedRouter}=await load('owned-routes.js');
const input=createInterface({input:process.stdin})[Symbol.asyncIterator]();
const {caps}=JSON.parse((await input.next()).value);
const emit=value=>process.stdout.write(JSON.stringify(value)+'\n');
const ctrl=new AbortController();
const routes=ownedRouter(caps,ctrl.signal,performance.now()+8000,
    fds.map(fd=>new Socket({fd:Number(fd)})));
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
