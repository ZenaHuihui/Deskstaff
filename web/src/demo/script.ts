export const length = 66
export const scenes = [
  [0, '入职初始化'],
  [12.4, '入座唤醒'],
  [21.68, '中途打断'],
  [29.4, '卡壳介入'],
  [36.65, '脱敏改写'],
  [60.9, '回写与休眠'],
] as const
export const beats = [
  2.65, 5.4, 6.9, 8.1, 10.3, 12.4, 21.5, 24.55, 29.2, 29.4, 36.5, 39.32, 41.5, 43.4, 48.4, 52.5, 58.1, 60.8,
  63.9, 66,
]
export const lines = [
  [0.35, 2.95, '你想不想拥有一个……属于你自己的私人秘书？'],
  [
    12.8,
    21.68,
    '早。昨天《Q4 产品方案》还差第 6–7 页对比维度，下午 14:00 有线上评审会（813 224），我先帮你把相关资料和上版提纲调出来——',
  ],
  [21.68, 24.5, '等等，我现在还不想干，先点一杯咖啡吧。'],
  [24.7, 29.1, '好的哥们，前几天都喝的瑞幸，今天可以考虑换换口味。'],
  [32.7, 36.4, '停了 7 分钟没动，这一页 PPT 有什么困难吗？'],
  [36.65, 39.3, '这块太硬了，领导估计看不懂。'],
  [43.45, 48.3, '你指的是第 7 页中间「端侧量化与并发调度」那段吧。给你三个版本。'],
  [49.05, 54.65, '第三种侧重业务价值，零额外硬件投入，实现低延迟且隐私可控的桌面助理。'],
  [54.95, 58.05, '好的，第三版挺好的，我自己改进去。'],
  [58.25, 60.6, '好，第三版已留好，改完随时喊我。'],
] as const

export const choices = [
  ['稳妥汇报版', '单机即可流畅运行，响应速度显著提升。'],
  ['成本对比版', '省去云端算力开销，敏感数据全程留本地。'],
  ['结论价值版', '零额外硬件投入，实现低延迟且隐私可控的桌面助理。'],
] as const
export const steps = [
  ['plan', '定位第 7 页 · 端侧量化与并发调度'],
  ['dispatch', '遮盖三处敏感信息 · 云端 A'],
  ['verify', '本地还原占位符，核对关键指标'],
  ['commit', '生成 3 份改写，写入演示审计'],
] as const

const pairs = [
  ['Q4 产品方案', '⟨DOC_1⟩'],
  ['远航数据', '⟨ORG_1⟩'],
  ['¥240,000', '⟨AMOUNT_1⟩'],
]
export const original = '《Q4 产品方案》与远航数据联合评审，预算 ¥240,000。'
export const masked = pairs.reduce((s, [name, id]) => s.replace(name, id), original)
export const restored = pairs.reduce((s, [name, id]) => s.replace(id, name), masked) === original

export const clamp = (x: number) => Math.max(0, Math.min(1, x))
export const ease = (x: number) => 1 - (1 - clamp(x)) ** 3
export function typeLine(index: number, time: number) {
  const [start, end, text] = lines[index]
  return text.slice(0, Math.ceil(text.length * clamp((time - start) / (end - start - 0.1))))
}
export function stamp(t: number) {
  return (
    Math.floor(t / 60)
      .toString()
      .padStart(2, '0') +
    ':' +
    Math.floor(t % 60)
      .toString()
      .padStart(2, '0')
  )
}
