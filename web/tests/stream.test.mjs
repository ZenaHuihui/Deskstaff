import {test} from 'node:test'
import assert from 'node:assert/strict'
import {decodeIma, encodeIma} from '../src/lib/ima.ts'
import {streamChat, toPersonality} from '../src/lib/stream.ts'

const traits = {openness:80, conscientiousness:85, extraversion:35, agreeableness:95, emotionalStability:90}

test('the five sliders map to numeric model fields', () => {
  assert.deepEqual(toPersonality(traits), {
    openness:0.8, conscientiousness:0.85, extraversion:0.35, agreeableness:0.95, emotional_stability:0.9,
  })
})

test('IMA blocks agree with the server audioop codec and reset between chunks', () => {
  const pcm = Int16Array.of(0,200,-2700,32000,-32768,0,120,340,42,-1,0,32767)
  const payload = Buffer.from('07f7f236d807','hex')
  assert.equal(encodeIma(new Int16Array(16000)).length, 8000)
  for (let i = 0; i < 2; i++) {
    assert.deepEqual(Buffer.from(encodeIma(pcm)), payload)
    assert.deepEqual(Array.from(decodeIma(payload)),[0,11,-19,44,-92,5,128,339,24,-18,20,541])
  }
})

test('SSE parses fragmented UTF-8 and sends vectors separately from user text', async t => {
  const body = 'data: {"event":"delta","text":"青柚"}\n\ndata: {"event":"done","reply":"青柚"}\n\n'
  t.mock.method(globalThis,'fetch', async (path, args) => {
    assert.equal(path, '/api/chief/chat/stream')
    assert.deepEqual(JSON.parse(args.body), {
      message:'植物叫什么',force_channel:'chat',personality:toPersonality(traits),
    })
    return new Response(new ReadableStream({start(controller) {
      for (const byte of new TextEncoder().encode(body)) controller.enqueue(Uint8Array.of(byte))
      controller.close()
    }}))
  })
  const seen = []
  const done = await streamChat('植物叫什么',traits,new AbortController().signal,s=>seen.push(s))
  assert.deepEqual(seen,['青柚'])
  assert.equal(done.reply, '青柚')
})

test('busy, truncated stream and model error are surfaced', async t => {
  const requests = [
    new Response('{"error":{"message":"模型忙"}}',{status:409}),
    new Response('data: {"event":"delta","text":"半句"}\n\n'),
    new Response('data: {"event":"error","message":"上游中断"}\n\n'),
  ]
  t.mock.method(globalThis,'fetch',async()=>requests.shift())
  for (const expected of [/模型忙/, /未完成/, /上游中断/]) {
    await assert.rejects(streamChat('你好',traits,new AbortController().signal,()=>{}),expected)
  }
})

import {SpeechBoundary} from '../src/lib/speech.ts'

test('voice hints survive short pauses and release on a sentence boundary', () => {
  const boundary = new SpeechBoundary()
  const quiet = new Int16Array(320)
  const voice = new Int16Array(320).fill(1500)
  for (let i=0;i<10;i++) boundary.observe(voice)
  for (let i=0;i<8;i++) boundary.observe(quiet)
  assert.equal(boundary.speaking, true)
  assert.equal(boundary.endOfPhrase(5760), false)
  for (let i=0;i<6;i++) boundary.observe(quiet)
  assert.equal(boundary.speaking, false)
  assert.equal(boundary.endOfPhrase(7680), true)
  assert.equal(boundary.endOfPhrase(7680), false)
})
