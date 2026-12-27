// Lint rules for naming and SOLID (.claude/rules/code-rules.md). eslint.config.js spreads them in.
import path from 'node:path'
import tseslint from 'typescript-eslint'

const COMPONENT_FILE = /^[A-Z][A-Za-z0-9]*$/ // HeroScene.tsx
const MODULE_FILE = /^[a-z][A-Za-z0-9]*$/ // sceneTimeline.ts
const SCRIPT_FILE = /^[a-z][a-z0-9]*(-[a-z0-9]+)*$/ // capture-stills.mjs

// ESLint core has no file name rule, so this one is local. No package is necessary.
const fileNameRule = {
  create: (context) => ({
    Program(node) {
      const { name, ext } = path.parse(context.filename)
      const baseName = name.replace(/\.(d|config)$/, '')
      if (ext === '.tsx' && baseName === 'main') return // the Vite entry file
      const allowedPatterns = ext === '.tsx' ? [COMPONENT_FILE] : ext === '.ts' ? [MODULE_FILE, SCRIPT_FILE] : [SCRIPT_FILE]
      if (!allowedPatterns.some((pattern) => pattern.test(baseName))) {
        context.report({ node, message: `File name "${name}${ext}" does not follow the naming rule.` })
      }
    },
  }),
}

// A local rule, because id-denylist also reports object keys and type properties that a library names.
const DENIED_NAMES = new Set(['res', 'data', 'tmp', 'temp', 'val', 'obj', 'arr', 'foo', 'bar'])
const deniedNameRule = {
  create: (context) => ({
    'Program:exit'() {
      const declaredVariables = context.sourceCode.scopeManager.scopes.flatMap((scope) => scope.variables)
      for (const variable of declaredVariables) {
        if (DENIED_NAMES.has(variable.name) && variable.defs.length > 0) {
          context.report({ node: variable.defs[0].name, message: `The name "${variable.name}" does not say what it holds.` })
        }
      }
    },
  }),
}

// A library sets a key such as onClick or onUpdate, so those keys are exempt.
function buildAsyncNameSelectors(exemptKeys) {
  return [
  'FunctionDeclaration[async=true]:not([id.name=/Async$/])',
  'VariableDeclarator[init.async=true]:not([id.name=/Async$/])',
  "VariableDeclarator:matches([init.callee.name='useCallback'], [init.callee.property.name='useCallback'])[init.arguments.0.async=true]:not([id.name=/Async$/])",
  `Property[computed=false][value.async=true]:not([key.name=${exemptKeys}]):not([key.value=${exemptKeys}])`,
  ].map((selector) => ({ selector, message: 'An async function name ends in Async.' }))
}
const LIBRARY_KEYS = 'Async$|^on[A-Z]'
const asyncNameSelectors = buildAsyncNameSelectors(`/${LIBRARY_KEYS}/`)

// Vite and Rollup name the keys of a plugin. Only the Vite config can use these names.
const VITE_HOOKS = [
  'config', 'configResolved', 'configEnvironment', 'configureServer', 'configurePreviewServer', 'transformIndexHtml',
  'handleHotUpdate', 'hotUpdate', 'buildApp', 'options', 'buildStart', 'resolveId', 'load', 'transform',
  'moduleParsed', 'buildEnd', 'renderStart', 'renderChunk', 'augmentChunkHash', 'renderError', 'generateBundle',
  'writeBundle', 'closeBundle', 'watchChange', 'closeWatcher',
]
const viteAsyncNameSelectors = buildAsyncNameSelectors(`/${LIBRARY_KEYS}|^(${VITE_HOOKS.join('|')})$/`)

// Liskov substitution: no class, so no inheritance to break
const classSelector = { selector: 'ClassDeclaration, ClassExpression', message: 'Use functions, components and hooks. Do not write a class.' }

// no-restricted-imports does not see import(). esquery cannot read a slash in a regex, so it is \u002F.
const THREE_MODULE = '/^(three|@react-three)(\\u002F|$)/'
const dynamicThreeSelectors = [
  `ImportExpression[source.value=${THREE_MODULE}]`,
  `ImportExpression > TemplateLiteral.source > TemplateElement[value.raw=${THREE_MODULE}]`,
].map((selector) => ({ selector, message: 'Only src/scenes/ uses the 3D library.' }))

// A relative path to src/components or src/App. \u002F is a slash, for the same reason as above.
const PAGE_MODULE = '^\\.{1,2}\\u002F(.*\\u002F)?(components(\\u002F|$)|App(\\.[jt]sx?)?$)'
const dynamicPageSelectors = [
  `ImportExpression[source.value=/${PAGE_MODULE}/]`,
  `ImportExpression > TemplateLiteral.source > TemplateElement[value.raw=/${PAGE_MODULE}/]`,
].map((selector) => ({ selector, message: 'A scene does not import page code.' }))

// A later entry replaces no-restricted-syntax for the same file, so each entry repeats this list.
const sharedSyntaxSelectors = [...asyncNameSelectors, classSelector]

const sharedRules = {
  // Naming
  'local/file-name': 'error',
  'id-length': ['error', { min: 3, properties: 'never', exceptions: ['i', 'x', 'y', 'z', 'id', 'gl', 'fs', 'os', 'js'] }],
  'local/denied-name': 'error',
  'no-restricted-syntax': ['error', ...sharedSyntaxSelectors],
  // Single responsibility: the part that a tool can measure
  'max-lines': ['error', { max: 300, skipBlankLines: true, skipComments: true }],
  'max-lines-per-function': ['error', { max: 60, skipBlankLines: true, skipComments: true }],
  complexity: ['error', 10],
  'max-depth': ['error', 3],
  // Interface segregation: few inputs
  'max-params': ['error', 3],
}

export default [
  {
    files: ['**/*.{ts,tsx,js,mjs}'],
    plugins: { local: { rules: { 'file-name': fileNameRule, 'denied-name': deniedNameRule } } },
    rules: sharedRules,
  },
  {
    files: ['**/*.{ts,tsx}'],
    languageOptions: { parser: tseslint.parser },
    plugins: { '@typescript-eslint': tseslint.plugin },
    rules: {
      '@typescript-eslint/naming-convention': [
        'error',
        { selector: 'default', format: ['camelCase'], leadingUnderscore: 'allow' },
        { selector: 'import', format: ['camelCase', 'PascalCase'] },
        { selector: 'parameter', format: ['camelCase', 'PascalCase'], leadingUnderscore: 'allow' },
        { selector: 'variable', format: ['camelCase', 'PascalCase', 'UPPER_CASE'] },
        { selector: 'function', format: ['camelCase', 'PascalCase'] },
        { selector: 'typeLike', format: ['PascalCase'] },
        { selector: ['objectLiteralProperty', 'typeProperty'], format: null },
      ],
    },
  },
  {
    // Dependency inversion: only scenes know the 3D library. import() of a scene stays allowed.
    files: ['**/src/**/*.{ts,tsx,js,mjs}'],
    ignores: ['**/src/scenes/**'],
    rules: {
      'no-restricted-syntax': ['error', ...sharedSyntaxSelectors, ...dynamicThreeSelectors],
      'no-restricted-imports': ['error', { patterns: [
        { group: ['three', 'three/*', '@react-three/*'], message: 'Only src/scenes/ uses the 3D library.' },
        { group: ['**/scenes', '**/scenes/*'], message: 'Load a scene with import(), so text renders first.' },
      ] }],
    },
  },
  {
    files: ['**/src/scenes/**/*.{ts,tsx,js,mjs}'],
    rules: {
      'no-restricted-syntax': ['error', ...sharedSyntaxSelectors, ...dynamicPageSelectors],
      'no-restricted-imports': ['error', { patterns: [
        { group: ['**/components/**'], message: 'A scene does not import page code.' },
        { regex: PAGE_MODULE, message: 'A scene does not import page code.' },
      ] }],
    },
  },
  {
    files: ['vite.config.ts'],
    rules: { 'no-restricted-syntax': ['error', ...viteAsyncNameSelectors, classSelector] },
  },
]
