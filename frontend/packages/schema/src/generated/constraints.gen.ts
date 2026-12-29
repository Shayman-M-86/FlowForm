// This file is auto-generated — do not edit manually

// ──────────────────────────────────────────────────────────────────────────
// Subtypes
// ──────────────────────────────────────────────────────────────────────────

export const HeadingContentConstraints = {
  text: { minLength: 1, maxLength: 10000 },
} as const;

export const HeadingBlockConstraints = {
  id: { minLength: 1, maxLength: 128 },
} as const;

export const TextContentConstraints = {
  text: { minLength: 1, maxLength: 10000 },
} as const;

export const ParagraphBlockConstraints = {
  id: { minLength: 1, maxLength: 128 },
} as const;

export const NoticeContentConstraints = {
  text: { minLength: 1, maxLength: 10000 },
  title: { minLength: 1, maxLength: 200 },
} as const;

export const NoticeBlockConstraints = {
  id: { minLength: 1, maxLength: 128 },
} as const;

export const DividerBlockConstraints = {
  id: { minLength: 1, maxLength: 128 },
} as const;

export const ValueComparisonConstraints = {
  fieldKey: { minimum: 1, maximum: 65535 },
} as const;

export const OrderedComparisonConstraints = {
  fieldKey: { minimum: 1, maximum: 65535 },
} as const;

export const ContainsComparisonConstraints = {
  fieldKey: { minimum: 1, maximum: 65535 },
} as const;

export const AnsweredConditionConstraints = {
  fieldKey: { minimum: 1, maximum: 65535 },
} as const;

export const AnyConditionConstraints = {
  any: { minItems: 1, maxItems: 100 },
} as const;

export const AllConditionConstraints = {
  all: { minItems: 1, maxItems: 100 },
} as const;

export const ChoiceOptionConstraints = {
  id: { minLength: 1, maxLength: 128 },
  key: { maximum: 255 },
  label: { minLength: 1, maxLength: 1000 },
} as const;

export const SingleChoiceInteractionConstraints = {
  options: { maxItems: 100 },
} as const;

export const MultipleChoiceInteractionConstraints = {
  options: { maxItems: 100 },
} as const;

export const MatchingMatchConstraints = {
  id: { minLength: 1, maxLength: 128 },
  key: { maximum: 255 },
  label: { minLength: 1, maxLength: 1000 },
} as const;

export const MatchingPromptConstraints = {
  id: { minLength: 1, maxLength: 128 },
  key: { maximum: 255 },
  label: { minLength: 1, maxLength: 1000 },
} as const;

export const MatchingInteractionConstraints = {
  matches: { maxItems: 100 },
  prompts: { maxItems: 100 },
} as const;

export const SurveyFieldConstraints = {
  id: { minLength: 1, maxLength: 128 },
  key: { minimum: 1, maximum: 65535 },
  prompt: { minLength: 1, maxLength: 1000 },
} as const;

export const InputBlockConstraints = {
  id: { minLength: 1, maxLength: 128 },
} as const;

export const SurveySectionConstraints = {
  blocks: { maxItems: 1000 },
  id: { minLength: 1, maxLength: 128 },
  title: { minLength: 1, maxLength: 200 },
} as const;

export const WorkflowRuleConstraints = {
  id: { minLength: 1, maxLength: 128 },
  outcome: { minLength: 1, maxLength: 128 },
} as const;

export const SurveyWorkflowConstraints = {
  rules: { maxItems: 100 },
} as const;

export const SurveyContentConstraints = {
  sections: { maxItems: 100 },
  title: { minLength: 1, maxLength: 255 },
} as const;

export const BooleanAnswerConstraints = {
  field_key: { minimum: 1, maximum: 65535 },
} as const;

export const ChoiceAnswerConstraints = {
  answer_value: { maximum: 255 },
  field_key: { minimum: 1, maximum: 65535 },
} as const;

export const ChoiceSetAnswerConstraints = {
  answer_value: { maxItems: 100 },
  field_key: { minimum: 1, maximum: 65535 },
} as const;

export const ClearedAnswerConstraints = {
  field_key: { minimum: 1, maximum: 65535 },
} as const;

export const DateAnswerConstraints = {
  field_key: { minimum: 1, maximum: 65535 },
} as const;

export const IntegerAnswerConstraints = {
  answer_value: { minimum: -9007199254740991, maximum: 9007199254740991 },
  field_key: { minimum: 1, maximum: 65535 },
} as const;

export const MatchingPairConstraints = {
  match_key: { maximum: 255 },
  prompt_key: { maximum: 255 },
} as const;

export const MatchingValueConstraints = {
  pairs: { maxItems: 100 },
} as const;

export const MatchingAnswerConstraints = {
  field_key: { minimum: 1, maximum: 65535 },
} as const;

export const NumberAnswerConstraints = {
  field_key: { minimum: 1, maximum: 65535 },
} as const;

export const PublicSurveyConstraints = {
  public_slug: { minLength: 1, maxLength: 100 },
  title: { minLength: 1, maxLength: 255 },
} as const;

export const RespondentSurveyConstraints = {
  title: { minLength: 1, maxLength: 255 },
} as const;

export const StringAnswerConstraints = {
  answer_value: { maxLength: 10000 },
  field_key: { minimum: 1, maximum: 65535 },
} as const;

export const SubmissionSessionSummaryConstraints = {
  completion_revision: { pattern: /^[1-9][0-9]{0,18}$/ },
} as const;

export const SubmissionSnapshotConstraints = {
  answers: { maxItems: 1000 },
} as const;

// ──────────────────────────────────────────────────────────────────────────
// Requests
// ──────────────────────────────────────────────────────────────────────────

export const AIImportRequestConstraints = {
  prompt: { minLength: 1, maxLength: 4000 },
} as const;

export const ChangeEmailRequestConstraints = {
  email: { maxLength: 255 },
} as const;

export const ChangeUsernameRequestConstraints = {
  username: { minLength: 1, maxLength: 128 },
} as const;

export const CompleteSessionRequestConstraints = {
  completion_token: { minLength: 43, maxLength: 43 },
} as const;

export const CreateLinkRequestConstraints = {
  name: { minLength: 1, maxLength: 100 },
} as const;

export const CreateParticipantRequestConstraints = {
  email: { maxLength: 255 },
} as const;

export const CreateProjectRequestConstraints = {
  name: { minLength: 1, maxLength: 100 },
  slug: { minLength: 1, maxLength: 100 },
} as const;

export const CreateRoleRequestConstraints = {
  name: { minLength: 1, maxLength: 100 },
} as const;

export const CreateSurveyRequestConstraints = {
  title: { minLength: 1, maxLength: 255 },
} as const;

export const CreateSurveyRoleRequestConstraints = {
  name: { minLength: 1, maxLength: 100 },
} as const;

export const ResolvePublicSurveyRequestConstraints = {
  public_slug: { minLength: 1, maxLength: 100 },
} as const;

export const SaveSnapshotRequestConstraints = {
  answers: { maxItems: 1000 },
  revision: { pattern: /^[1-9][0-9]{0,18}$/ },
} as const;

export const SendInvitationRequestConstraints = {
  email: { maxLength: 255 },
} as const;

// ──────────────────────────────────────────────────────────────────────────
// Responses
// ──────────────────────────────────────────────────────────────────────────

export const CompleteSessionResponseConstraints = {
  revision: { pattern: /^[1-9][0-9]{0,18}$/ },
} as const;

export const InvitationPreviewResponseConstraints = {
  email: { maxLength: 255 },
  project_name: { minLength: 1, maxLength: 100 },
} as const;

export const InvitationResponseConstraints = {
  email: { maxLength: 255 },
} as const;

export const LinkResponseConstraints = {
  name: { minLength: 1, maxLength: 100 },
} as const;

export const MemberResponseConstraints = {
  email: { maxLength: 255 },
} as const;

export const MyInvitationResponseConstraints = {
  project_name: { minLength: 1, maxLength: 100 },
} as const;

export const ParticipantResponseConstraints = {
  subject_code: { minLength: 1, maxLength: 100 },
} as const;

export const ProfileResponseConstraints = {
  email: { maxLength: 255 },
} as const;

export const ProjectResponseConstraints = {
  name: { minLength: 1, maxLength: 100 },
  slug: { minLength: 1, maxLength: 100 },
} as const;

export const RoleResponseConstraints = {
  name: { minLength: 1, maxLength: 100 },
} as const;

export const SavedSnapshotResponseConstraints = {
  revision: { pattern: /^[1-9][0-9]{0,18}$/ },
} as const;

export const SubjectResponseConstraints = {
  subject_code: { minLength: 1, maxLength: 100 },
} as const;

export const SubmissionResponseConstraints = {
  revision: { pattern: /^[1-9][0-9]{0,18}$/ },
} as const;

export const SurveyMemberResponseConstraints = {
  email: { maxLength: 255 },
} as const;

export const SurveyResponseConstraints = {
  title: { minLength: 1, maxLength: 255 },
} as const;

export const SurveyRoleResponseConstraints = {
  name: { minLength: 1, maxLength: 100 },
} as const;
