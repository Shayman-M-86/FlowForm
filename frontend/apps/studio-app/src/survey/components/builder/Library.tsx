import { useState } from 'react'
import { ListTree, Plus, Search } from 'lucide-react'
import type { SurveyBuilderController } from '../../contracts/surfaces'
import { CONTENT_GROUPS, searchContent } from '../../model/contentCatalogue'
import { insertContent } from '../../builder/insertContent'
import { Outline } from './Outline'
import { cx, inputClass } from '../shared/utils'

export function Library({ store, onNavigate }: { store: SurveyBuilderController; onNavigate?: () => void }) {
  const [insert, setInsert] = useState(() => store.survey.document.sections.every(section => !section.blocks.length))
  const [query, setQuery] = useState('')
  const matches = searchContent(query).filter(type => type.available)
  const sections = store.survey.document.sections
  const section = sections.find(item => item.id === store.selection.sectionId) ?? sections.at(-1)
  const selected = section?.blocks.findIndex(block => block.id === store.selection.blockId) ?? -1

  return (
    <div className="flex h-full flex-col bg-sidebar">
      <div className="mx-2 mb-2 flex rounded-lg border bg-background p-1">
        {(['Outline', 'Insert'] as const).map(label => {
          const active = insert === (label === 'Insert')
          const Icon = label === 'Insert' ? Plus : ListTree
          return <button key={label} aria-pressed={active} onClick={() => setInsert(label === 'Insert')}
            className={cx('flex flex-1 items-center justify-center gap-1.5 rounded-md py-1.5 text-ui-sm font-medium',
              active ? 'bg-card text-primary-saturated shadow-sm' : 'text-muted-foreground hover:text-foreground')}>
            <Icon size={15} />{label}
          </button>
        })}
      </div>
      {!insert ? <div className="min-h-0 flex-1"><Outline store={store} onNavigate={onNavigate} /></div> : (
        <div className="ff-scroll min-h-0 flex-1 overflow-y-auto px-2 pb-4">
          <label className="relative block">
            <Search className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-muted-foreground" size={15} />
            <input type="search" aria-label="Search content" placeholder="Search content" value={query}
              onChange={event => setQuery(event.target.value)} className={cx(inputClass, 'pl-8!')} />
          </label>
          <p className="mt-2 text-caption text-muted-foreground">
            {onNavigate ? 'Tap' : 'Drag to the canvas or click'} to add {selected >= 0 ? 'after the selected item' : 'to the end of the section'}.
          </p>
          {!matches.length && <p className="mt-4 text-ui-sm">No matching content</p>}
          {CONTENT_GROUPS.map(group => {
            const items = matches.filter(item => item.group === group)
            return items.length > 0 && <div key={group} className="mt-4">
              <h3 className="mb-2 ff-type-overline text-muted-foreground">{group}</h3>
              <div className="grid grid-cols-2 gap-1.5">
                {items.map(({ id, label, icon: Icon, description }) => (
                  <button key={id} title={description} draggable={!onNavigate} data-insert={id}
                    className="flex min-h-17 cursor-grab flex-col items-center justify-center gap-1.5 rounded-lg border bg-card px-1 py-2 text-caption font-medium hover:border-primary hover:bg-primary-muted active:cursor-grabbing"
                    onClick={() => {
                      if (!section) return
                      insertContent(store, section.id, selected < 0 ? section.blocks.length : selected + 1, id)
                      onNavigate?.()
                    }}>
                    <Icon size={19} className="text-primary-saturated" />{label}
                    {id === 'image' && <span className="text-ui-xs text-muted-foreground">Preview only</span>}
                  </button>
                ))}
              </div>
            </div>
          })}
        </div>
      )}
    </div>
  )
}
