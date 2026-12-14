import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
const source=fs.readFileSync(new URL('../static/app.js',import.meta.url),'utf8');
const controls=[{disabled:true,dataset:{}},{disabled:false,dataset:{}}];
const context=vm.createContext({$$:()=>controls});
vm.runInContext(source.slice(source.indexOf('function lockBusyControls()'),source.indexOf('async function run(')),context);
context.lockBusyControls();context.lockBusyControls();
assert.ok(controls.every(el=>el.disabled));
// A render during a request introduces fresh controls with their own validity.
controls.push({disabled:true,dataset:{}},{disabled:false,dataset:{}});
context.lockBusyControls();context.unlockBusyControls();
assert.deepEqual(controls.map(el=>el.disabled),[true,false,true,false]);
console.log('Loading preserves disabled confirmation buttons and locks option fields.');
