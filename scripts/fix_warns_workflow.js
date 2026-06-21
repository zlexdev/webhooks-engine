export const meta = {
  name: 'fix-warns',
  description: 'Auto-fix ruff/mypy warnings: deterministic L0/L1, then per-file AI fixes routed Haiku/Sonnet, loop until clean',
  whenToUse: 'When a project has many lint/type warnings left after ruff --fix and you want them cleared at scale with minimal tokens.',
  phases: [
    { title: 'L0/L1', detail: 'ruff --fix + ruff format + libcst transforms (no AI)' },
    { title: 'Discover', detail: 'mypy --strict → grouped issues per file (deterministic parse)' },
    { title: 'Fix', detail: 'one agent per file, Haiku for trivial / Sonnet for semantic' },
    { title: 'Verify', detail: 'rerun mypy + ruff, report remaining' },
  ],
}

// Where the deterministic helpers live. Default: copied into the project's
// scripts/ (per SKILL.md §7). Override via args.scriptsDir.
const SCRIPTS = (args && args.scriptsDir) || 'scripts'
const MAX_ROUNDS = (args && args.maxRounds) || 3

const DISCOVER_SCHEMA = {
  type: 'object',
  required: ['files'],
  properties: {
    files: {
      type: 'array',
      items: {
        type: 'object',
        required: ['path', 'tier', 'issues'],
        properties: {
          path: { type: 'string' },
          tier: { type: 'string', enum: ['trivial', 'semantic'] },
          issues: {
            type: 'array',
            items: {
              type: 'object',
              required: ['line', 'code', 'msg'],
              properties: {
                line: { type: 'integer' },
                code: { type: 'string' },
                msg: { type: 'string' },
              },
            },
          },
        },
      },
    },
  },
}

const FIX_SCHEMA = {
  type: 'object',
  required: ['path', 'fixed', 'remaining', 'edits'],
  properties: {
    path: { type: 'string' },
    fixed: { type: 'integer' },
    remaining: { type: 'integer' },
    edits: {
      type: 'array',
      items: {
        type: 'object',
        required: ['old', 'new'],
        properties: { old: { type: 'string' }, new: { type: 'string' } },
      },
    },
  },
}

const VERIFY_SCHEMA = {
  type: 'object',
  required: ['clean', 'mypy_remaining', 'ruff_remaining'],
  properties: {
    clean: { type: 'boolean' },
    mypy_remaining: { type: 'integer' },
    ruff_remaining: { type: 'integer' },
  },
}

const discoverPrompt = (round) => `Round ${round} of warning discovery.
Run exactly: \`python ${SCRIPTS}/fix_warns_pipeline.py parse . --json\`
It prints one JSON object: { "<file>": { "tier": "...", "issues": [...] }, ... } (or {} when clean).
Reshape it into { files: [ { path, tier, issues } ] } — one array entry per file key.
If the command prints {} or nothing, return { files: [] }. Do NOT edit any file in this step.`

const fixPrompt = (f) => `Fix the type/lint warnings in ONE file: ${f.path}
Issues (${f.issues.length}), already classified tier=${f.tier}:
${f.issues.map((i) => `  L${i.line} [${i.code}] ${i.msg}`).join('\n')}

Rules:
- Fix EACH issue at its source. Quality/types only — never change behavior, never refactor working logic.
- No blanket \`# type: ignore\` / \`# noqa\` unless the rule is a genuine false positive; then add a one-line justification.
- Apply every fix to the file with the Edit tool now.
- Return { path, fixed: <count applied>, remaining: <issues you could NOT safely fix>, edits: [{old, new}] }
  where edits mirror the exact Edit operations (for audit). No prose.`

phase('L0/L1')
await agent(
  `Run deterministic cleanup, report counts only (no edits beyond these commands):
1. \`ruff check --fix --unsafe-fixes . ; ruff format .\`
2. \`python ${SCRIPTS}/fix_warns.py .\`  (libcst transforms; skip if the file is absent)
Then report how many ruff fixes and how many files the transforms rewrote.`,
  { model: 'haiku', label: 'l0+l1', phase: 'L0/L1' },
)

const fixedAll = []
let round = 0
let lastFiles = 0
while (round < MAX_ROUNDS) {
  round++
  const disc = await agent(discoverPrompt(round), {
    schema: DISCOVER_SCHEMA,
    model: 'haiku',
    label: `discover r${round}`,
    phase: 'Discover',
  })
  const files = (disc && disc.files) || []
  if (files.length === 0) {
    log(`round ${round}: clean — no issues left`)
    break
  }
  lastFiles = files.length
  const nTrivial = files.filter((f) => f.tier === 'trivial').length
  log(`round ${round}: ${files.length} file(s) — ${nTrivial} trivial→Haiku, ${files.length - nTrivial} semantic→Sonnet`)

  const results = await parallel(
    files.map((f) => () =>
      agent(fixPrompt(f), {
        schema: FIX_SCHEMA,
        model: f.tier === 'semantic' ? 'sonnet' : 'haiku',
        label: `fix ${f.path}`,
        phase: 'Fix',
      }),
    ),
  )
  fixedAll.push(...results.filter(Boolean))
}

phase('Verify')
const verify = await agent(
  `Run \`mypy --strict .\` and \`ruff check .\`. Count remaining errors in each.
Return { clean: <both zero>, mypy_remaining, ruff_remaining }.`,
  { schema: VERIFY_SCHEMA, model: 'haiku', label: 'verify', phase: 'Verify' },
)

return {
  rounds: round,
  files_touched: fixedAll.length,
  total_fixes: fixedAll.reduce((n, r) => n + (r.fixed || 0), 0),
  unresolved_files: verify && verify.clean ? 0 : lastFiles,
  verify,
  per_file: fixedAll.map((r) => ({ path: r.path, fixed: r.fixed, remaining: r.remaining })),
}
