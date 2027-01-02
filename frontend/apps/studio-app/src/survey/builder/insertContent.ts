import type { SurveyBuilderController } from '../contracts/surfaces'
import { createBlock, type ContentTypeId } from '../model/contentCatalogue'
import type { SectionId } from '../utils/ids'

export function insertContent(store: SurveyBuilderController, sectionId: SectionId, index: number, type: ContentTypeId) {
  const block = createBlock(type)
  if (!block) return
  store.dispatch({ type: 'block.add', sectionId, index, block })
  store.selectBlock(sectionId, block.id)
}
