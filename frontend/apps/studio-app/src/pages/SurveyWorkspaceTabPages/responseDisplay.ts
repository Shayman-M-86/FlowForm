import type { components } from '@/api/generated/schema'

export const labels = { completed: 'Completed', in_progress: 'In progress', abandoned: 'Abandoned' }
export function dateTime(value: string) {
  return new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

type Field = components['schemas']['SurveyField']
export type Answer = { field_key: number; state: string; answer_value?: unknown }

export function present(value: unknown, interaction?: Field['interaction']) {
  if (interaction && 'options' in interaction) {
    return (Array.isArray(value) ? value : [value]).map(key =>
      interaction.options.find(option => option.key === key)?.label ?? String(key),
    ).join(', ')
  }
  if (interaction?.kind === 'matching' && value && typeof value === 'object' && 'pairs' in value && Array.isArray(value.pairs)) {
    return value.pairs.map(pair => {
      const prompt = interaction.prompts.find(p => p.key === pair.prompt_key)
      const match = interaction.matches.find(m => m.key === pair.match_key)
      return (prompt?.label ?? pair.prompt_key) + ' → ' + (match?.label ?? pair.match_key)
    }).join('\n')
  }
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

