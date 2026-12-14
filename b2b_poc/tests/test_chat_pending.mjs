import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';

const source=fs.readFileSync(new URL('../static/app.js',import.meta.url),'utf8');
const send=source.slice(source.indexOf('async function send(text)'),source.indexOf('\nasync function action('));
for(const failure of [false,true]){
 let resolve,reject;
 const response=new Promise((yes,no)=>{resolve=yes;reject=no;});
 const input={value:'Waar blijft mijn vraag?',style:{}};
 const initial={id:'example',status:'draft',language:'nl',history:[]};
 const context=vm.createContext({state:initial,pendingMessage:null,$:()=>input,t:k=>k,lang:()=> 'nl',scrollBottom(){},render(){},
  async run(fn){await fn();},api:()=>response,adopt(result){context.state=result;}});
 vm.runInContext(send,context);
 const work=context.send();
 assert.equal(context.pendingMessage.text,'Waar blijft mijn vraag?');
 assert.equal(input.value,'');
 assert.equal(initial.history.length,0,'Temporary UI message must not mutate server history');
 if(failure){
  reject(Error('Connection interrupted'));
  await assert.rejects(work);
  assert.equal(context.pendingMessage.failed,true);
  assert.equal(input.value,'Waar blijft mijn vraag?');
 }else{
  resolve({id:'example',status:'draft',history:[{role:'user',text:'Waar blijft mijn vraag?'},{role:'assistant',text:'Hier is het antwoord.'}]});
  await work;
  assert.equal(context.pendingMessage,null);
  assert.equal(context.state.history.filter(m=>m.role==='user').length,1);
 }
}
console.log('Pending chat: immediately visible, no duplicate after reply, draft restored on failure.');
