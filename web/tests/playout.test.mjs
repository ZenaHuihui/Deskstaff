import test from 'node:test'
import assert from 'node:assert/strict'
import {SpeechPlayout} from '../src/lib/playout.ts'
import {textFollowUp} from '../src/lib/liveVision.ts'

test('prepare the next second while speaking, within two outstanding requests',()=>{
  const p=new SpeechPlayout()
  assert.equal(p.needsAudio(0,0),false)
  p.observe(false,false)
  assert.equal(p.needsAudio(0,1),true)
  assert.equal(p.needsAudio(0,2),false)
  const first=p.schedule(0,1)
  assert.equal(p.needsAudio(0,1),false)
  assert.equal(p.needsAudio(0,0),true)
  const second=p.schedule(.61,1)
  assert.equal(second,first+1)
  assert.equal(p.needsAudio(.61,0),false)
  assert.equal(p.needsAudio(.80,0),true)
  p.observe(false,true)
  assert.equal(p.needsAudio(5,0),false)
})

test('join audio even when a packet arrives just before playback runs out',()=>{
  const p=new SpeechPlayout()
  const t=p.schedule(0,1)
  assert.equal(p.schedule(t+.994,.76),t+1)
  assert.ok(p.schedule(3,1)>3)
  p.observe(true,false)
  assert.equal(p.needsAudio(6,0),false)
})

test('explicit text follow-ups keep the last topic when screen sharing is enabled',()=>{
  for(const text of ['继续','请继续写。','接着说','补全代码']) assert.ok(textFollowUp(text))
  for(const text of ['继续看屏幕','继续分析图片','这个人是谁']) assert.ok(!textFollowUp(text))
})
