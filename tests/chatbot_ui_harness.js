// Runs the unchanged production script with a small isolated DOM test double.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const rootPath = path.resolve(__dirname, '..');
const template = input.template;
const [first, second] = input.path;
let focused = null;
class Element {
  constructor(tag='div') { this.tagName=tag; this.attrs={}; this.children=[]; this.listeners={}; this.dataset={}; this.style={}; this.className=''; this.disabled=false; }
  get classList() {
    return {contains: c=>this.className.split(/\s+/).includes(c), toggle: (c, force)=>{
      const set=new Set(this.className.split(/\s+/).filter(Boolean));
      if(force) set.add(c); else set.delete(c); this.className=[...set].join(' ');
    }};
  }
  setAttribute(k,v){this.attrs[k]=String(v);}
  getAttribute(k){return this.attrs[k] ?? null;}
  hasAttribute(k){return Object.hasOwn(this.attrs,k);}
  removeAttribute(k){delete this.attrs[k];}
  appendChild(e){e.parent=this;this.children.push(e);return e;}
  replaceChildren(){this.children=[];}
  remove(){this.parent.children=this.parent.children.filter(e=>e!==this);}
  focus(){focused=this;}
  addEventListener(k,f){(this.listeners[k]??=[]).push(f);}
  querySelectorAll(selector){return this.children.flatMap(e=>[...(selector==='button'&&e.tagName==='button'?[e]:[]), ...e.querySelectorAll(selector)]);}
  querySelector(selector){if(selector==='button') return this.querySelectorAll(selector)[0]||null; return this.children.find(e=>e.classList.contains(selector.slice(1)))||null;}
  contains(e){return this.children.includes(e);}
  closest(selector){return selector==='[data-ph-choice]'&&this.dataset.phChoice?this:null;}
  emit(event, details={}){if(this.disabled)return;for(const fn of this.listeners[event]||[])fn({target:this,...details});}
}
const elements={};
// Read initial IDs, attributes and choices from the actual template.
for(const match of template.matchAll(/<([a-z0-9]+)\b([^>]*\bid="([^"]+)"[^>]*)>/g)){
  const e=new Element(match[1]);
  for(const a of match[2].matchAll(/([\w-]+)="([^"]*)"/g))e.setAttribute(a[1],a[2]);
  e.className=e.getAttribute('class')||'';
  if(/\binert\b/.test(match[2]))e.setAttribute('inert','');
  e.disabled=/\bdisabled\b/.test(match[2]); elements[match[3]]=e;
}
const get=id=>elements['ph-chatbot-'+id];
const root=elements['ph-chatbot']; root.setAttribute('data-ph-chat-url','/chatbot/message');
for(const match of template.matchAll(/<button\b[^>]*data-ph-choice="([^"]+)"[^>]*>([^<]+)<\/button>/g)){
  const b=new Element('button');b.dataset.phChoice=match[1];b.textContent=match[2];get('quick').appendChild(b);
}
const document=new Element();
document.querySelector=selector=>selector==='[data-ph-chatbot]'?root:null;
document.getElementById=id=>elements[id]||null;
document.createTextNode=textContent=>({tagName:'#text',textContent});
document.createElement=tag=>new Element(tag);
const calls=[];
const window={innerWidth:1200,innerHeight:900,setTimeout:(fn,ms)=>{if(ms===200)fn();return 1;},clearTimeout:()=>{}};
const fetch=async(url, options)=>{
  const choice=JSON.parse(options.body).option;
  calls.push({url,method:options.method,credentials:options.credentials,headers:options.headers,choice});
  assert.ok(input.responses[choice], 'Unexpected option '+choice);
  return {ok:true,status:200,redirected:false,json:async()=>input.responses[choice]};
};
vm.runInNewContext(fs.readFileSync(path.join(rootPath,'static/js/chabot.js'),'utf8'),
  {document,window,fetch,AbortController,localStorage:{getItem:()=>null,setItem:()=>{}},console});
const choices=()=>get('quick').children.map(e=>({value:e.dataset.phChoice,label:e.textContent}));
const menu=input.responses.menu.options;
assert.deepEqual(menu.map(item=>item.value), first==='owner_finish'
  ? ['owner_post','owner_manage','owner_choose','owner_finish']
  : ['find_jobs','apply_steps','after_apply','upcoming']);
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function choose(value){
  const chip=get('quick').children.find(e=>e.dataset.phChoice===value);assert.ok(chip);
  get('quick').emit('click',{target:chip});await tick();
  assert.deepEqual(choices(),input.responses[value].options);
  assert.equal(get('topic').textContent,input.responses[value].title);
  const bubble=get('messages').children.at(-1).children[0];
  assert.equal(bubble.innerHTML,undefined);
  const rendered=bubble.children.map(child=>{
    assert.ok(['strong','br','#text'].includes(child.tagName));
    if(child.tagName==='br') return '\n';
    return child.tagName==='strong'?'**'+child.textContent+'**':child.textContent;
  }).join('');
  assert.equal(rendered,input.responses[value].reply);

}
(async()=>{
  if(input.scenario==='open'){
    assert.equal(get('panel').getAttribute('aria-hidden'),'true');
    get('toggle').emit('click');
    assert.equal(get('panel').classList.contains('ph-chatbot-panel--closed'),false);
    assert.equal(get('panel').getAttribute('aria-hidden'),'false');
    assert.equal(get('toggle').getAttribute('aria-expanded'),'true');
    assert.equal(get('panel').hasAttribute('inert'),false);
    assert.equal(focused,get('quick').children[0]);assert.equal(calls.length,0);
  } else if(input.scenario==='options'){
    assert.deepEqual(choices(),menu);assert.equal(get('back').disabled,true);assert.equal(get('home').disabled,true);
    assert.equal(calls.length,0);
  } else if(input.scenario==='close'){
    for(const via of ['button','escape']){
      get('toggle').emit('click');
      if(via==='button')get('close').emit('click');else document.emit('keydown',{key:'Escape'});
      assert.equal(get('panel').getAttribute('aria-hidden'),'true');assert.equal(get('panel').hasAttribute('inert'),true);
      assert.equal(get('toggle').getAttribute('aria-expanded'),'false');
      assert.equal(get('panel').classList.contains('ph-chatbot-panel--closed'),true);assert.equal(focused,get('toggle'));
    }
  } else {
    get('toggle').emit('click');await choose(first);await choose(second);
    if(input.scenario==='navigation'){
      assert.deepEqual(calls.map(c=>c.choice),[first,second]);
    } else {
      get('back').emit('click');await tick();assert.deepEqual(choices(),input.responses[first].options);
      get('home').emit('click');await tick();assert.deepEqual(choices(),menu);
      assert.equal(get('topic').textContent,'Main menu');assert.equal(get('back').disabled,true);assert.equal(get('home').disabled,true);
      assert.deepEqual(calls.map(c=>c.choice),[first,second,first,'menu']);
      // Main menu restores navigation, but does not erase the conversation log.
      assert.ok(get('messages').children.length>2);
    }
    for(const c of calls){assert.equal(c.url,'/chatbot/message');assert.equal(c.method,'POST');assert.equal(c.credentials,'same-origin');assert.equal(c.headers['Content-Type'],'application/json');}
  }
  console.log(JSON.stringify({scenario:input.scenario,result:'PASS',requests:calls.map(c=>c.choice)}));
})().catch(err=>{console.error(err);process.exitCode=1;});
