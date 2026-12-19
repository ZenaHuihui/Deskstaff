import { create } from 'zustand'
import type { AuditRecord, NetworkPolicy } from '../types'
import { useAppStore } from './appStore'
import { formatTime, uid } from '../lib/utils'
import { api } from '../lib/api'

interface PrivacyStoreState {
  audits: AuditRecord[]
  selectedAuditId: string | null
  policy: NetworkPolicy
  localMappingTotal: number

  hydrate: () => Promise<void>
  loadAuditDiff: (id: string) => Promise<void>
  selectAudit: (id: string | null) => void
  setPolicy: (policy: NetworkPolicy) => void
  clearMapping: (auditId: string) => void
  appendAudit: (record: Omit<AuditRecord, 'id' | 'time'>) => AuditRecord
}

export const usePrivacyStore = create<PrivacyStoreState>((set) => ({
  audits: [],
  selectedAuditId: null,
  policy: 'ask',
  localMappingTotal: 0,

  hydrate: async () => {
    const [remoteAudits, remotePolicy] = await Promise.all([
      api.getPrivacyAudit(50),
      api.getPolicy(),
    ])
    if (remoteAudits) {
      set({
        audits: remoteAudits,
        selectedAuditId: remoteAudits[0]?.id ?? null,
        localMappingTotal: remoteAudits.reduce((sum, a) => sum + (a.mappings?.length || 0), 0),
      })
    }
    if (remotePolicy) {
      set({ policy: remotePolicy })
    }
  },

  loadAuditDiff: async (id) => {
    const detail = await api.getAuditDiff(id)
    if (!detail) return
    set((s) => ({
      audits: s.audits.map((a) => (a.id === id ? { ...a, ...detail } : a)),
    }))
  },

  selectAudit: (selectedAuditId) => set({ selectedAuditId }),

  setPolicy: async (policy) => {
    if (await api.patchPolicy(policy)) set({ policy })
    else useAppStore.getState().pushToast({message:'策略保存失败',variant:'warn'})
  },

  clearMapping: (auditId) => {
    set((s) => {
      const target = s.audits.find((a) => a.id === auditId)
      const removed = target?.mappings.length ?? 0
      return {
        audits: s.audits.map((a) =>
          a.id === auditId ? { ...a, mappings: [], entitiesCount: 0 } : a,
        ),
        localMappingTotal: Math.max(0, s.localMappingTotal - removed),
      }
    })
    api.clearAuditMappings(auditId).catch(() => {})
  },

  appendAudit: (record) => {
    const item: AuditRecord = {
      id: uid('aud'),
      time: formatTime(),
      ...record,
    }
    set((s) => ({
      audits: [item, ...s.audits],
      selectedAuditId: item.id,
      localMappingTotal: s.localMappingTotal + item.mappings.length,
    }))
    return item
  },
}))
