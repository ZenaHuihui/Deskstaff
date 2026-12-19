import test from 'node:test'
import assert from 'node:assert/strict'
import {LiveUplink} from '../src/lib/liveUplink.ts'
import {composeVision} from '../src/lib/liveVision.ts'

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
