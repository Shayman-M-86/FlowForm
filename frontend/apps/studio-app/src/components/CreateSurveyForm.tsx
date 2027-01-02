import { useEffect, useState } from 'react'
import { Controller, useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { Button, Input, LargeInput } from '@flowform/ui'
import { useRenderDebug } from '@/debug/useRenderDebug'
import { SurveyAccessModeSelector } from '@/components/SurveyAccess'
import { SURVEY_ACCESS_MODE_IDS } from '@/lib/surveyAccessDesign'
import { nextDefaultSurveyName, toUrlSafeName } from '@/lib/surveyNames'

const createSurveySchema = z.object({
  title: z.string().min(1, 'Name is required').max(100),
  slug: z.string(),
  description: z.string().max(500).optional(),
  accessMode: z.enum(SURVEY_ACCESS_MODE_IDS),
}).refine(
  ({ accessMode, slug }) => accessMode !== 'public' || (slug.length <= 100 && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug)),
  { path: ['slug'], message: 'Use up to 100 lowercase letters, numbers and single hyphens.' },
)

export type CreateSurveyFields = z.infer<typeof createSurveySchema>

interface CreateSurveyFormProps {
  onSubmit: (data: CreateSurveyFields) => void
  /** Surveys already in the project, used to pick an unused default name. */
  existingSurveys?: Array<{ title: string; public_slug?: string | null }>
}

export function CreateSurveyForm({ onSubmit, existingSurveys = [] }: CreateSurveyFormProps) {
  useRenderDebug('CreateSurveyForm', { onSubmit })
  const [slugEdited, setSlugEdited] = useState(false)
  const {
    register,
    handleSubmit,
    setValue,
    watch,
    control,
    formState: { errors, isSubmitting },
  } = useForm<CreateSurveyFields>({
    resolver: zodResolver(createSurveySchema),
    mode: 'onTouched',
    defaultValues: { slug: '', title: nextDefaultSurveyName(existingSurveys), accessMode: 'link_only' },
  })

  const title = watch('title')
  const slug = watch('slug')
  const slugInput = register('slug')

  useEffect(() => {
    if (slugEdited) return
    setValue('slug', toUrlSafeName(title ?? ''), {
      shouldDirty: true,
      shouldValidate: Boolean(title),
    })
  }, [title, setValue, slugEdited])

  return (
    <form onSubmit={handleSubmit(onSubmit)} className="flex flex-col gap-4">
      <Input
        label="Name"
        placeholder="My survey"
        error={errors.title?.message}
        {...register('title')}
      />
      <LargeInput
        label="Description"
        error={errors.description?.message}
        autoGrow
        {...register('description')}
      />
      <Controller
        control={control}
        name="accessMode"
        render={({ field }) => (
          <SurveyAccessModeSelector
            value={field.value}
            onChange={field.onChange}
            compact
          />
        )}
      />
      {watch('accessMode') === 'public' && (
        <Input
          label="Public URL slug"
          placeholder="my-survey"
          hint="Used in the discoverable public URL. Use lowercase letters, numbers, and hyphens."
          error={errors.slug?.message}
          {...slugInput}
          value={slug ?? ''}
          onChange={(event) => {
            setSlugEdited(true)
            slugInput.onChange(event)
          }}
        />
      )}
      <div>
        <Button variant="primary" disabled={isSubmitting}>
          {isSubmitting ? 'Creating…' : 'Create survey'}
        </Button>
      </div>
    </form>
  )
}
