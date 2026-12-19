export type NavRoute =
  | 'home'
  | 'conversation'
  | 'personality'
  | 'memory'
  | 'tasks'
  | 'privacy'
  | 'settings'
  | 'inference'

export type OnboardingStage = 'intro' | 'job' | 'deck' | 'guide' | 'ready'

export type PetState =
  | 'idle'
  | 'listening'
  | 'thinking'
  | 'speaking'
  | 'working'
  | 'alert'
  | 'sleep'

export type SourceKind = 'memory' | 'camera' | 'both' | 'screen' | 'calendar' | 'cloud' | 'local'

export type MemoryLayer = 'semantic' | 'episodic' | 'persona'

export type TaskStatus = 'draft' | 'active' | 'blocked' | 'done'

export type NetworkPolicy = 'allow' | 'ask' | 'deny'

export type BuiltinSkin = 'obsidian' | 'slate' | 'graphite' | 'emerald'

export interface ExperienceItem {
  period: string
  role: string
  detail: string
}

export interface TonePreset {
  label: string
  prefix: string
  styleNote: string
}

export interface PersonaTraitsVector {
  openness: number           // 开放性 0-100
  conscientiousness: number  // 尽责性 0-100
  extraversion: number       // 外向性 0-100
  agreeableness: number      // 宜人性 0-100
  emotionalStability: number // 情绪稳定性 0-100
}

export interface Persona {
  id: string
  name: string
  englishName: string
  avatarBg: string
  mbti: string
  category: 'strict' | 'humor' | 'gentle' | 'geek' | 'creative'
  personalityType: string
  badgeColor: string
  experience: string
  education: string
  workStyle: string
  summary: string
  experiences: ExperienceItem[]
  specialties: string[]
  catchphrase: string
  quirk: string
  trashQuip: string
  morningTemplate: string
  coffeeTemplate: string
  traits: PersonaTraitsVector
  tones: {
    default: TonePreset
    serious: TonePreset
    relaxed: TonePreset
  }
  interviewAnswers: {
    procrastinate: string
    multitask: string
    weakness: string
    seriousCheck: string
    fallback: string
  }
}

export interface HiringBrief {
  title: string
  styles: string[]
  needs: string[]
}

export interface FirstRunPrefs {
  proactiveEnabled?: boolean
  proactiveSeconds?: number
  callName: string
  dndStart: string
  dndEnd: string
  petEdge: 'right' | 'left'
}

export interface ToolStep {
  phase: 'plan' | 'dispatch' | 'verify' | 'commit'
  label: string
  detail: string
  status: 'done' | 'running' | 'pending'
  where: 'local' | 'cloud'
  ms?: number
}

export type MessageRole = 'user' | 'assistant' | 'tool' | 'memory-ref' | 'system'

export interface ChatMessage {
  id: string
  role: MessageRole
  content: string
  timestamp: string
  source?: SourceKind
  latencyMs?: number
  where?: 'local' | 'cloud'
  interrupted?: boolean
  auditId?: string
  toolSteps?: ToolStep[]
  toolSummary?: string
  memoryRef?: { layer: MemoryLayer; id: string; content: string }
}

export interface MemoryItem {
  id: string
  layer: MemoryLayer
  content: string
  source: string
  confidence: number
  lastHit: string
  updatedAt: string
  muted?: boolean
}

export interface TaskItem {
  id: string
  title: string
  status: TaskStatus
  step: string
  blockedReason?: string
  dueLabel?: string
  priority: 'high' | 'normal' | 'low'
  managed?: boolean
  state?: string
  planner?: string
  artifactPath?: string
  updatedAt: string
}

export interface AuditEntityMap {
  placeholder: string
  original: string
  kind: 'PERSON' | 'ORG' | 'DOC' | 'AMOUNT' | 'PHONE' | 'PATH'
}

export interface AuditRecord {
  id: string
  time: string
  task: string
  chars: number
  target: string
  entitiesCount: number
  status: 'allowed' | 'masked' | 'blocked'
  originalText: string
  maskedText: string
  mappings: AuditEntityMap[]
}

export interface PetBubble {
  id: string
  text: string
  source: SourceKind
  isAlert?: boolean
  actions?: { label: string; primary?: boolean; onClick: () => void }[]
  expandable?: boolean
}

export interface WsEvent {
  type:
    | 'state'
    | 'intent'
    | 'asr.partial'
    | 'asr.final'
    | 'llm.delta'
    | 'llm.done'
    | 'task.update'
    | 'memory.write'
    | 'privacy.request'
    | 'proactive.suggest'
  pet?: PetState
  reason?: string
  action?: string
  target?: string
  confidence?: number
  text?: string
  id?: string
  usage?: { ttft_ms: number; total_ms: number; where: 'local' | 'cloud' }
  task_id?: string
  status?: string
  step?: string
  progress?: number
  layer?: MemoryLayer
  content?: string
  task?: string
  chars?: number
  entities?: Record<string, number>
  value?: number
  budget_left?: number
}

export interface HealthInfo {
  ok: boolean
  mode: 'live' | 'offline'
  model: string
  engine: string
  vramUsedGb: number
  vramTotalGb: number
  ttftMs: number
  e2eMs: number
  wsConnected: boolean
  petConnected: boolean
}

export interface ToastItem {
  id: string
  message: string
  variant?: 'info' | 'success' | 'warn'
  durationMs?: number
  undoLabel?: string
  onUndo?: () => void
}

export type OsPermissionChannel = 'screen' | 'camera' | 'mic' | 'accessibility'

export type OsPermissionStatus = 'granted' | 'denied' | 'not_determined' | 'unknown'

export interface OsPermissionEntry {
  channel: OsPermissionChannel
  status: OsPermissionStatus
  enabled: boolean
  active: boolean
}

export interface BackendPermissionsResponse {
  ok: boolean
  platform: string
  permissions: Record<OsPermissionChannel, OsPermissionEntry>
}

export interface AdaptiveProfile {
  staff_id: string
  generation: string
  version: number
  traits_vector: PersonaTraitsVector
  baseline: PersonaTraitsVector
  learning: boolean
  call_memory: boolean
  changes: Array<{
    time: string
    kind: string
    delta: Partial<PersonaTraitsVector>
    reason: string
  }>
}

export interface InferenceRun {
  start: number
  mode: string
  transport: string
  phase: string
  inputs: string[]
  style?: string
  revision?: number
  steps?: number
  queued?: number
  result?: string
  elapsed_ms?: number
  first_text_ms?: number
  first_audio_ms?: number
  last_ms?: number
  tps?: number
  perf?: { prefill_ms?: number; llm_ms?: number; tts_ms?: number; token2wav_ms?: number }
}

export type InferenceMetrics = {ok:false} | {
  ok: true
  time: number
  since: number
  engine: {backend?: string; token_graph?:boolean; speech_graph?:boolean; flow_graph?:boolean}
  totals: {done:number; cancelled:number; error:number; busy:number}
  active: InferenceRun | null
  recent: InferenceRun[]
  samples: {time:number; device?:string; gpu?:number; cpu?:number; vram_mb?:number; total_mb?:number; watts?:number; temp?:number}[]
}
