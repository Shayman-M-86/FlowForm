import { useEffect, useRef, type DragEvent } from 'react'
import type { SurveyBuilderController } from '../contracts/surfaces'
import { CONTENT_TYPES } from '../model/contentCatalogue'
import { insertContent } from './insertContent'

// The index is a gap in the original list. Moving forward removes one item
// before that gap, whereas inserting or crossing sections does not.
export function destinationIndex(gap: number, source: number) {
  return source >= 0 && source < gap ? gap - 1 : gap
}

export function useDocumentDrag(store: SurveyBuilderController) {
  const cleanup = useRef<() => void>(() => {})
  useEffect(() => () => cleanup.current(), [])

  return function start(event: DragEvent<HTMLDivElement>) {
    const handle = (event.target as Element).closest<HTMLElement>('[draggable="true"]')
    const canvas = event.currentTarget.querySelector<HTMLElement>('[data-canvas]')
    if (!handle || !canvas) return
    const { insert, moveBlock, moveSection } = handle.dataset
    const type = CONTENT_TYPES.find(item => item.id === insert && item.available)
    if (!type && !moveBlock && !moveSection) return
    cleanup.current()
    const sections = store.survey.document.sections
    const nodes = Array.from(canvas.querySelectorAll<HTMLElement>('[data-section]'))
    const source = nodes.findIndex(node => node.dataset.section === moveSection)
    const preview = handle.closest<HTMLElement>('[data-block], header') ?? handle
    event.dataTransfer.effectAllowed = type ? 'copy' : 'move'
    event.dataTransfer.setData('text/plain', '')
    event.dataTransfer.setDragImage(preview, 15, 15)

    const line = document.createElement('div')
    line.hidden = true
    line.className = 'ff-drop-line'
    document.body.append(line)
    let frame = 0
    let y = 0
    let target: HTMLElement | undefined
    let commit: (() => void) | undefined

    function clear() {
      target?.removeAttribute('data-dropping')
      line.hidden = true
      commit = undefined
      cancelAnimationFrame(frame)
    }

    function locate() {
      if (!canvas) return
      clear()
      const bounds = canvas.getBoundingClientRect()
      const speed = Math.max(0, y - bounds.bottom + 48) - Math.max(0, bounds.top + 48 - y)
      if (speed) {
        canvas.scrollTop += speed / 4
        frame = requestAnimationFrame(locate)
      }
      const positions = nodes.map(node => node.getBoundingClientRect())
      const index = positions.findIndex((rect, i) => !positions[i + 1] || y < (rect.bottom + positions[i + 1].top) / 2)
      const section = sections[index]
      if (!section) return
      const rect = positions[index]
      let top: number
      if (moveSection) {
        const after = y > (Math.max(rect.top, bounds.top) + Math.min(rect.bottom, bounds.bottom)) / 2
        const to = destinationIndex(index + Number(after), source)
        if (source === to) return
        top = after ? rect.bottom + 10 : rect.top - 10
        commit = () => {
          store.dispatch({ type: 'section.moveTo', sectionId: sections[source].id, index: to })
          store.selectSection(sections[source].id)
        }
      } else {
        const blocks = Array.from(nodes[index].querySelectorAll('[data-block]'), node => node.getBoundingClientRect())
        const before = blocks.findIndex(box => y < box.top + box.height / 2)
        const gap = before < 0 ? section.blocks.length : before
        const from = section.blocks.findIndex(block => block.id === moveBlock)
        const to = destinationIndex(gap, from)
        if (from === to) return
        top = before >= 0 ? blocks[before].top - 10 : blocks.at(-1)?.bottom ?? rect.bottom - 12
        if (type) commit = () => insertContent(store, section.id, to, type.id)
        else {
          const block = sections.flatMap(item => item.blocks).find(item => item.id === moveBlock)
          if (!block) return
          commit = () => {
            store.dispatch({ type: 'block.moveToSection', blockId: block.id, targetSectionId: section.id, index: to })
            store.selectBlock(section.id, block.id)
          }
        }
      }
      target = nodes[index]
      target.setAttribute('data-dropping', '')
      line.hidden = false
      Object.assign(line.style, { top: Math.max(bounds.top + 3, Math.min(bounds.bottom - 4, top)) + 'px',
        left: rect.left + 12 + 'px', width: rect.width - 24 + 'px' })
    }

    function over(e: globalThis.DragEvent) {
      e.preventDefault()
      if (!canvas?.contains(e.target as Node)) { clear(); return }
      y = e.clientY
      locate()
      if (e.dataTransfer) e.dataTransfer.dropEffect = commit ? (type ? 'copy' : 'move') : 'none'
    }
    function drop(e: globalThis.DragEvent) {
      e.preventDefault()
      if (canvas?.contains(e.target as Node)) commit?.()
      end()
    }
    function end() {
      clear()
      line.remove()
      document.removeEventListener('dragover', over, true)
      document.removeEventListener('drop', drop, true)
      document.removeEventListener('dragend', end, true)
      cleanup.current = () => {}
    }
    cleanup.current = end
    document.addEventListener('dragover', over, true)
    document.addEventListener('drop', drop, true)
    document.addEventListener('dragend', end, true)
  }
}
