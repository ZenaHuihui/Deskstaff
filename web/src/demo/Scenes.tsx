import { useRef, useState } from 'react'
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  Bell,
  Brain,
  Check,
  CheckCircle2,
  ChevronDown,
  Clock3,
  Cloud,
  Coffee,
  FileText,
  FolderOpen,
  LockKeyhole,
  Mic,
  Moon,
  MousePointer2,
  Presentation,
  ScanFace,
  ScreenShare,
  ShieldCheck,
  Video,
} from 'lucide-react'
import { Portrait } from '../components/shared/Portrait'
import { StickmanAvatar } from '../components/pet/PetWidget'
import { PERSONA_RESUMES } from '../data/resumes'
import { toPersonality } from '../lib/stream'
import { choices, clamp, ease, lines, masked, original, restored, steps, typeLine } from './script'

type Props = {
  t: number
  jump: (t: number) => void
  pick: number
  choose: (n: number) => void
  nick: string
  name: (s: string) => void
}
function Wave({ t }: { t: number }) {
  return (
    <span className="md-wave">
      {Array.from({ length: 15 }, (_, i) => (
        <i
          key={i}
          style={{ height: 4 + Math.abs(Math.sin(t * 9 + i * 1.8)) * 20 * (1 - Math.abs(7 - i) / 10) }}
        />
      ))}
    </span>
  )
}

function Heading({ t, jump }: Props) {
  const n = Math.ceil(clamp((t - 0.1) / 2.42) * lines[0][2].length)
  return (
    <section className="md-hero">
      <div className="md-orbit" style={{ transform: 'rotate(' + t * 9 + 'deg)' }}>
        <div />
        <div />
        <div />
      </div>
      <div className="md-hero-copy">
        <span className="md-kicker">DESKSTAFF / 早间开工</span>
        <h1>
          {lines[0][2].slice(0, Math.min(10, n))}
          <br />
          <em>{lines[0][2].slice(10, n)}</em>
          <b />
        </h1>
        <button onClick={() => jump(5.4)} className="md-button">
          招聘私人秘书 <ArrowRight size={21} />
        </button>
      </div>
    </section>
  )
}

function Hire({ t, jump, pick, choose, nick, name }: Props) {
  const drag = useRef(0)
  const [offset, move] = useState(0)
  const profile = PERSONA_RESUMES[pick]
  const prefs = t >= 9.9
  const interview = t >= 7.65
  const first = t < 6.7
  const reject = () => {
    if (!first) choose((pick + 1) % 12)
    jump(6.9)
  }
  const meet = () => {
    if (first) choose((pick + 11) % 12)
    jump(8.1)
  }
  const prev = PERSONA_RESUMES[(pick + 11) % 12]
  const fly = ease((t - 6.05) / 0.65)
  const values = Object.values(toPersonality(profile.traits))
  return (
    <section className="md-hire">
      <div className="md-intro">
        <span className="md-kicker">
          私人秘书 / {prefs ? '入职设置' : interview ? '单独面试' : '简历筛选'}
        </span>
        <h1>
          {prefs ? '明早见，' + profile.name + '。' : interview ? '聊聊你的工作方式。' : '12 份简历，选谁？'}
        </h1>
        {prefs ? (
          <div className="md-setup">
            <label>
              我的称呼
              <input maxLength={10} value={nick} onChange={(e) => name(e.target.value)} />
            </label>
            <label>
              勿扰时段 <b>22:30 — 08:00</b>
            </label>
            <label>
              演示权限{' '}
              <b>
                <Video /> 摄像头 <Mic /> 语音 <ScreenShare /> 屏幕
              </b>
            </label>
          </div>
        ) : interview ? (
          <>
            <p>如果我忙着做方案，你会怎么配合？</p>
            <div className="md-quote">{profile.catchphrase}</div>
          </>
        ) : (
          <>
            <p>
              岗位已发布 · 桌面私人秘书
              <br />
              擅长梳理日程、跟进方案，知道什么时候该安静。
            </p>
            <div className="md-pills">
              <span>日程管理</span>
              <span>文案润色</span>
              <span>隐私保护</span>
            </div>
          </>
        )}
        <div className="md-actions">
          {!prefs && (
            <button className="md-outline" onClick={reject}>
              <ArrowLeft size={18} /> {interview ? '换一位' : '左滑淘汰'}
            </button>
          )}
          <button className="md-button" onClick={() => (interview ? jump(prefs ? 12.4 : 10.3) : meet())}>
            {prefs ? '确认上岗' : interview ? '录用 ' + profile.name : '右滑面试'}
            <ArrowRight size={18} />
          </button>
        </div>
      </div>
      <div className="md-stack">
        {PERSONA_RESUMES.map((_, i) => {
          if (i === 0) return null // The first candidate has a separate sheet that slides off the stack.
          const card = PERSONA_RESUMES[(pick + 11 - i) % 12]
          const top = i === 11
          const drop = ease((t - 3.55 - i * 0.075) / 0.7)
          const swipe = 115 * Math.sin(Math.PI * clamp((t - 7.03) / 0.92))
          const x = top ? (first ? 0 : offset + swipe) : ((i % 5) - 2) * 18
          const angle = top ? x * 0.035 : (((i * 7) % 11) - 5) * 2.6
          return (
            <div
              key={card.id}
              className="md-paper"
              style={{
                transform:
                  'translate(' +
                  x +
                  'px,' +
                  ((1 - drop) * -1100 + (11 - i) * 2) +
                  'px) rotate(' +
                  (angle + (1 - drop) * 38) +
                  'deg)',
                zIndex: i + 1,
              }}
              onPointerDown={(e) => {
                if (top && !prefs) {
                  drag.current = e.clientX
                  e.currentTarget.setPointerCapture(e.pointerId)
                }
              }}
              onPointerMove={(e) => {
                if (e.currentTarget.hasPointerCapture(e.pointerId)) move(e.clientX - drag.current)
              }}
              onPointerUp={(e) => {
                if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
                if (offset < -65) reject()
                else if (offset > 65) meet()
                move(0)
              }}
              onPointerCancel={() => move(0)}
            >
              <div className="md-paperhead">
                DESKSTAFF <span>个人简历　/　{String(((pick + 11 - i) % 12) + 1).padStart(2, '0')}</span>
              </div>
              <div className="md-paperbio">
                <div>
                  <h2>{card.name}</h2>
                  <strong>
                    {card.englishName} · {card.mbti}
                  </strong>
                </div>
                <Portrait id={card.id} bg={card.avatarBg} className="h-24 w-20 rounded-lg" />
              </div>
              <h3>{card.personalityType}</h3>
              <p>{card.summary}</p>
              <h4>大五人格向量</h4>
              {['开放性', '尽责性', '外向性', '宜人性', '情绪稳定性'].map((a, j) => (
                <div key={a} className="md-axis">
                  {a}
                  <div>
                    <div
                      style={{
                        width: card.traits[Object.keys(card.traits)[j] as keyof typeof card.traits] + '%',
                      }}
                    />
                  </div>
                  <b>{Object.values(toPersonality(card.traits))[j].toFixed(2)}</b>
                </div>
              ))}
              {top && prefs && <div className="md-stamp">已录用</div>}
            </div>
          )
        })}
        {!interview && fly < 1 && (
          <div
            className="md-paper md-out"
            style={{
              opacity: ease((t - 4.8) / 0.35) * (1 - fly),
              transform: 'translateX(' + (-560 * fly + offset) + 'px) rotate(' + (-4 - 25 * fly) + 'deg)',
            }}
          >
            <div className="md-paperhead">
              DESKSTAFF <span>个人简历　/　{String(((pick + 11) % 12) + 1).padStart(2, '0')}</span>
            </div>
            <div className="md-paperbio">
              <div>
                <h2>{prev.name}</h2>
                <strong>
                  {prev.englishName} · {prev.mbti}
                </strong>
              </div>
              <Portrait id={prev.id} bg={prev.avatarBg} className="h-24 w-20 rounded-lg" />
            </div>
            <h3>{prev.personalityType}</h3>
            <p>{prev.summary}</p>
            <h4>工作经历</h4>
            <p>{prev.experience}</p>
            <h4>专业技能</h4>
            <p>{prev.specialties.join('　')}</p>
          </div>
        )}
      </div>
      {prefs && (
        <div className="md-synced">
          <CheckCircle2 size={18} />
          演示档案 · 五维已载入　{values.map((v) => v.toFixed(2)).join(' / ')}
        </div>
      )}
    </section>
  )
}

function Day({ t, jump, nick }: Props) {
  const coffee = t >= 21.68
  return (
    <div className="md-day">
      <span className="md-kicker">我的工作台　/　今天</span>
      <h1>
        早上好，{nick.trim() || '哥们'}
        <span>。</span>
      </h1>
      <div className="md-presence">
        <ScanFace /> 已入座 <i /> <span>user_present</span>
      </div>
      <div className="md-plan">
        <button onClick={() => jump(29.4)}>
          <Presentation />
          <div>
            <small>昨天未完成　·　06 / 07</small>
            <h3>Q4 产品方案</h3>
            <p>补充第 6–7 页的对比维度</p>
          </div>
          <ArrowUpRight />
        </button>
        <div>
          <Video />
          <div>
            <small>14:00 — 15:00　·　线上会议</small>
            <h3>产品方案评审会</h3>
            <p>会议号　813 224</p>
          </div>
          <Bell />
        </div>
      </div>
      {coffee ? (
        <div className="md-coffee">
          <Coffee />
          <div>
            <b>早间咖啡偏好</b>
            <p>最近几次选择瑞幸 · 今天想换个口味</p>
          </div>
          <Brain />
        </div>
      ) : (
        <div className="md-docs">
          <FolderOpen />
          上版提纲.docx <FileText /> 对比资料.xlsx
        </div>
      )}
    </div>
  )
}

function Slides({ t, jump }: Props) {
  const stuck = t >= 32.7
  const min = clamp((t - 29.7) / 3) * 7
  const changed = t > 59.4
  return (
    <div className="md-slides">
      <div className="md-titlebar">
        <Presentation size={22} /> Q4 产品方案.pptx <span>第 7 页 / 共 12 页</span>
      </div>
      <div className="md-edit">
        <div className="md-rail">
          {[5, 6, 7, 8].map((n) => (
            <button key={n} className={n === 7 ? 'current' : ''} onClick={() => n === 7 && jump(32.7)}>
              <b>0{n}</b>
              <div />
              <div />
              <div />
            </button>
          ))}
        </div>
        <div className="md-slide">
          <div className="md-topline">
            Q4　 /　 PRODUCT STRATEGY <b>07</b>
          </div>
          <h2>桌面智能，触手可及</h2>
          <p>在本地完成多模态推理与隐私保护</p>
          <button className={'md-paragraph ' + (t >= 36.65 ? 'highlight' : '')} onClick={() => jump(36.65)}>
            <strong>{changed ? '结论与业务价值' : '端侧量化与并发调度'}</strong>
            <p>
              {changed
                ? choices[2][1]
                : '通过低比特权重量化与异步并发调度，降低模型常驻开销，优化端侧推理时延。'}
            </p>
          </button>
          <div className="md-tags">
            <span>本地执行</span>
            <span>低延迟</span>
            <span>数据可控</span>
          </div>
          {t >= 35.5 && t < 44 && (
            <MousePointer2
              className="md-pointer"
              style={{
                transform:
                  'translate(' +
                  120 * (1 - ease((t - 35.5) / 1.6)) +
                  'px,' +
                  100 * (1 - ease((t - 35.5) / 1.6)) +
                  'px)',
              }}
            />
          )}
        </div>
      </div>
      {t < 39.4 ? (
        <div className="md-clock">
          <Clock3 size={19} />第 7 页停留 {Math.floor(min)}:
          {String(Math.floor((min % 1) * 60)).padStart(2, '0')}{' '}
          <div>
            <i style={{ width: (min / 7) * 100 + '%' }} />
          </div>{' '}
          {stuck ? '适时提醒' : '静默陪伴 · 时间快进'}
        </div>
      ) : (
        <div className="md-clock">
          <ShieldCheck size={19} />
          {changed ? '已由用户手动修改' : '已定位选中段落 · 原文件保持不变'}
        </div>
      )}
    </div>
  )
}

function Audit({ t, jump }: Props) {
  return (
    <div className="md-audit">
      <div className="md-row">
        <span className="md-kicker">PRIVACY　/　隐私审计</span>
        <span className="md-chip">
          <LockKeyhole size={16} /> 模拟云端 A · 无真实外发
        </span>
      </div>
      <h2>只发送改写所需的信息</h2>
      <div className="md-diff">
        <small>本地原文</small>
        <p>{original}</p>
        <small>出网预览 · 3 处已掩码</small>
        <p className="safe">{masked}</p>
      </div>
      <div className="md-auditfoot">
        <ShieldCheck /> {t >= 42.3 && restored ? '占位符还原一致 · 指标核对通过' : '正在核对占位符与关键指标'}
        <button onClick={() => jump(52.5)}>
          查看改写 <ArrowRight size={17} />
        </button>
      </div>
    </div>
  )
}

function Memory({ t }: Props) {
  return (
    <section className="md-memory">
      <span className="md-kicker">SESSION RECAP　/　早间记录</span>
      <h1>今天，又多了解了你一点。</h1>
      {[
        ['语义记忆', '咖啡偏好偶有变化', '不再默认只推瑞幸，偶尔建议换换口味。'],
        ['人格记忆', '向领导汇报时，结论先行', '优先使用「结论 + 业务价值」版本。'],
      ].map(([k, a, b], i) => (
        <div
          className="md-note"
          key={k}
          style={{
            opacity: ease((t - 61 - i * 0.9) / 0.5),
            transform: 'translateY(' + 25 * (1 - ease((t - 61 - i * 0.9) / 0.5)) + 'px)',
          }}
        >
          <Brain />
          <div>
            <small>
              {k} · {i ? '新增' : '更新'}
            </small>
            <h3>{a}</h3>
            <p>{b}</p>
          </div>
          <CheckCircle2 />
        </div>
      ))}
      <p className="md-footnote">本次演示已更新 2 条记忆　·　仅在演示中保留</p>
    </section>
  )
}

function Conversation({ t, jump, pick, nick }: Props) {
  const [expanded, open] = useState(false)
  const persona = PERSONA_RESUMES[pick]
  const rewriting = t >= 39.4
  const asleep = t >= 63.35
  const speaking = lines.some(([a, b], i) => ![0, 2, 5, 8].includes(i) && t >= a && t < b)
  const listening = lines.some(([a, b], i) => [2, 5, 8].includes(i) && t >= a && t < b)
  const state = asleep
    ? 'sleep'
    : listening
      ? 'listening'
      : speaking
        ? 'speaking'
        : t > 39.4 && t < 43.45
          ? 'thinking'
          : 'idle'
  const bubble = (n: number, source?: string) => {
    if (t < lines[n][0]) return null
    const you = [2, 5, 8].includes(n)
    return (
      <div className={'md-message ' + (you ? 'me' : '') + (n === 1 && t >= 21.68 ? ' cut' : '')} key={n}>
        <small>
          {you ? '我' : persona.name}
          {source && <span>{source}</span>}
          {n === 1 && t >= 21.68 && <strong>已停止</strong>}
        </small>
        <p>{typeLine(n, t).replace('哥们', () => nick.trim() || '哥们')}</p>
      </div>
    )
  }
  return (
    <aside className="md-chat">
      <div className="md-person">
        <Portrait id={persona.id} bg={persona.avatarBg} className="h-12 w-12 rounded-xl" />
        <div>
          <b>{persona.name}</b>
          <small>{persona.personalityType} · 私人秘书</small>
        </div>
        <div className="md-status">
          {asleep
            ? '休眠'
            : speaking
              ? '说话中'
              : listening
                ? '倾听中'
                : state === 'thinking'
                  ? '处理中'
                  : '在线'}
        </div>
      </div>
      <div className="md-log">
        {t < 29.4 ? (
          <>
            {bubble(1, '日程')}
            {bubble(2)}
            {bubble(3, '记忆')}
            {t >= 13 && t < 21.68 && (
              <button className="md-interrupt" onClick={() => jump(21.68)}>
                <Mic size={16} />
                打断播报
              </button>
            )}
          </>
        ) : t < 39.4 ? (
          <>
            {t < 32.7 && (
              <div className="md-muted">
                <Clock3 />
                先不打扰，等你需要我。
              </div>
            )}
            {bubble(4, '屏幕')}
            {bubble(5)}
          </>
        ) : t < 60.9 ? (
          <>
            {t < 43.45 && bubble(5)}
            <button className="md-process" onClick={() => open(!expanded)}>
              <Cloud size={18} /> {t < 43.45 ? '正在处理' : '云端 A · 已脱敏'} <ChevronDown size={15} />
            </button>
            {(t < 43.45 || expanded) && (
              <div className="md-steps">
                {steps.map(([k, desc], i) => (
                  <div key={k} style={{ opacity: t >= 39.4 + i * 0.94 ? 1 : 0.27 }}>
                    <Check size={16} />
                    <b>{k}</b>
                    {desc}
                  </div>
                ))}
              </div>
            )}
            {t >= 43.45 && !expanded && (
              <>
                {t < 54.95 && bubble(6, '云端')}
                {choices.map(
                  ([name, desc], i) =>
                    t >= 47 + i * 1.5 &&
                    (t < 54.95 || i === 2) && (
                      <button
                        key={name}
                        className={'md-choice ' + (i === 2 && t >= 55 ? 'selected' : '')}
                        onClick={() => (i === 2 ? jump(55.05) : jump(48.3 + i * 1.5))}
                      >
                        <b>
                          0{i + 1}　{name}
                          {i === 2 && t >= 55 ? '　✓ 已选' : ''}
                        </b>
                        {desc}
                      </button>
                    ),
                )}
                {t >= 54.95 && (
                  <>
                    {bubble(8)}
                    {bubble(9)}
                  </>
                )}
              </>
            )}
          </>
        ) : (
          <div className="md-rest">
            <Moon />
            <h3>{asleep ? '离座休眠' : '整理工作记忆'}</h3>
            <p>{asleep ? '已降低采样频率，等你回来。' : '保留偏好，收好今天的进展。'}</p>
          </div>
        )}
      </div>
      <div className="md-pet">
        {rewriting && t < 60.9 ? (
          <button
            className="md-privacy"
            onClick={() => {
              open(false)
              jump(t < 47.2 ? 52.5 : 44.5)
            }}
          >
            <ShieldCheck size={16} /> {t < 47.2 ? '返回方案' : '云端 · 查看脱敏对照'}
          </button>
        ) : asleep ? (
          <span>低功耗　·　Z z z</span>
        ) : speaking || listening ? (
          <Wave t={t} />
        ) : (
          <span>Deskstaff</span>
        )}
        <div
          className="md-avatar"
          style={{ transform: 'translateY(' + (asleep ? 0 : 3 * Math.sin(t * 4)) + 'px)' }}
        >
          <StickmanAvatar state={state} />
        </div>
      </div>
    </aside>
  )
}

export function Scene(props: Props) {
  const { t } = props
  return (
    <>
      {t < 3.1 ? (
        <Heading {...props} />
      ) : t < 12.4 ? (
        <Hire {...props} />
      ) : (
        <main className="md-work">
          <div
            className="md-left"
            key={t < 29.4 ? 'day' : t < 39.4 ? 'slides' : t < 47.2 ? 'audit' : t < 60.9 ? 'back' : 'memory'}
          >
            {t < 29.4 ? (
              <Day {...props} />
            ) : t < 39.4 ? (
              <Slides {...props} />
            ) : t < 47.2 ? (
              <Audit {...props} />
            ) : t < 60.9 ? (
              <Slides {...props} />
            ) : (
              <Memory {...props} />
            )}
          </div>
          <Conversation key={t >= 39.4 && t < 60.9 ? 'rewrite' : 'work'} {...props} />
        </main>
      )}
    </>
  )
}
