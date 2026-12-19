import test from 'node:test'
import assert from 'node:assert/strict'
import {LiveUplink} from '../src/lib/liveUplink.ts'
import {composeVision,visualTurn,wantsScreen} from '../src/lib/liveVision.ts'

const block = (id, speech=false, final=false) => ({id, speech, final, ready:true, deadline:1200, audio:{}, text:''})
test('long calls keep the model window bounded and replace queued silence before speech',()=>{
  const q=new LiveUplink()
  let now=0
  for(let i=0;i<240;i++){
    q.add(block(i))
    const b=q.next(now,0)
    if(b)q.track({sent:now,bytes:32})
    assert(q.inflight<=2 && q.queued<=1)
    now+=1000
    if(i%4===0)q.ack(now)
  }
  assert.equal(q.inflight,2)
  assert.equal(q.next(now,0),undefined)
  q.add(block('speech',true))
  q.add(block('end',false,true))
  q.ack(now)
  assert.equal(q.next(now,0).id,'speech')
  assert.equal(q.next(now,0).id,'end')
})

test('slow memory lookup has an absolute deadline and does not reserve model capacity',()=>{
  const q=new LiveUplink()
  const turn={...block(1,true,true),ready:false}
  q.add(turn)
  assert.equal(q.next(1000,0),undefined)
  assert.equal(q.inflight,0)
  q.add(block(2))
  assert.equal(q.next(1200,0),turn)
  q.track({source:'camera',sent:1200,bytes:100})
  assert(q.constrained(2200,0))
  assert.equal(q.ack(2450).source,'camera')
  assert.equal(q.next(2450,0).id,2)
})

test('persistent pressure preserves the final block, times out and can discard unsent media',()=>{
  const q=new LiveUplink()
  q.add(block('end',false,true))
  for(let i=0;i<3;i++)q.add(block(i,true))
  assert.equal(q.add(block(4,true)),false)
  assert.equal(q.queued,4)
  assert.equal(q.next(1,70000),undefined)
  assert(q.stalled(10002))
  assert.equal(q.next(10003,0).id,'end')
  q.discardWaiting()
  assert.equal(q.queued,0)
})

test('both uncropped images reach one JPEG, and either can operate independently',()=>{
  const draws=[]
  const canvas={getContext(){return {fillRect(){}, drawImage(...args){draws.push(args)}}},toDataURL(){return 'data:image/jpeg;base64,xx'}}
  const camera={readyState:3,videoWidth:640,videoHeight:480}
  const screen={readyState:4,videoWidth:1280,videoHeight:720}
  assert.equal(composeVision(canvas,camera,screen,true,false).source,'both')
  assert.equal(draws[0][0],screen)
  assert.equal(draws[1][0],camera)
  assert(draws[0][2]+draws[0][4]<=draws[1][2])
  assert(Math.abs(draws[1][3]/draws[1][4]-4/3)<1e-10)
  assert.equal(composeVision(canvas,camera,null,true,true).source,'camera')
  assert.equal(canvas.width,320)
  assert.equal(composeVision(canvas,null,screen,true,false).source,'screen')
  assert.equal(composeVision(canvas,{...camera, readyState:0},null,true,false),undefined)
})

import {IdleGate,quietTime} from '../src/lib/idle.ts'

test('one check-in per unanswered turn, timers reset on activity and voice rearms it',()=>{
  const gate=new IdleGate()
  gate.activity(1000)
  assert.equal(gate.due(90999,90),false)
  assert.equal(gate.due(91000,90),true)
  const pending=gate.claim(91000)
  gate.activity(92000)
  assert.notEqual(pending,gate.revision)
  assert.equal(gate.due(400000,90),false)
  gate.activity(410000,true)
  assert.equal(gate.due(425000,15),true)
})

test('quiet hours cover midnight, equal limits disable and the end is exclusive',()=>{
  for(const clock of ['23:00','22:30','00:00','07:59']) assert(quietTime(clock,'22:30','08:00'))
  for(const clock of ['08:00','18:30']) assert(!quietTime(clock,'22:30','08:00'))
  assert(quietTime('12:20','12:00','14:00'))
  assert(!quietTime('12:20','12:00','12:00'))
})

test('screen questions prefer current screen evidence over a second camera or unrelated names',()=>{
  const q='你看我屏幕，这个人是谁？'
  assert.ok(wantsScreen(q))
  assert.ok(wantsScreen('看一下屏幕上是谁'))
  assert.ok(!wantsScreen('如何开启屏幕共享？'))
  assert.ok(!wantsScreen('我的屏幕坏了怎么修？'))
  assert.ok(!wantsScreen('你是谁'))
  assert.deepEqual(visualTurn('',q,'screen'),{missing:false,text:''})
  const input=visualTurn(q,'','screen').text
  assert.match(input,/共享屏幕/)
  assert.ok(input.includes(q))
  assert.ok(!input.includes('小暖'))
  assert.match(visualTurn('这个人是谁','', 'both').text,/上半是屏幕/)
  for (const source of [undefined,'camera']) assert.ok(visualTurn(q,'',source).missing)
  assert.equal(visualTurn('','', 'both'),undefined)
  assert.equal(visualTurn('你知道我喜欢什么咖啡吗','', 'both'),undefined)
  const long=q.padEnd(512,'字')
  assert.equal(visualTurn(long,'','screen').text,long)
})

test('stopped and muted screen tracks cannot masquerade as current frames',()=>{
  for(const track of [{muted:true},{readyState:'ended'},{enabled:false}]){
    const video={videoWidth:1280,videoHeight:720,readyState:4,srcObject:{getVideoTracks:()=>[track]}}
    assert.equal(composeVision({},null,video,true,false),undefined)
  }
})

import {ReplyWatch} from '../src/lib/replyWatch.ts'

test('two listening receipts trigger exactly one retry, never a second one',()=>{
  const watch=new ReplyWatch()
  const id=watch.begin('v1')
  watch.sent(id,500)
  watch.ack(undefined,undefined,true,false)
  watch.ack(id,'',true,false)
  assert.equal(watch.poll(2300,'v1'),undefined)
  watch.ack(undefined,'',true,false)
  assert.equal(watch.poll(2300,'v1'),undefined)
  watch.transcript(id,' 三加五等于几？ ')
  assert.deepEqual(watch.poll(2400,'v1'),{id,failed:false,text:'三加五等于几？'})
  watch.sent(id,2400)
  watch.ack(id,'',true,false)
  watch.ack(undefined,'',true,false)
  assert.deepEqual(watch.poll(4200,'v1'),{failed:true})
  assert.equal(watch.active,false)
})

test('real reply, fresh speech and a profile switch prevent stale replay',()=>{
  const watch=new ReplyWatch()
  const id=watch.begin('v1','第一个问题')
  watch.sent(id,0)
  watch.ack(id,'',true,false)
  watch.ack(undefined,'收到',false,false)
  assert.equal(watch.active,false)
  const second=watch.begin('v1')
  watch.cancel()
  const third=watch.begin('v1','第三个问题')
  watch.transcript(second,'上个问题')
  watch.sent(third,500)
  watch.ack(third,'',false,true)
  assert.equal(watch.poll(2000,'v2'),undefined)
  assert.equal(watch.active,false)
})

test('empty turn end is recoverable, missing transcript never fabricates a question',()=>{
  const watch=new ReplyWatch()
  const id=watch.begin(undefined,'帮我看屏幕')
  watch.sent(id,100)
  watch.ack(id,'',false,true)
  assert.equal(watch.poll(400,undefined).text,'帮我看屏幕')
  const next=watch.begin('v1')
  watch.sent(next,0)
  watch.ack(next,'',false,true)
  assert.equal(watch.poll(500,'v1'),undefined)
  assert.deepEqual(watch.poll(6100,'v1'),{failed:true})
})
