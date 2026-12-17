export interface DesignDecision {
  decision_id: string;
  category: string;
  applies_to: string[];
  question: string;
  resolution: string;
  value: unknown;
  source: string;
  confidence: string;
  overridable: boolean;
  override_reason: string;
  decided_by: string;
  overridden: boolean;
  original_value: unknown;
}

export interface UnresolvedDisambiguation {
  category: string;
  applies_to: string[];
  rule: string;
  detail: string;
}

export interface DisambiguationView {
  decisions: DesignDecision[];
  unresolved: UnresolvedDisambiguation[];
  summary: { decisions: number; unresolved: number; categories: string[] };
}

function recordOf(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function textOf(value: unknown): string {
  return typeof value === 'string' ? value : value == null ? '' : String(value);
}

function listOf(value: unknown): string[] {
  return Array.isArray(value) ? value.map((item) => textOf(item)).filter(Boolean) : [];
}

function decisionOf(value: unknown): DesignDecision | null {
  const item = recordOf(value);
  const decisionId = textOf(item?.decision_id);
  if (!item || !decisionId) return null;
  return {
    decision_id: decisionId,
    category: textOf(item.category),
    applies_to: listOf(item.applies_to),
    question: textOf(item.question),
    resolution: textOf(item.resolution),
    value: item.value,
    source: textOf(item.source),
    confidence: textOf(item.confidence),
    overridable: Boolean(item.overridable),
    override_reason: textOf(item.override_reason),
    decided_by: textOf(item.decided_by),
    overridden: Boolean(item.overridden),
    original_value: item.original_value,
  };
}

function unresolvedOf(value: unknown): UnresolvedDisambiguation | null {
  const item = recordOf(value);
  if (!item) return null;
  return {
    category: textOf(item.category),
    applies_to: listOf(item.applies_to),
    rule: textOf(item.rule),
    detail: textOf(item.detail),
  };
}

export function readDisambiguation(
  designSpec: Record<string, unknown> | null | undefined,
): DisambiguationView {
  const decisions = (Array.isArray(designSpec?.design_decisions) ? designSpec.design_decisions : [])
    .map(decisionOf)
    .filter((item): item is DesignDecision => item !== null);
  const disambiguation = recordOf(designSpec?.disambiguation);
  const unresolved = (Array.isArray(disambiguation?.unresolved) ? disambiguation.unresolved : [])
    .map(unresolvedOf)
    .filter((item): item is UnresolvedDisambiguation => item !== null);
  return {
    decisions,
    unresolved,
    summary: {
      decisions: decisions.length,
      unresolved: unresolved.length,
      categories: Array.from(new Set(decisions.map((item) => item.category).filter(Boolean))),
    },
  };
}

export function formatDecisionValue(value: unknown): string {
  if (value === null || value === undefined) return '未记录';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value, null, 2) ?? String(value);
  } catch {
    return String(value);
  }
}
