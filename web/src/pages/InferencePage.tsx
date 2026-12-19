import {useEffect, useState} from 'react'
import {Activity, Pause, Play, RefreshCw} from 'lucide-react'
import {api} from '../lib/api'
import type {InferenceMetrics, InferenceRun} from '../types'

const fmt = (n?:number, unit='', digits=0) => typeof n==='number' && Number.isFinite(n) ? n.toFixed(digits)+unit : '—'
const clock = (t:number) => new Date(t*1000).toLocaleTimeString('zh-CN',{hour12:false})
const labels:Record<string,string> = {fast:'快速',voice:'语音',duplex:'双工',done:'完成',error:'异常',cancelled:'取消'}
const mode = (r:InferenceRun) => [labels[r.mode] || r.mode, r.transport, r.inputs.join(' + ')].filter(Boolean).join(' · ')
const mem = (mb?:number) => fmt(mb == null ? undefined : mb/1024, ' GiB', 1)

function Trend({samples, field}:{samples:Extract<InferenceMetrics,{ok:true}>['samples'];field:'gpu'|'cpu'}) {
  return <svg viewBox="0 0 300 44" preserveAspectRatio="none" className="mt-3 h-11 w-full" aria-hidden="true">
    {samples.map((s,i)=>{
      const n = s[field]
      if (n == null) return null
      const height = Math.min(44,Math.max(1,n*.44))
      return <rect key={s.time} x={300-(samples.length-i)*9.65} y={44-height} width={7.7} height={height} rx={1.5}
        fill={field==='gpu'?'var(--primary)':'var(--accent)'} />
    })}
  </svg>
}

export function InferencePage() {
  const [data,setData] = useState<Extract<InferenceMetrics,{ok:true}> | null>(null)
  const [offline,setOffline] = useState(false)
  const [paused,setPaused] = useState(false)
  const [refresh,setRefresh] = useState(0)
  useEffect(()=>{
    let stopped = false
    let timer = 0
    async function tick() {
      if (!document.hidden) {
        const next = await api.getInferenceMetrics()
        if (stopped) return
        if (next?.ok) setData(next)
        setOffline(!next?.ok)
      }
      if (!paused && !stopped) timer = window.setTimeout(tick,2000)
    }
    void tick()
    return ()=>{stopped=true;window.clearTimeout(timer)}
  },[paused,refresh])
  const last = data?.samples[data.samples.length - 1]
  const run = data?.active
  const totals = data?.totals
  const status = offline ? '连接中断' : !data ? '正在读取' : paused ? '已暂停' : run ? run.phase : '空闲'
  return <div className="mx-auto flex w-full max-w-[1080px] flex-col gap-4 py-2 text-[13px] text-text-1 tabular-nums">
    <header className="flex flex-wrap items-center gap-3">
      <h2 className="text-xl font-semibold">推理观测</h2>
      <span className={'flex items-center gap-1.5 '+(offline?'text-warn':'text-accent')}><Activity size={15}/>{status}</span>
      <span className="ml-auto text-xs text-text-2">{data && clock(data.time)} {paused?'快照':'每 2 秒刷新'}</span>
      <button className="flex items-center gap-1" onClick={()=>setPaused(!paused)}>{paused?<Play size={14}/>:<Pause size={14}/>}{paused?'继续':'暂停'}</button>
      <button aria-label="刷新推理指标" onClick={()=>setRefresh(n=>n+1)}><RefreshCw size={15}/></button>
    </header>
    {offline && <p role="alert" className="card p-4 text-warn">无法读取推理服务。{data?'以下为上次成功读取的快照。':''}请检查模型服务或隧道连接。</p>}
    {data && <>
      <section className="card p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-semibold">MiniCPM-o 4.5 · {data.engine.backend?.toUpperCase() || '—'}</h3>
          <span className="text-xs text-text-2">本次启动以来 · 完成 {totals?.done}　取消 {totals?.cancelled}　繁忙拒绝 {totals?.busy}　异常 {totals?.error}</span>
        </div>
        <div className="my-4 grid grid-cols-2 gap-4 border-y border-border py-4 md:grid-cols-4">
          {(['gpu','cpu'] as const).map(k=><div key={k}>
            <p className="text-text-2">{k.toUpperCase()} 使用率</p>
            <strong className="text-xl">{fmt(last?.[k],'%')}</strong>
            <Trend samples={data.samples} field={k}/>
          </div>)}
          <div><p className="text-text-2">显存占用</p><strong className="text-xl">{mem(last?.vram_mb)}</strong>
            <p className="mt-4 text-text-2">共 {mem(last?.total_mb)}</p></div>
          <div><p className="text-text-2">温度 / 功耗</p><strong className="text-xl">{fmt(last?.temp,' °C')}</strong>
            <p className="mt-4 text-text-2">{fmt(last?.watts,' W',1)}</p></div>
        </div>
        <p className="text-xs text-text-2">{last?.device || '未读取到设备'} · 最近 {data.samples.length} 个采样点{last && data.time-last.time>8?' · 设备采样已延迟':''}</p>
      </section>
      <section className="card p-5">
        <h3 className="font-semibold">当前推理 <span className="ml-2 font-normal text-text-2">{run ? mode(run) : '暂无请求'}</span></h3>
        {run && <>
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
            {Object.entries({'生成速度':fmt(run.tps,' tok/s',1),'排队消息':fmt(run.queued),'人格向量':run.style==='五维'?'五维 v'+run.revision:run.style,
              '累计注入':fmt(run.steps,' 次'),'首字':fmt(run.first_text_ms,' ms'),'首音':fmt(run.first_audio_ms,' ms'),
              '最近一段':fmt(run.last_ms,' ms'),'已用时间':fmt((run.elapsed_ms??0)/1000,' s',1)}).map(([k,v])=>
              <div key={k}><p className="text-xs text-text-2">{k}</p><strong className="text-base">{v || '—'}</strong></div>)}
          </div>
          {run.perf && <p className="mt-3 text-xs text-text-2">最近一段 · 预填充 {fmt(run.perf.prefill_ms,' ms')}　语言模型 {fmt(run.perf.llm_ms,' ms')}　语音合成 {fmt(run.perf.tts_ms,' ms')}　波形生成 {fmt(run.perf.token2wav_ms,' ms')}</p>}
        </>}
      </section>
      <section className="card min-w-0 p-5">
        <h3 className="font-semibold">最近请求 <span className="ml-1 text-xs text-text-2">{data.recent.length} / 40</span></h3>
        <p className="my-2 text-xs leading-5 text-text-2">双工首字和首音表示首次产生相应输出的音频段计算耗时。用户感受到的等待还包括停顿检测、传输和播放。手动挂断计为取消。</p>
        <div className="max-h-[420px] overflow-auto">
          <table className="w-full whitespace-nowrap text-left text-xs">
            <thead className="sticky top-0 bg-surface text-text-2"><tr>{['开始','模式与输入','结果','首字 ms','首音 ms','tok/s','注入次数','总时长 s'].map(k=><th className="py-3 pr-4 font-medium" key={k}>{k}</th>)}</tr></thead>
            <tbody>{data.recent.map(r=><tr key={r.start} className="border-t border-border">
              {[clock(r.start),mode(r),labels[r.result || ''] || '—',fmt(r.first_text_ms),fmt(r.first_audio_ms),fmt(r.tps,'',1),fmt(r.steps),fmt((r.elapsed_ms??0)/1000,'',1)].map((v,i)=><td key={i} className="py-3 pr-4">{v}</td>)}
            </tr>)}</tbody>
          </table>
        </div>
        {!data.recent.length && <p className="py-4 text-text-2">暂无结束的请求</p>}
      </section>
    </>}
  </div>
}
