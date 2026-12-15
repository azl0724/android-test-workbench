// Resolve only the detached candidate's Appium peer, in host tests only.
import {registerHooks} from 'node:module';
import {pathToFileURL} from 'node:url';
import {join} from 'node:path';
const parentURL=pathToFileURL(join(process.env.WB_HOST_DRIVER_RUNTIME,'package.json')).href;
registerHooks({resolve(name,ctx,next){
  return next(name,name==='appium'||name.startsWith('appium/')?{...ctx,parentURL}:ctx);
}});
