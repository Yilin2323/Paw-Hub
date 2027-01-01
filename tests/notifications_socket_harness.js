// Execute unchanged socket client with mocked transport/DOM; no live connection.
// Part 01. Test live notifications with a mock socket
const fs=require('node:fs'), vm=require('node:vm'), assert=require('node:assert/strict'), path=require('node:path');
const handlers={}, emitted=[], toasts=[], events=[];
const badge={textContent:'2',classList:{remove:c=>assert.equal(c,'d-none')}};
const window={PAWHUB_USER_ID:3,PAWHUB_TOAST:{show:(...args)=>toasts.push(args)}};
const document={getElementById:id=>id==='pawhub-notif-badge'?badge:null,dispatchEvent:e=>events.push(e)};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/js/pawhub_socket.js'),'utf8'),{
 window,document,io:opts=>{assert.equal(JSON.stringify(opts),JSON.stringify({transports:['websocket','polling']}));return {on:(name,fn)=>handlers[name]=fn,emit:(...args)=>emitted.push(args)};},
 CustomEvent:class{constructor(type,options){this.type=type;this.detail=options.detail;}},setInterval:()=>1,clearInterval:()=>{},Date,Intl});
handlers.connect();assert.equal(JSON.stringify(emitted),JSON.stringify([['join',{user_id:3}]]));
handlers.new_notification(null);handlers.new_notification({});assert.equal(badge.textContent,'2');
const data={notification_id:77,message:'Application approved.',type:'success',title:'Good News'};
handlers.new_notification(data);
assert.deepEqual(toasts,[['Application approved.','success','Good News']]);
assert.equal(badge.textContent,'3');assert.equal(events.length,1);
assert.equal(events[0].type,'pawhub:new-notification');assert.equal(events[0].detail,data);
console.log('PASS: room join, invalid-event guard, toast, badge increment, custom event');
