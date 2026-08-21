# EvidenceGuard Graceful Degradation Design

## Goal

Keep strict evidence grounding while allowing an Insight research run to finish when an individual paragraph cannot produce a grounded summary. Temporarily skip sentiment analysis by default through a reversible configuration switch.

## Required Behavior

### EvidenceGuard failures

- `EvidenceGuard` continues to reject unsupported LLM output. Rejected text must never be written into paragraph state or the final report.
- Only `EvidenceGuardError` is handled as a recoverable paragraph outcome. Database, network, configuration, LLM transport, serialization, and file-write errors retain their current failure behavior.
- When a first summary is rejected, the paragraph is marked `evidence_insufficient`, its display content becomes the exact system-generated notice `证据不足，未生成结论。`, and processing continues with the next paragraph.
- A paragraph without a grounded initial summary skips reflection because reflection requires a valid prior summary.
- When a reflection summary is rejected, the previous grounded summary remains in use. If no grounded previous summary exists, the paragraph is marked `evidence_insufficient`.
- EvidenceGuard degradation is logged as a warning and emitted as non-fatal progress state. It must not be logged as an unhandled exception or shown as the run-level error.

### Final report

- Paragraph state explicitly distinguishes `grounded` from `evidence_insufficient`; the formatter must not infer status from arbitrary text.
- Grounded paragraphs continue through the existing evidence filtering, citation validation, and evidence-source appendix generation.
- Only a paragraph explicitly marked `evidence_insufficient` may bypass factual-text grounding, and only for the exact fixed notice `证据不足，未生成结论。`.
- Any other uncited or unsupported paragraph content still raises `EvidenceGuardError`.
- A report containing both grounded and evidence-insufficient paragraphs is valid and can be saved normally.

## State Model

Add a persisted summary status to `Research` with a small closed set of values:

- `pending`: no summary outcome yet.
- `grounded`: `latest_summary` passed EvidenceGuard.
- `evidence_insufficient`: no grounded summary is available; `latest_summary` contains only the fixed system notice.

The field is included in state serialization and restored with a backward-compatible default for older state files.

## Sentiment Analysis Switch

- `ENABLE_SENTIMENT_ANALYSIS` remains the single Insight-level feature switch and defaults to `False`.
- When the switch is false, automatic sentiment analysis and the explicit `analyze_sentiment` tool path both return without initializing or invoking the sentiment model.
- When the switch is true, existing behavior is restored. Per-search opt-out remains supported, but a per-search `True` value cannot override a globally disabled feature.
- Disabling sentiment analysis must not alter search results, evidence binding, summaries, or report formatting.

## Data Flow

1. Search results are stored in `search_history` as before.
2. The summary node generates candidate text and applies EvidenceGuard.
3. On success, the paragraph stores the grounded text and status `grounded`.
4. On `EvidenceGuardError`, orchestration stores the fixed notice and status `evidence_insufficient`, emits a warning, and continues.
5. Final formatting branches on the explicit status: grounded content is validated normally; evidence-insufficient content is accepted only when it exactly matches the fixed notice.
6. The mixed report is formatted and saved through the existing report path.

## Testing

- A first-summary EvidenceGuard rejection becomes `evidence_insufficient` and does not escape the paragraph workflow.
- The rejected LLM text is not stored.
- Reflection is skipped for an evidence-insufficient paragraph.
- A non-EvidenceGuard exception still propagates.
- A rejected reflection preserves the previous grounded summary.
- Final formatting accepts the exact fixed notice only with explicit `evidence_insufficient` status.
- Final formatting rejects arbitrary uncited content even if it resembles an insufficiency notice.
- A mixed grounded/insufficient report completes and preserves citations for grounded sections.
- Sentiment model initialization is not called when the global switch is false.
- Setting the switch true restores automatic sentiment behavior.
- State serialization round-trips the new summary status and loads older state without it.

## Non-Goals

- Relaxing EvidenceGuard citation or numeric-fact checks.
- Publishing rejected LLM output as a fallback.
- Suppressing unrelated runtime failures.
- Removing the sentiment analyzer implementation.
