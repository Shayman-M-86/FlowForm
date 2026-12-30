---
title: "FlowForm — Architecture-Aware Code Quality Analysis"
aliases: ["FlowForm — Architecture-Aware Code Quality Analysis"]
document_type: reference
status: draft
authority: working
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: []
change_triggers: []
related_docs: ["Engineering ideas"]
---

# FlowForm — Architecture-Aware Code Quality Analysis

> Historical design notes. Use the [FlowCheck guide](../../../tools/flowcheck/README.md) for supported rules, providers and commands.

## 1. Objective

Develop a deterministic static analysis tool that identifies the underlying causes of poor engineering quality within the FlowForm codebase.

Functionally correct code is not necessarily well-engineered code. Implementations can satisfy functional requirements while introducing unnecessary abstraction, redundant operations, architectural inconsistencies and execution overhead.

The objective is to detect and resolve these root causes rather than simply measure or address their resulting symptoms.

The tool should operate independently of AI, similarly to a linter or type checker. Both developers and coding agents should be able to use its diagnostics to improve implementations.

## 2. Scope

**This is a FlowForm-specific engineering tool, not a general-purpose static analysis framework.**

The implementation should take advantage of existing knowledge about FlowForm's architecture, frameworks, dependencies, conventions and application-specific guarantees.

- Encode FlowForm-specific knowledge directly where appropriate.
- Reuse existing analysis libraries and tools.
- Avoid generic configuration languages, plugin systems and unnecessary abstractions.
- Only introduce shared analysis infrastructure where it provides demonstrable value.
- Focus exclusively on static analysis. Runtime observation and profiling are outside the current scope.

The engineering methodology may eventually be reusable across other projects, but the implementation does not need to be codebase-agnostic.

## 3. Root causes

| ID | Root cause | Description |
|---|---|---|
| R1 | Excessive abstraction | Introducing unnecessary layers, wrappers, delegation and indirection. |
| R2 | Incorrect dependency management | Constructing, managing or propagating dependencies at inappropriate stages of the application lifecycle. |
| R3 | Incorrect responsibility placement | Implementing functionality outside its designated architectural boundary or domain. |
| R4 | Hidden business operations | Obscuring meaningful business decisions, database operations or external interactions behind unrelated abstractions. |
| R5 | Incorrect management of guarantees | Failing to establish, preserve or recognise guarantees about data and application state. |
| R6 | Redundant operations | Repeating work or retrieving information that is already available and remains valid. |
| R7 | Unnecessary data manipulation | Transforming, copying or reconstructing data without a meaningful functional requirement. |
| R8 | Unnecessary implementation | Introducing code, defensive branches or abstractions that do not contribute to an actual requirement. |
| R9 | Inefficient execution design | Organising necessary operations in an unnecessarily expensive manner. |

These root causes contribute to cognitive complexity, implementation bloat, poor execution-flow visibility, excessive coupling, architectural inconsistency, reduced performance, maintainability problems and reduced reliability.

## 4. Proposed solution

Create a unified analysis tool that combines existing static analysis technologies with custom FlowForm-specific detection rules.

The system should understand:

- Code structure, symbols, types and dependencies.
- Function calls, delegation and meaningful operations.
- Architectural domains, ownership and responsibilities.
- Dependency construction and application lifecycle.
- Established semantic guarantees and their validity.
- Data propagation, transformations and repeated operations.

This information should be used to identify specific engineering problems and associate them with the relevant root causes.

For example, if a service repeats validation already performed at an API boundary, the analyser should identify incorrect management of guarantees (R5), rather than merely report increased cognitive complexity.

## 5. Technology selection

Existing tools should have distinct responsibilities to minimise overlapping analysis and unnecessary dependencies.

| Technology | Designated responsibility |
|---|---|
| Astroid | AST analysis, symbol resolution and value inference. |
| Grimp | Module dependency graphs and import relationships. |
| Pyrefly | Standalone type checking; inferred types for the analyser (type server); unreachable code and redundant casts and conversions. |
| Pyright | Inside the analyser only: the redundancy checks Pyrefly has no equivalent for (redundant `isinstance`, always-decided comparisons and `in` tests). |
| Ruff | Conventional linting, security rules and unnecessary language constructs. |
| Complexipy | Cognitive complexity measurements and regression analysis. |
| NetworkX | Call, reachability and import graph queries for the analyser. |
| Custom FlowForm analyser | Application-specific semantic, architectural and operational analysis. |

Astroid and Grimp form the programmatically accessible analysis foundation. Ruff and Pyrefly run as independent tools; the analyser consumes only an explicit allowlist of their diagnostics (and Pyright's), each mapped to a root cause. Vulture is an occasional manual check for unused code, outside the analyser.

Do not duplicate existing capabilities unless there is a demonstrated limitation.

## 6. Root cause detection strategy

| Root cause | Supporting tools | Custom detection requirements |
|---|---|---|
| R1 | Astroid, Grimp | Delegation depth, pass-through functions and unnecessary abstraction. |
| R2 | Astroid, Grimp | Dependency construction, propagation and lifecycle violations. |
| R3 | Grimp, Astroid | Architectural ownership and responsibility violations. |
| R4 | Astroid | Tracking meaningful operations through function calls. |
| R5 | Pyright, Astroid | Semantic guarantee establishment, propagation and invalidation. |
| R6 | Astroid | Repeated operations and retrieval of previously available information. |
| R7 | Ruff, Astroid | Unnecessary transformations, copies and conversions. |
| R8 | Ruff, Pyright, Astroid | Unnecessary application-specific functionality and defensive logic. |
| R9 | Astroid | Operation dependencies, sequencing and potential consolidation. |

Complexipy provides supplementary measurements of complexity rather than directly identifying its underlying causes.

## 7. Custom analysis capabilities

### Architectural analysis

Understand FlowForm's designated component responsibilities, dependency boundaries, feature ownership and lifecycle conventions.

### Call and operation analysis

Identify relationships between functions and track meaningful operations, including database queries, external interactions, validation and business decisions.

### Semantic guarantee analysis

Track guarantees established by application components and determine whether downstream operations unnecessarily repeat checks or incorrectly assume guarantees exist.

For example, recognise the guarantees established by a verified JWT or validated DTO, including their scope, validity and limitations.

### Data-flow analysis

Track how information moves through the application to identify repeated retrieval, unnecessary transformations and redundant operations.

### Root cause detection rules

Apply FlowForm-specific engineering knowledge to the available analysis information and produce actionable diagnostics.

Astroid provides inference capabilities but does not supply a complete interprocedural data-flow or semantic analysis engine. Implement additional analysis only where required by specific detection rules.

## 8. Diagnostic output and agent interaction

The tool should behave similarly to Ruff or Pyright, with specific diagnostics as the primary output and numerical metrics as supplementary feedback.

### Diagnostic structure

The tool should provide unified, machine-readable and human-readable diagnostics.

Each finding should contain:

- Rule identifier and associated root cause.
- Source location.
- Detected problem.
- Supporting evidence.
- Severity and confidence.
- Suggested corrective action.

Distinguish confirmed violations from suspected inefficiencies. Static analysis cannot always establish whether an operation or abstraction is genuinely unnecessary.

### Example diagnostics

| Rule | Severity | Location | Finding |
|---|---|---|---|
| FF-R3-001 | Error | surveys/service.py:42 | Authorisation performed outside its designated architectural boundary. |
| FF-R5-002 | Warning | surveys/repository.py:67 | Potentially redundant validation of a previously verified permission grant. |
| FF-R6-001 | Warning | surveys/service.py:89 | Potentially redundant database retrieval. |

### Git-aware analysis

Git awareness should be a core feature of the tool.

The analyser should support:

- Full codebase analysis.
- Analysis of staged, unstaged and relevant untracked changes.
- Comparison against a specified branch or commit.
- Identification of newly introduced, resolved and existing findings.
- Analysis of affected dependencies outside directly modified files.
- Comparison of engineering metrics before and after implementation.

Git changes should determine the focus of the analysis, not restrict the analyser's understanding of the surrounding codebase.

### CLI interface

Developers and coding agents should interact with the tool through a standard CLI.

Proposed commands:

| Command | Behaviour |
|---|---|
| `flowcheck check` | Analyse the entire codebase. |
| `flowcheck diff` | Analyse uncommitted changes against HEAD. |
| `flowcheck diff --base main` | Analyse changes against the specified branch baseline. |
| `flowcheck check --format json` | Return machine-readable diagnostics. |
| `flowcheck diff --format json` | Return machine-readable change diagnostics and metric comparisons. |

The CLI should provide concise, actionable output without requiring the agent to consume unnecessary analysis information.

No MCP server or direct AI integration is required initially.

### Numerical feedback and regression reporting

The tool should provide measurable comparisons against a Git baseline.

Illustrative output:

| Metric | Before | After | Change |
|---|---:|---:|---:|
| Cognitive complexity | 42 | 28 | -14 |
| Redundant operations detected | 6 | 2 | -4 |
| Architectural violations | 3 | 0 | -3 |
| Potentially unnecessary abstractions | 4 | 1 | -3 |

Metrics should be scoped to comparable code and affected functionality where appropriate.

Numerical complexity measurements should supplement diagnostics rather than replace them. Avoid a single aggregate quality score. Reducing a metric must not come at the expense of correctness, security or maintainability.

### Severity and enforcement

| Classification | Behaviour |
|---|---|
| Error | Confirmed violation of an enforced engineering rule. |
| Warning | Potential engineering problem requiring investigation. |
| Metric | Quantitative feedback for implementation comparison. |

The CLI should return appropriate exit codes:

- `0` — Analysis completed without blocking violations.
- `1` — Blocking violations detected.
- `2` — Analysis or configuration failure.

In Git-aware analysis, existing violations should be distinguished from newly introduced violations, allowing enforcement against regressions without requiring immediate resolution of unrelated existing problems.

The tool should be suitable for direct developer use, coding agent workflows and automated CI/CD quality checks.

## 9. Future considerations

The codebase structure, dependency information and architectural knowledge collected by this tool could eventually support separate capabilities such as pre-implementation planning and targeted context retrieval.

These are distinct concepts and should not influence the initial implementation beyond sensible reuse of existing analysis infrastructure.

## 10. Engineering principles

The analyser itself must follow the engineering principles it is intended to enforce.

- Prefer simple, application-specific solutions.
- Reuse existing functionality before creating new mechanisms.
- Avoid speculative extensibility and unnecessary infrastructure.
- Introduce complexity only to satisfy demonstrated requirements.
- Prioritise accurate, actionable findings over the number of detectable problems.

## 11. Implementation validation

Once the analysis tooling has been established, refer to the provided violation examples to validate its effectiveness. [Violation examples](flowcheck-violation-examples.md)

Temporarily introduce deliberate violations directly into the existing FlowForm codebase and verify that:

- The expected diagnostics are raised.
- Diagnostics identify the correct root cause and source location.
- Git-aware analysis detects newly introduced violations.
- Correct implementations do not produce false positives.
- Diagnostics disappear when violations are corrected.

Test against FlowForm's actual architecture and implementation patterns rather than relying exclusively on isolated code fixtures.

Refine the detection rules where violations are missed or incorrectly reported. Remove all deliberately introduced violations after validation, preserving unrelated changes.

The objective is to demonstrate that the analyser reliably detects meaningful engineering problems within the actual FlowForm codebase.

**The objective is to detect unnecessary engineering complexity without introducing unnecessary complexity into the detection system itself.**